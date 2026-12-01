# Running the bridge with Docker Compose

This runs the bridge in its own container next to an existing TeddyCloud. The image contains everything
the sources need: shairport-sync (AirPlay), go-librespot (Spotify), aiosendspin (Music Assistant) and the
Avahi stub.

## What TeddyCloud needs

- **MQTT on**: `mqtt.enabled`, `mqtt.hostname` (your broker), `mqtt.topic` (default `teddyCloud`). The
  bridge learns from it which figure is on which box and when the box is knocked.
- **Enough lead for live streams** on each box that plays them (box settings, not global):
  `encode.ffmpeg_stream_buffer_ms` 6000 and `encode.ffmpeg_sweep_startup_buffer` off. With the default
  2000 ms the box runs dry on small hiccups and says "download interrupted".
- With the TeddyCloud fork from this repository, latency is lower: provisioned figures get
  `stream_low_latency`, and the bridge resyncs from `/api/boxState` after restarts. Upstream TeddyCloud
  works too.

## Setup

GitHub Actions builds both images on every push to the `feature/audio-bridge` branch:

| Image | Contents |
|---|---|
| `ghcr.io/digitalbirdo/teddy-audio-bridge:latest` | the bridge (this directory) |
| `ghcr.io/digitalbirdo/teddycloud-audio:latest` | the TeddyCloud fork (repository root) |

`sha-<commit>` tags pin a specific build. Both are amd64 only.

```sh
mkdir -p teddy-audio-bridge/state && cd teddy-audio-bridge
curl -O https://raw.githubusercontent.com/digitalbirdo/teddycloud/feature/audio-bridge/audio-bridge/docker-compose.yml
# set the addresses and the MQTT login in docker-compose.yml
docker compose pull
docker compose up -d
docker compose logs -f
```

That is a complete setup: one speaker called "Toniebox" (AirPlay, Spotify Connect, Music Assistant), and
figures are linked to it with `assign` (see below). No config file is needed.

To build the image yourself instead, clone the repository, replace `image:` with `build: .` in
`docker-compose.yml` and run `docker compose build` in `audio-bridge/`.

On Unraid, put it under appdata and run the container as `nobody:users`, the owner of appdata:

```sh
BRIDGE_UID=99 BRIDGE_GID=100 docker compose up -d
```

`./state` must be writable by that user. It holds the Spotify logins and the Sendspin identity; if it is
lost, Spotify asks for a login again and Music Assistant sees a new player that has to be paired again.

## docker-compose.yml

| Setting | Why |
|---|---|
| `network_mode: host` | AirPlay and Spotify Connect speakers are found over mDNS multicast, AirPlay uses a block of UDP ports per speaker, and Music Assistant connects to the Sendspin port. Port mappings can't cover that. |
| `environment` | The configuration, see below. To keep the MQTT password out of the file, write `${MQTT_PASSWORD}` and put `MQTT_PASSWORD=...` into a `.env` file next to it. |
| `./state:/state` | Logins and identities, see above. With `/state` mounted the bridge keeps them there by itself. |
| `./config.yaml:/config/config.yaml:ro` | Optional: a config file, e.g. for several players. Variables override it. |
| `user` | Owner of `./state` on the host. |
| `stop_grace_period: 15s` | On stop the bridge ends its shairport-sync and go-librespot processes and says goodbye to Music Assistant. |

## Configuration

Every setting is a variable: `TAB_<SETTING>` for top-level settings, `TAB_<SECTION>__<SETTING>` (two
underscores) for the rest, e.g. `TAB_MQTT__HOST` for `mqtt.host`. They override a config file, if there is
one (`/config/config.yaml`, or `TAB_CONFIG`). An unknown `TAB_` variable stops the bridge with an error
naming it. Booleans are `true`/`false`, lists comma-separated.

| Variable | Set to |
|---|---|
| `TAB_PUBLIC_URL` | `http://<LAN address of the Docker host>:8800`. TeddyCloud's ffmpeg fetches the streams from here. |
| `TAB_TEDDYCLOUD__URL` | TeddyCloud's web address. `TAB_TEDDYCLOUD__USERNAME`/`__PASSWORD` only if its web login is on. |
| `TAB_MQTT__HOST`, `__PORT`, `__PREFIX`, `__USERNAME`, `__PASSWORD` | The broker TeddyCloud publishes to. `PREFIX` = TeddyCloud's `mqtt.topic` (default `teddyCloud`). |
| `TAB_SPOTIFY__URL_STREAMS` | `true` to let figures play a Spotify playlist, album, ... (see below). |
| `TAB_DEFAULT_PLAYER__NAME` | Name of the default speaker in the apps (default `Toniebox`). `TAB_DEFAULT_PLAYER__ENABLED=false` turns it off. |
| `TAB_AIRPLAY__ADDRESS` | The host's LAN address, only if the bridge picks the wrong one (it takes the default route's). |
| `TAB_PLAYERS` | Several players, as YAML (see below). |

Defined by the image, nothing to set: state paths (`/state/spotify`, `/state/sendspin` when `/state` is
mounted), the Avahi stub for AirPlay, go-librespot and shairport-sync. Every other setting and its default
is in `config.example.yaml`.

## Ports on the host

| Port | Used by | Reachable from |
|---|---|---|
| 8800/tcp (`listen.port`) | Streams to TeddyCloud, `/status` | TeddyCloud only: no authentication, firewall it from everything else |
| 5100/tcp + 1 per AirPlay player (`airplay.port_base`) | AirPlay | phones and Macs on the LAN |
| 6101/udp, 10 per AirPlay player (`airplay.udp_port_base`) | AirPlay audio, control, timing | phones and Macs on the LAN |
| 5300/tcp + 1 per Spotify player (`spotify.port_base`), +99 for the Spotify URL player | Spotify Connect | phones on the LAN |
| 3700/tcp + 1 per Spotify player (`spotify.api_port_base`), +99 for the URL player | go-librespot's control API | 127.0.0.1 only |
| 8928/tcp + 1 per Sendspin player (`sendspin.port_base`) | Sendspin | Music Assistant |
| 5353/udp | mDNS, shared with the host's Avahi | LAN |

Speakers are only found from the same network: a phone on mobile data or a VPN such as Tailscale doesn't see
them.

## Figures

A figure plays either its own Tonie content or the bridge: linking it replaces its content source in
TeddyCloud. Note the old one (TeddyCloud's tag settings) if you want to switch the figure back later.

**To a speaker** (AirPlay, Spotify Connect, Music Assistant): whatever you play to the speaker comes out of
the box that has the figure on it.

```sh
docker compose exec audio-bridge python -m teddy_audio_bridge assign E0040350130F8C3D player
```

**To Spotify content**, with `TAB_SPOTIFY__URL_STREAMS=true`: the figure plays that playlist, album, track,
artist, show or episode.

```sh
docker compose exec audio-bridge python -m teddy_audio_bridge assign E0040350130F8C3D \
    "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
```

You find a figure's UID in TeddyCloud's tag list, or in the `<mqtt.topic>/box/<box>/TagValid` MQTT topic
while the figure is on the box.

**Several speakers**, e.g. one per child or room: define players, then link figures with
`assign <UID> player:<id>`.

```yaml
    environment:
      TAB_PLAYERS: |
        - {id: kids, name: Kinderzimmer, sources: [{type: airplay}, {type: spotify}, {type: sendspin}]}
        - {id: car, name: Auto, sources: [{type: airplay}]}
```

The same list can go into a config file under `players:`. There a player can also list its `figures`; the
bridge then knows which box plays which player even when several boxes play at once (knocks, see the
README), and `provision` links all listed figures in one go. Without that list the bridge goes by which
player TeddyCloud is reading, which is unambiguous as long as one box plays the bridge at a time.

## First start

- **Spotify URL player**: the log shows `to complete authentication visit https://spotify.com/pair?code=...`.
  Open it and approve; the login is kept in `/state/spotify`.
- **Spotify Connect speakers**: pick the speaker once in the Spotify app (needs Premium); go-librespot keeps
  the login.
- **Music Assistant**: finds the Sendspin player by itself. If it asks for pairing, the log shows
  `pairing requested, enter code ...`.
- `http://<host>:8800/status` shows players, open streams, the active source and which box plays which
  figure.
- Config errors (e.g. a misspelled `TAB_` variable) appear in `docker compose logs` and the container
  restarts until they are fixed.

## Updating

```sh
docker compose pull
docker compose up -d
```
