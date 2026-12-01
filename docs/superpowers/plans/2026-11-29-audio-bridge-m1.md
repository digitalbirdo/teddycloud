# Audio Bridge Milestone 1: State-Sync + External PCM Input — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Get a box-state snapshot out of TeddyCloud that a sidecar can resync from, and play a live PCM stream from an external audio bridge on a Toniebox, with one player per figure.

**Architecture:** TeddyCloud already streams any `content.json` `source` that contains `://` through `ffmpeg → s16le 48 kHz stereo → Opus → 4096-byte TAF blocks` (`handleCloudContentExt`, `src/handler_cloud.c:640`). So the "external PCM input" is a **local HTTP WAV endpoint served by the bridge**, and that tag's `source` points at it. TeddyCloud does not get a new C input type. The fork adds three things: a state snapshot API, a `State` MQTT event carrying a sequence number, and a per-tag low-latency stream profile. The bridge is a separate Python asyncio service in `audio-bridge/`. It holds one paced ring buffer per player, runs the MQTT/snapshot state client, and serves the HTTP output.

**Tech Stack:** C (TeddyCloud, CycloneTCP, cJSON), Python 3.11+, aiohttp, aiomqtt, PyYAML, pytest + pytest-asyncio, Docker.

**Spec:** `docs/audio-bridge/spec.md` (chapters 4, 6, 14.4–14.10, 14.14 steps 1–3)

## Deviations from the spec (decided while reading the code)

- **No C PCM input (spec 14.4.1/14.4.2).** The existing ffmpeg stream path already accepts an HTTP URL. Serving `audio/wav` (size fields `0xFFFFFFFF`) from the bridge gets the same result without a second input path in C, and it reuses the encoder unchanged, as 14.4.1 asks. We can revisit a socket input if measurements show ffmpeg probing or pipe latency matters.
- **The box does not play at the live edge** (`docs/webradio-streaming.md`). It plays its downloaded file from offset 0. The bridge therefore starts each HTTP reader at the live edge, with no backlog. TeddyCloud must not sweep the startup buffer for these tags, and a returning tag has to restart (`ffmpeg_stream_restart` semantics). The low-latency profile in Task 3 applies this per tag, so normal webradio defaults stay as they are (spec 14.6).
- **Snapshot + seq instead of retained MQTT.** `mqtt_publish` coalesces queued payloads per topic and never retains. A sequence number shared by `/api/boxState` and the `State` event closes the snapshot/subscribe race (spec 14.5.2).
- **Same figure on two boxes:** one player, fan-out. Every HTTP reader of a player gets the same live PCM. This resolves the open policy question in 14.4.3 for M1.

## Global Constraints

- Internal PCM format: 48 000 Hz, 2 channels, s16le. Frame = 4 bytes. Bridge tick = 20 ms = 960 frames = 3840 bytes.
- Bridge ring buffer hard cap: `max_buffer_ms` default 100. Drop oldest data on overflow, insert silence on underflow, and only at 4-byte frame boundaries.
- MQTT topic prefix comes from config (`mqtt.topic` in TeddyCloud, `mqtt.prefix` in the bridge). Never hard-code `teddyCloud`.
- TagValid payload: `%016X` UID on place, `-%016X` on remove, `""` on clear (`src/toniebox_state.c:25-56`).
- Content API takes the **RUID**, the byte-reversed lowercase UID: UID `E0040350130F8C3D` → `/content/json/set/3d8c0f13500304e0`.
- New TeddyCloud options are off by default, and existing defaults for `encode.*` stay as they are.
- TeddyCloud tests: `make test_py TESTS=<name>` (a fresh sandbox server per file, `tests/py/with_server.sh`). The box simulator lives in `tests/sim/`.
- README, docs and commit messages in English.

## Review Focus

1. **Source silent or paused** (Music Assistant pause, AirPlay sender gone): the bridge keeps sending silence at 1x, so ffmpeg and the box never see EOF → Task 4 `test_reader_gets_silence_without_source`.
2. **Figure swapped quickly** on the same box: no audio from the previous figure's player reaches the new stream → Task 6 `test_swap_figure_resets_generation`.
3. **Same figure on two boxes:** both readers get identical frames, and closing one doesn't affect the other → Task 4 `test_two_readers_get_same_frames`.
4. **Bridge restarts while TeddyCloud and MQTT are up:** the state is rebuilt from the snapshot, and MQTT events older than the snapshot are ignored → Task 6 `test_snapshot_then_stale_event_ignored`.
5. **TeddyCloud with web auth enabled, or a non-default MQTT prefix:** the snapshot and provisioning work with configured credentials, and the prefix is honoured → Task 6 `test_custom_prefix`, Task 7 `test_provision_with_auth`.

---

### Task 1: Box state sequence counter + `State` MQTT event

**Files:**
- Modify: `include/toniebox_state.h`, `src/toniebox_state.c`
- Test: `tests/py/test_box_state.py`

**Interfaces:**
- Produces: `uint32_t tbs_state_seq(void);` (current global sequence), `void tbs_state_changed(client_ctx_t *client_ctx);` which increments the seq under `MUTEX_...` (add a new mutex id in `mutex_manager`, following the existing pattern) and publishes `mqtt_sendBoxEvent("State", json, client_ctx)`. The JSON is built by `cJSON *tbs_state_to_json(uint8_t overlay_id, toniebox_state_t *state)`, shared with Task 2:
  `{"seq":N,"box":"<commonName>","tag_uid":"<%016X or \"\">","tag_valid":bool,"playback":bool,"stream_active":bool,"updated":<unix s>}`
- Call `tbs_state_changed` at the end of `tbs_tag_placed`, `tbs_tag_removed`, and `tbs_playback` (STARTED and STOPPED). Track playback in `state->box.playback`, which exists but is never written today.

- [ ] **Step 1: Write failing test** `test_state_event_on_tag_place(box, sse)` in `tests/py/test_box_state.py`. Use the pattern from `test_box_sim.py`, and enable the embedded MQTT broker in the sandbox config if needed, otherwise subscribe via `paho-mqtt` to `{prefix}/box/<cn>/State`. Send `rtnl.tag_placed(0xE0040350130F8C3D)`, then assert that the payload has `tag_uid == "E0040350130F8C3D"`, `tag_valid is True` and `seq >= 1`. Then place a second UID and assert that seq strictly increases.
- [ ] **Step 2:** `make test_py TESTS=box_state` → FAIL (no State topic).
- [ ] **Step 3:** Implement as described in Interfaces.
- [ ] **Step 4:** `make test_py TESTS=box_state` → PASS. Run `make test_py TESTS=box_sim` → still PASS.
- [ ] **Step 5:** Commit `feat(state): publish box State event with sequence number`.

### Task 2: `GET /api/boxState` snapshot

**Files:**
- Modify: `src/handler_api.c` (next to `handleApiGetBoxes`, line ~419), `include/handler_api.h`, `src/server.c` (`request_paths[]`, after `/api/getBoxes`)
- Modify: `docs/api/` with a new `box-state.md` that documents the endpoint and the State event (topic, payload, QoS as today, not retained, seq semantics)
- Test: `tests/py/test_box_state.py`

**Interfaces:**
- Consumes: `tbs_state_to_json`, `tbs_state_seq` (Task 1).
- Produces: `GET /api/boxState` → `{"seq":N,"boxes":[<tbs_state_to_json for each overlay 1..MAX_OVERLAYS-1 with config_used>]}`. Each box's `seq` equals the top-level `seq`. Read the seq **before** serializing, under the same mutex, so a client that drops events with `seq <= snapshot.seq` never loses a change. `SERTY_WEB`, so it gets the same auth as the other `/api/*` routes.

- [ ] **Step 1: Write failing tests** `test_box_state_snapshot_lists_box_with_tag` (place a tag, GET, find the box by `commonName`, assert `tag_uid`/`tag_valid`) and `test_box_state_after_removal` (send the removal frame — add `rtnl.tag_removed` to `tests/sim/rtnl.py`, mirroring `tag_placed` with the remove function id from `handler_rtnl.c:301` — and assert `tag_valid` false).
- [ ] **Step 2:** Run → FAIL (404).
- [ ] **Step 3:** Implement the handler and route, and write the doc.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(api): add /api/boxState snapshot`.

### Task 3: Per-tag low-latency stream profile

**Files:**
- Modify: `include/contentJson.h` (add `bool_t stream_low_latency;` to `contentJson_t`), `src/contentJson.c` (load default false, save, around lines 21/80/203), `src/handler_api.c` `handleApiContentJsonSet` (accept `stream_low_latency=true|false`, like `live`), `src/settings.c` (next to line 368: `OPTION_UNSIGNED("encode.low_latency_buffer_ms", ..., 750, 0, 60000, "Low-latency stream buffer ms", "Encoder lead before the response starts for tags with stream_low_latency.", LEVEL_EXPERT)`), `include/settings.h`, `src/handler_cloud.c:650-700`
- Modify: `docs/webradio-streaming.md` (new section "Low-latency tags")
- Test: `tests/py/test_box_state.py`, or a new `tests/py/test_stream_low_latency.py`

**Interfaces:**
- When `tonieInfo->json.stream_low_latency` is set: `sweep = false`, `delay = encode.low_latency_buffer_ms`, and `force_restart` is computed as if `encode.ffmpeg_stream_restart` were true. Otherwise the behaviour is byte-for-byte as today.

- [ ] **Step 1: Write failing test** `test_low_latency_tag_starts_within_budget`. Start a tiny local HTTP server in the test that serves an endless WAV of silence (header from Task 4's spec, inline here). Set the tag `source` to it with `stream_low_latency=true` via `/content/json/set/<ruid>`, set `encode.low_latency_buffer_ms=300`, request `/v2/content/<ruid>` with the box sim, and assert that the first 4096 bytes arrive in < 1.5 s and that a second request with `Range: bytes=4096-` gets the restart answer, i.e. Content-Length = real file size, as in the existing restart path. Add a control test: the same tag without the flag takes ≥ 2 s (default sweep 2000 + buffer 2000).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new test plus `make test_py TESTS=box_sim` → PASS.
- [ ] **Step 5:** Commit `feat(stream): per-tag low-latency stream profile`.

### Task 4: Bridge core — paced player with fan-out

**Files:**
- Create: `audio-bridge/pyproject.toml` (package `teddy_audio_bridge`, deps: aiohttp, aiomqtt, pyyaml; dev: pytest, pytest-asyncio), `audio-bridge/teddy_audio_bridge/__init__.py`, `audio-bridge/teddy_audio_bridge/pcm.py`, `audio-bridge/teddy_audio_bridge/player.py`
- Test: `audio-bridge/tests/test_player.py`

**Interfaces:**
- `pcm.py`: `RATE=48000`, `CHANNELS=2`, `FRAME_BYTES=4`, `TICK_MS=20`, `TICK_BYTES=3840`, `SILENCE_TICK: bytes`, `wav_header() -> bytes` (44-byte RIFF/WAVE PCM header, RIFF and data sizes `0xFFFFFFFF`).
- `player.py`:
  - `class Player(id: str, name: str, max_buffer_ms: int = 100, clock: Callable[[], float] = time.monotonic)`
  - `write(pcm: bytes) -> None`: append to the ring buffer. A partial trailing frame is kept until the next write. On overflow, drop the oldest whole frames and increment `stats.dropped_frames`.
  - `reset() -> int`: clear the buffer and increment and return `generation`. Readers keep running.
  - `subscribe() -> Reader`, where `Reader` is an async iterator of `bytes` (exactly `TICK_BYTES` per item) plus `close()`.
  - One shared pacing task per player, started on the first subscriber and stopped on the last. Every tick (deadline-based on `clock`, so it doesn't drift) it pops `TICK_BYTES` from the ring buffer, pads with silence if short (`stats.underruns += 1`), and fans the same bytes out to every reader's queue. Each reader queue holds at most 5 ticks; drop the oldest on overflow (`stats.reader_drops`).
  - `stats` dataclass: `dropped_frames, underruns, reader_drops, buffer_ms (property), readers (int), generation`.

- [ ] **Step 1: Write failing tests:** `test_wav_header_is_streaming_pcm` (parse with `struct`: fmt 1, 2 ch, 48000, bits 16, sizes `0xFFFFFFFF`); `test_overflow_drops_oldest` (write 200 ms with max 100 → `buffer_ms == 100`, the remaining bytes are the newest); `test_partial_frame_kept`; `test_reader_gets_silence_without_source`; `test_two_readers_get_same_frames`; `test_close_one_reader_other_continues`; `test_reset_clears_buffer_and_bumps_generation`; `test_pacing_is_1x` (fake clock / short real run: N ticks in N×20 ms ± 1 tick).
- [ ] **Step 2:** `cd audio-bridge && pytest -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `pytest -q` → PASS.
- [ ] **Step 5:** Commit `feat(audio-bridge): paced per-player ring buffer with fan-out`.

### Task 5: HTTP output, config, test-tone source, CLI

**Files:**
- Create: `audio-bridge/teddy_audio_bridge/http_out.py`, `config.py`, `sources/__init__.py`, `sources/tone.py`, `__main__.py`, `audio-bridge/config.example.yaml`
- Test: `audio-bridge/tests/test_http_out.py`, `tests/test_config.py`

**Interfaces:**
- `config.py`: `load_config(path) -> Config` (dataclasses). The YAML shape:
  ```yaml
  listen: {host: 0.0.0.0, port: 8800}
  public_url: http://audio-bridge:8800   # what TeddyCloud's ffmpeg uses
  teddycloud: {url: http://teddycloud, username: null, password: null}
  mqtt: {host: teddycloud, port: 1883, prefix: teddyCloud, username: null, password: null}
  max_buffer_ms: 100
  players:
    - id: kitchen
      name: Kitchen Tonie
      figures: [E0040350130F8C3D]
      source: {type: tone, freq: 440}
  ```
  Validation: player ids match `^[a-z0-9-]{1,32}$` and are unique; figure UIDs are 16 hex characters, uppercased, and each UID belongs to at most one player. Raise `ConfigError` with the offending key.
- `http_out.py`: `make_app(players: dict[str, Player], status: Callable[[], dict]) -> aiohttp.web.Application`
  - `GET /stream/{player_id}.wav` → 200 `audio/wav`, no Content-Length, `wav_header()` then reader ticks. Close the reader on client disconnect. Unknown id → 404.
  - `GET /status` → JSON from `status()`: per player `stats` plus the box/figure state from Task 6.
  - Log one line per connect/disconnect with peer, player and generation, so marker t4 can be checked against TeddyCloud's log.
- `sources/tone.py`: `async def run_tone(player: Player, freq: float)` writes sine PCM in 20 ms chunks, paced at 1x.
- `__main__.py`: `python -m teddy_audio_bridge run -c config.yaml`. It wires players, sources, the HTTP app and (from Task 6) the state client. `provision` is added in Task 7.

- [ ] **Step 1: Write failing tests:** `test_stream_returns_wav_then_ticks` (aiohttp test client: read 44 + 3×3840 bytes), `test_unknown_player_404`, `test_disconnect_releases_reader` (`stats.readers` back to 0), `test_status_json`; config: `test_duplicate_figure_rejected`, `test_bad_player_id_rejected`, `test_uid_normalized_upper`.
- [ ] **Step 2:** `pytest -q` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `pytest -q` → PASS. Manual check: `python -m teddy_audio_bridge run -c config.example.yaml` and `ffmpeg -i http://127.0.0.1:8800/stream/kitchen.wav -t 3 -f null -` decodes a 48 kHz stereo s16le stream.
- [ ] **Step 5:** Commit `feat(audio-bridge): HTTP WAV output, config and tone source`.

### Task 6: TeddyCloud state client + controller

**Files:**
- Create: `audio-bridge/teddy_audio_bridge/teddycloud.py`, `audio-bridge/teddy_audio_bridge/controller.py`
- Test: `audio-bridge/tests/test_state_client.py`, `tests/test_controller.py`

**Interfaces:**
- `teddycloud.py`:
  - `class TeddyCloudApi(url, username=None, password=None)`: `async get_box_state() -> Snapshot`, `async set_content_json(uid: str, **fields) -> None` (converts to the RUID; Task 7 uses it). Auth: if credentials are set, log in via `POST /api/auth/login` and retry once on 401. Mirror the web UI's token handling, and check its request shape in `src/handler_web_auth.c` before coding.
  - `ruid(uid: str) -> str` (byte-reverse + lowercase).
  - `parse_tag_payload(payload: str) -> tuple[Literal["placed","removed","cleared"], str | None]`.
  - `class BoxStateTracker`: `apply_snapshot(Snapshot)`, `apply_state_event(box, json) -> bool` (False if `seq <= last_seq`), `apply_tag_event(box, payload)`, `boxes -> dict[str, BoxState]`, with `BoxState(box, tag_uid: str|None, playback: bool, seq: int)`. Emits `on_change(box, old_uid, new_uid)` only when the uid actually changes, so duplicate events are idempotent.
  - `async run_state_client(cfg, tracker)`: aiomqtt subscribe `{prefix}/box/+/State` and `{prefix}/box/+/TagValid` (the latter is a fallback for upstream TeddyCloud without the State event), **then** fetch the snapshot, then process messages. On MQTT reconnect, resubscribe and fetch the snapshot again.
- `controller.py`: `class Controller(players, figure_to_player, tracker)`. On `on_change`: when a box gets a new figure mapped to player P, call `P.reset()` and record `active_boxes[P].add(box)`. When a figure is removed, discard the box. When the last box goes, call `P.reset()` so a re-placed figure never hears the old buffer. Expose `status()` for `/status`.

- [ ] **Step 1: Write failing tests:** `test_parse_tag_payload` (place, `-UID` removal, empty), `test_ruid`, `test_snapshot_then_stale_event_ignored`, `test_duplicate_tag_event_no_change`, `test_custom_prefix` (topic filter built from `mqtt.prefix="tc/home"`), `test_swap_figure_resets_generation` (box has A→player1, then B→player2: player1 generation bumped, and player2 reset before its first reader tick), `test_unknown_figure_ignored`.
- [ ] **Step 2:** `pytest -q` → FAIL.
- [ ] **Step 3:** Implement. Use fakes for the MQTT messages and the API, and don't hit the network in unit tests.
- [ ] **Step 4:** `pytest -q` → PASS.
- [ ] **Step 5:** Commit `feat(audio-bridge): MQTT/snapshot state sync and figure controller`.

### Task 7: Provisioning, Docker, end-to-end test

**Files:**
- Modify: `audio-bridge/teddy_audio_bridge/__main__.py` (add the `provision` subcommand)
- Create: `audio-bridge/Dockerfile` (python:3.12-slim, non-root), `audio-bridge/docker-compose.example.yml` (teddycloud fork image + audio-bridge on one network, port 8800 **not** published), `audio-bridge/README.md` (setup, config, the TeddyCloud settings this needs, the security note that the stream endpoint must stay on the internal network)
- Test: `audio-bridge/tests/test_provision.py`, `tests/py/test_audio_bridge_e2e.py` (in the TeddyCloud test suite)

**Interfaces:**
- `provision -c config.yaml [--dry-run]`: for every figure, call `set_content_json(uid, source=f"{public_url}/stream/{player_id}.wav", live="true", nocloud="true", stream_low_latency="true")` and print one line per figure (`UID → player`).

- [ ] **Step 1: Write failing tests:** `test_provision_sets_source_per_figure` (fake API records the calls), `test_provision_with_auth` (fake 401 → login → retry succeeds), `test_dry_run_makes_no_calls`. E2E `test_bridge_stream_reaches_box`: start the bridge (`python -m teddy_audio_bridge run`) as a subprocess with the tone source on a free port, provision the sandbox tag, send `rtnl.tag_placed`, request `/v2/content/<ruid>` with the box sim, read until ≥ 3 TAF blocks (4096 B each), and assert: the TAF header parses (reuse `tests/sim/taf.py`), the time to the first block after the request is < 1.5 s with `low_latency_buffer_ms=300`, and the bridge `/status` shows one reader on the player. Log the measured times; they are the first t1→t4 data points (spec 8.1).
- [ ] **Step 2:** Run `pytest -q` in `audio-bridge/` and `make test_py TESTS=audio_bridge_e2e` → FAIL.
- [ ] **Step 3:** Implement provisioning, the Dockerfile, compose and the README.
- [ ] **Step 4:** Both runs PASS. Then `docker compose -f audio-bridge/docker-compose.example.yml build` succeeds.
- [ ] **Step 5:** Commit `feat(audio-bridge): provisioning, docker and e2e test`.
- [ ] **Step 6: Real box (manual, user).** Place a provisioned figure and hear the tone. Note the time from placing to sound, and the latency of a tone change. Record both in `docs/audio-bridge/measurements.md`.

---

## Follow-up plans (not in this milestone)

Each one becomes a source module in `audio-bridge/teddy_audio_bridge/sources/` that writes 48 kHz s16le into its `Player`, plus a `source.type` in the config:

1. **AirPlay (Shairport Sync):** one instance per player, with a `pipe` backend into the bridge. Resample 44.1→48 kHz in the bridge (python-soxr), or set Shairport's 48 kHz output if the build supports it. Measure drift; overflow/underflow handling already exists from Task 4.
2. **Spotify Connect (go-librespot or librespot):** one instance per player, device name = player name, pipe/stdout backend (44.1 kHz s16le → resample). It needs Spotify Premium. go-librespot's local HTTP API can map `KnockForward`/`KnockBackward` to next/previous.
3. **Music Assistant via Sendspin:** a Sendspin client per player (check for an existing Python client first). Report `min_buffer_ms` 75 and `required_lead_time_ms` 150, and keep the timestamps in the bridge. Queue control and gestures go to MA.
4. **Gestures → source control** (spec 4.5), with a policy against double handling of volume.
5. **Latency instrumentation t0–t5 and tuning** (spec 6, 8). This includes measuring the real TAF flush interval at 96 vs 128 kbit/s.
