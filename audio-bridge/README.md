# TeddyCloud audio bridge

Plays live audio on a Toniebox through TeddyCloud: one player per figure. Placing a figure starts that
player's stream on the box.

```
source (tone, AirPlay, Spotify Connect, Sendspin/Music Assistant)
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

[DOCKER.md](DOCKER.md) describes running the bridge with Docker Compose. In short:

1. Take `docker-compose.yml` and set the addresses of TeddyCloud, the MQTT broker and the bridge host as
   `TAB_*` variables. Every setting can be a variable (`TAB_MQTT__HOST` for `mqtt.host`); a config file
   (`config.example.yaml`) is optional and only worth it for several players.
2. `docker compose up -d`. Without configured players there is one speaker, "Toniebox", reachable over
   AirPlay, Spotify Connect and Music Assistant.
3. Link figures: `python -m teddy_audio_bridge assign <UID> player` for the speaker, or a Spotify link for
   fixed Spotify content. This sets `source`, `live`, `nocloud` and `stream_low_latency` in the figure's
   `content.json`.
4. Place a figure.

`GET /status` shows each player's buffer, its readers, drops and underruns, and which box plays which
figure.

## AirPlay

A player with `source: {type: airplay}` shows up as an AirPlay speaker on iPhones and Macs, named after
the player (or `source.name`). Whatever you play to it goes to the box with that player's figure on it.

- This is AirPlay 1, with roughly 2 s of protocol delay, and the box's own delay comes on top. Speakers
  can't be grouped for multi-room from the phone.
- The bridge runs one `shairport-sync` (Debian bookworm, 3.3.8) per AirPlay player. It converts the
  audio from 44.1 to 48 kHz and announces the speakers itself over mDNS. Shairport runs with a stub
  Avahi client (`shim/avahi_stub.c`, preloaded), so it needs no Avahi daemon and doesn't clash with the
  host's.
- The bridge needs the host network (`network_mode: host`) for mDNS and the AirPlay ports
  (`airplay.port_base`, and `airplay.udp_port_base` with a block of 10 per player).
- Every speaker is always visible, also while its figure isn't on a box: the audio is then dropped.

A player can have several sources (`sources:` instead of `source:`). Its figure is then reachable over
each of them; play to one at a time, because they all feed the same buffer.

## Spotify Connect

A player with a `spotify` source shows up as a Spotify Connect speaker in the Spotify app. This needs
Spotify Premium.

- The bridge runs one [go-librespot](https://github.com/devgianlu/go-librespot) per player, which writes
  44.1 kHz audio into a named pipe that the bridge converts to 48 kHz.
- The first time, pick the speaker in the Spotify app: that logs it in, and go-librespot keeps the login
  in `spotify.state_dir`.
- go-librespot serves Spotify Connect on `spotify.port_base` and the following ports, and its local
  control API on `127.0.0.1` from `spotify.api_port_base`.
- On some hosts (seen on Unraid with Docker bridges), go-librespot's built-in mDNS responder sends its
  startup announcement but answers no lookups. Spotify then shows the speaker but says "client not
  found". So the bridge checks whether the speaker resolves and, if it doesn't, answers mDNS for it
  (`spotify.announce`, on by default; `spotify.address` or `airplay.address` sets the announced
  address).
- go-librespot announces on the LAN interface that holds the announced address (detected, e.g. `br0`),
  so its own announcement carries a reachable address; the bridge answers alongside it as a cooperating
  responder. On other interfaces the announcement can reach the LAN with an unreachable address (seen
  with `docker0` on Unraid). `spotify.interfaces` overrides the interface.
- go-librespot writes the pipe as fast as it is read, so the bridge reads it at real time (at most 50 ms
  ahead), and go-librespot blocks like on a sound card.
- Speakers are found over mDNS, so the phone has to be on the same network. Over a VPN such as
  Tailscale the speakers don't show up, which applies to AirPlay as well.

## Spotify content per figure

With `spotify.url_streams: true`, a figure can play a fixed playlist, album, track, artist, show or
episode, with nothing configured per figure in the bridge. The figure's `content.json` `source` names
the content:

```
<public_url>/spotify/playlist/37i9dQZF1DXcBWIGoYBM5M.wav
```

The `assign` command sets that, and also accepts a Spotify URI or share link:

```
python -m teddy_audio_bridge assign -c config.yaml E0040350130F8C3D https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M
```

- One extra go-librespot plays this content. It isn't a speaker in the Spotify app: the bridge controls
  it through go-librespot's local API. On its first start it logs a link and a code; open
  spotify.com/pair, enter the code, and it keeps the login in `spotify.state_dir`.
- Placing the figure starts the content from the beginning. Removing it pauses after 3 s, and placing
  the same figure again resumes. Another figure starts its own content from the beginning.
- Spotify plays one stream per account: two boxes can't play different Spotify content at the same
  time with one account. The same figure on two boxes is fine.

## Sendspin (Music Assistant)

A player with a `sendspin` source is a [Sendspin](https://www.sendspin-audio.com/) player, which Music
Assistant finds over mDNS. Queue, playlists and next/previous all stay in Music Assistant.

- It needs Python 3.12 and the `sendspin` extra (`pip install '.[sendspin]'`); the Docker image has both.
- The bridge offers only 48 kHz stereo 16-bit PCM, so nothing is decoded. It holds the timestamped
  chunks until their play time and applies Music Assistant's volume.
- If Music Assistant asks for pairing, the bridge logs the code to enter.
- The identity Music Assistant knows the player by is kept in `sendspin.state_dir`. Losing it makes the
  player show up as a new one.

## Knocking to skip

Knocking the box forward skips to the next track, knocking backward to the previous one, on whatever the
box plays: Spotify (a figure's Spotify URL or the Spotify Connect speaker) or Music Assistant. The bridge
gets the knocks from TeddyCloud's `KnockForward`/`KnockBackward` MQTT events. AirPlay can't be skipped
this way: its remote control needs the Avahi browser the stub declines.

## Security

The stream endpoint has no authentication. With the host network that AirPlay needs, firewall port 8800
so only TeddyCloud can reach it, and never expose it to the internet. If TeddyCloud's web
login is enabled, set `teddycloud.username` and `teddycloud.password`.

## Development

```
pip install -e '.[dev]'
pytest -q
python -m teddy_audio_bridge run -c config.example.yaml
```
