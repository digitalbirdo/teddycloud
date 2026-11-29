# TeddyCloud audio bridge

Plays live audio on a Toniebox through TeddyCloud: one player per figure. Placing a figure starts that
player's stream on the box.

```
source (tone, later AirPlay / Spotify Connect / Music Assistant)
  → audio bridge: one paced ring buffer per player, max 100 ms
  → GET /stream/<player>.wav (endless 48 kHz stereo s16le WAV)
  → TeddyCloud ffmpeg → Opus → TAF blocks → Toniebox
```

TeddyCloud already turns any `content.json` `source` URL into a TAF stream. The bridge serves that URL and
keeps it fed at 1x: every new connection starts at the live point, and if the source is silent or paused,
the bridge sends silence instead of ending the stream.

## TeddyCloud requirements

This needs the TeddyCloud fork in this repository:

- `stream_low_latency` in `content.json`: no startup sweep, `encode.low_latency_buffer_ms` (default 750)
  lead before the response, a forced restart instead of replaying the box's cache, and minimal ffmpeg
  probing.
- `GET /api/boxState` and the `<mqtt.topic>/box/<cn>/State` MQTT event, used to resync after a restart.
  See `docs/api/box-state.md`.

The bridge also runs against upstream TeddyCloud: it then follows only the `TagValid` events and has no
resync after a restart. Latency is also higher there, because upstream sweeps the startup buffer and
probes the source.

MQTT must be enabled in TeddyCloud (`mqtt.enabled`, `mqtt.hostname`, `mqtt.topic`), and the bridge needs
the same broker.

## Setup

1. Copy `config.example.yaml` to `config.yaml`, then set the players, their figure UIDs (16 hex digits,
   as shown in TeddyCloud's tag list or in the `TagValid` MQTT topic) and the TeddyCloud/MQTT addresses.
2. Start it: `docker compose -f docker-compose.example.yml up -d`.
3. Point the figures at their streams:
   `docker compose -f docker-compose.example.yml run --rm audio-bridge provision -c /config/config.yaml`.
   This sets `source`, `live`, `nocloud` and `stream_low_latency` in each figure's `content.json`.
4. Place a figure. With the `tone` source you hear a 440 Hz tone.

`GET /status` shows each player's buffer, its readers, drops and underruns, and which box plays which
figure.

## Security

The stream endpoint has no authentication. Keep port 8800 on the internal Docker network, which is what
the example compose file does, and never publish it to the LAN or the internet. If TeddyCloud's web
login is enabled, set `teddycloud.username` and `teddycloud.password`.

## Development

```
pip install -e '.[dev]'
pytest -q
python -m teddy_audio_bridge run -c config.example.yaml
```
