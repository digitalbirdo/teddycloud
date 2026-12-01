# TeddyCloud fork (audio bridge): notes for coding agents

This is a fork of toniebox-reverse-engineering/teddycloud. Work happens on `feature/audio-bridge`; `master`
is the fork's unchanged copy of upstream. `docs/architecture.md` explains the server, `audio-bridge/AGENTS.md` the Python bridge,
`docs/audio-bridge/spec.md` the design (German) and `docs/superpowers/plans/` the plans.

## What the fork adds (keep it small and upstreamable)

- `GET /api/boxState` and the `<mqtt.topic>/box/<cn>/State` MQTT event with a shared sequence number
  (`src/toniebox_state.c`, `docs/api/box-state.md`).
- `stream_low_latency` in content.json: no sweep, `encode.low_latency_buffer_ms` lead, forced restart,
  per-box stream file, minimal ffmpeg probing, `-rw_timeout` (`src/handler_cloud.c`, `src/toniefile.c`,
  `docs/webradio-streaming.md`). Tags without it must behave byte for byte as upstream.
- A fix for reusing the per-box stream context while the previous stream task still runs
  (`stream_ctx_claim`/`release`, bounded to 15 s, then 503).

## Build and test

- `make build` (ASan by default), `make test_c`, `make test_py TESTS=<name>` (one sandboxed server per
  test file, see `tests/py/with_server.sh`). The box simulator is in `tests/sim/`; `tests/sim/mqtt_broker.py`
  is a minimal broker for MQTT tests.
- The test template's RSA keygen exceeds `with_server.sh`'s 900 s limit under ASan on slow machines. Build a
  second binary without sanitizers (`make NO_SANITIZERS=2 OBJ_DIR=obj-fast BIN_DIR=bin-fast build`) and
  generate `bin/test-template` with it once; tests still run on the ASan binary.
- In MQTT tests, register the box before enabling MQTT: a box registering while MQTT is connected stalls
  its request (upstream race, see below).
- `src/cyclone/` files use CRLF line endings. Edit them without converting the whole file, or every
  upstream merge conflicts.
- Tag UIDs reach TeddyCloud with their two 32-bit halves swapped (`read_big_endian64`); the simulator
  sends them that way.

## Known upstream bugs (not fixed here, see audio-bridge/ROADMAP.md)

- Double free of `tafHeader` in `toniefile_create`'s append path: resuming a regular web radio stream with
  `ffmpeg_stream_restart` off crashes.
- `mqtt_get_box` subscribes from the request thread while the MQTT thread runs (`mqttClientSubscribe`).
- `rand_init` races when two TLS handshakes are the first ones at the same time.
- Box (overlay) settings set over the API are only saved by `/api/triggerWriteConfig`.

## Conventions

English, small commits, tests first. No private values (LAN addresses, real figure UIDs, box IDs,
credentials) in commits.
