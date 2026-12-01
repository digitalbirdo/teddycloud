# Audio bridge: notes for coding agents

Plays live audio on Tonieboxes through TeddyCloud. Read README.md (what it does), DOCKER.md (deployment)
and ROADMAP.md (open points) first. This file holds what the code doesn't tell you.

## Build and test

- Python 3.12 (aiosendspin needs it): `pip install -e '.[dev,sendspin]'`, then `pytest -q` here. With
  3.11 the Sendspin tests are skipped, everything else runs.
- Keep `aiosendspin` pinned to the version Music Assistant uses (MA 2.10: 10.2.1). Version 11 speaks an
  incompatible protocol and MA drops the connection.
- Tests first: write the failing test, watch it fail, then fix. Real binaries are replaced by fakes in
  `tests/` (`fake_shairport.py`, `fake_librespot.py`); keep the fakes as strict as the real CLIs (a fake that
  accepted `-config_dir` hid a bug that broke Spotify).
- Timing-dependent tests wait for a condition with a deadline instead of sleeping a fixed time: CI and
  dev machines are slow.

## Configuration

`config.py`: defaults, then an optional YAML file, then `TAB_*` variables (`TAB_<SECTION>__<KEY>`).
Unknown `TAB_` names are errors. Docker-specific defaults (state under `/state`, the Avahi stub) are
detected, not set as variables, so a config file can still override them. Without configured players
there is a default player; figures join players with `assign`, so code must not assume a figure list.

## Invariants

- **Streams are live and endless.** A player's HTTP stream runs at 1x by the bridge's clock, starts at
  the live point (no backlog) and never ends while TeddyCloud reads it: no source means silence, not EOF.
  The box plays its downloaded file from the start and has no notion of a live edge.
- **Every source writes 48 kHz stereo s16le at 1x** into its player (`Player.write(data, source=...)`).
  go-librespot's pipe is written as fast as it is read, so its reader paces itself (`_Pacer`); without
  that a song rushes through in a second.
- **The source that starts last wins** (`Player._admit`); silence neither takes nor holds a player.
- **Shutdown must be quick and clean** (SIGTERM, `docker stop`): end open streams and say goodbye to
  Music Assistant before stopping HTTP listeners, whose cleanup waits for open handlers; stop all child
  processes. A test covers each hang found so far.
- **Knocks go where TeddyCloud actually reads**: a figure's configured player only while it has a reader,
  otherwise the Spotify URL player.

## Pitfalls already paid for

- go-librespot takes `--config_dir` (two dashes); `-config_dir` parses as `-c onfig_dir`.
- mDNS on hosts with Docker bridges (Unraid): go-librespot's built-in responder answers no lookups, and
  an announcement it makes on another interface (docker0) reaches the LAN with an unreachable address.
  go-librespot therefore announces on the LAN interface, and the bridge answers the same name alongside it
  (cooperating responder, bound to the LAN address). The Spotify URL player isn't discoverable at all
  (device_auth login). iOS drops a speaker whose announcements disagree.
- shairport-sync 3.3.8 only has Avahi for mDNS and exits without it: the stub in `shim/` is preloaded.
  Its speaker ID is MD5(name)[:6], which the bridge's own announcement must match.
- TeddyCloud box (overlay) settings set over the API live in memory only: call `/api/triggerWriteConfig`,
  or the next save/reload drops them.
- With TeddyCloud's stream restart (default for low-latency figures), a figure put back makes TeddyCloud
  close the stream and serve the box's cached part first; the fresh request can take up to a minute.
- Phones find the speakers only on the same network (mDNS), not over mobile data or a VPN.

## Conventions

- English for code, docs and commit messages.
- No private values in commits: no LAN addresses (use 192.0.2.x), figure UIDs of real figures, box IDs or
  credentials. `config.yaml` and figure backups are git-ignored.
- Pushing to `feature/audio-bridge` builds and publishes both images (`.github/workflows/audio-bridge-images.yml`).
