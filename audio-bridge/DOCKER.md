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
curl -o config.yaml https://raw.githubusercontent.com/digitalbirdo/teddycloud/feature/audio-bridge/audio-bridge/config.example.yaml
# edit config.yaml, see below
docker compose pull
docker compose up -d
docker compose logs -f
```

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
| `./config.yaml:/config/config.yaml:ro` | The configuration. It contains the MQTT password, so keep it out of git (it is in `.gitignore`). |
| `./state:/state` | Logins and identities, see above. The config points `spotify.state_dir` and `sendspin.state_dir` there. |
| `user` | Owner of `./state` on the host. |
| `stop_grace_period: 15s` | On stop the bridge ends its shairport-sync and go-librespot processes and says goodbye to Music Assistant. |

## config.yaml

Everything not listed keeps the defaults from `config.example.yaml`.

| Key | Set to |
|---|---|
| `public_url` | `http://<LAN address of the Docker host>:8800`. TeddyCloud's ffmpeg fetches the streams from here. |
| `teddycloud.url` | TeddyCloud's web address, e.g. `http://192.168.1.10`. `username`/`password` only if its web login is on. |
| `mqtt.host`, `port`, `prefix`, `username`, `password` | The broker TeddyCloud publishes to. `prefix` = TeddyCloud's `mqtt.topic`. |
| `airplay.address` | The Docker host's LAN address. Without it the bridge takes the default route's address, which is usually right. |
| `airplay.preload` | `/usr/local/lib/libavahi_stub.so` (in the image). |
| `spotify.binary` | `go-librespot` (in the image). |
| `spotify.state_dir` | `/state/spotify` |
| `spotify.url_streams` | `true` to let figures name a Spotify playlist, album, ... in their URL. |
| `sendspin.state_dir` | `/state/sendspin` |
| `players` | One entry per figure that plays AirPlay, Spotify Connect or Music Assistant, see below. |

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

## Figures: two ways

**1. Players, for AirPlay, Spotify Connect and Music Assistant.** A player is a speaker you pick in an app;
whatever you play there comes out of the box that has one of the player's figures on it.

```yaml
players:
  - id: kids                      # used in the stream URL: <public_url>/stream/kids.wav
    name: Kids Tonie              # the speaker's name in the apps
    figures: [E0040350130F8C3D]   # figure UIDs (16 hex digits) that play this player
    sources:
      - {type: airplay}
      - {type: spotify}
      - {type: sendspin}
```

The figure UID is needed for two things:

- `provision` writes the player's stream URL into exactly these figures' `content.json` in TeddyCloud, so
  placing one of them plays the player.
- The bridge uses it to know which player a box is playing when the figure is placed, removed or the box is
  knocked: it clears the player's old audio when a figure comes back, and sends knocks as next/previous
  to the right source.

You find the UID in TeddyCloud's tag list, or in the `<mqtt.topic>/box/<box>/TagValid` MQTT topic while
the figure is on the box. Then run once:

```sh
docker compose exec audio-bridge python -m teddy_audio_bridge provision -c /config/config.yaml
```

**2. Spotify content per figure, with nothing in `players`.** With `spotify.url_streams: true`:

```sh
docker compose exec audio-bridge python -m teddy_audio_bridge assign -c /config/config.yaml \
    E0040350130F8C3D "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
```

This only writes the figure's `source` in TeddyCloud; the bridge needs no figure IDs for it.

`provision` and `assign` replace the figure's content source. Note the old one (TeddyCloud's tag settings)
if you want to switch the figure back later.

## First start

- **Spotify URL player**: the log shows `to complete authentication visit https://spotify.com/pair?code=...`.
  Open it and approve; the login is kept in `/state/spotify`.
- **Spotify Connect speakers**: pick the speaker once in the Spotify app (needs Premium); go-librespot keeps
  the login.
- **Music Assistant**: finds the Sendspin player by itself. If it asks for pairing, the log shows
  `pairing requested, enter code ...`.
- `http://<host>:8800/status` shows players, open streams, the active source and which box plays which
  figure.

## Updating

```sh
docker compose pull
docker compose up -d
```
