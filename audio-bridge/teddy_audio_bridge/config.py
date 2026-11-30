"""YAML configuration for the bridge."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PLAYER_ID = re.compile(r"^[a-z0-9-]{1,32}$")
UID = re.compile(r"^[0-9A-F]{16}$")
SOURCE_TYPES = ("tone", "airplay", "spotify", "sendspin")


class ConfigError(ValueError):
    pass


@dataclass
class Listen:
    host: str = "0.0.0.0"
    port: int = 8800


@dataclass
class TeddyCloudConfig:
    url: str = "http://teddycloud"
    username: str | None = None
    password: str | None = None


@dataclass
class MqttConfig:
    host: str = "teddycloud"
    port: int = 1883
    prefix: str = "teddyCloud"
    username: str | None = None
    password: str | None = None


@dataclass
class AirPlayConfig:
    # address announced to AirPlay senders; detected from the default route when unset
    address: str | None = None
    # first RTSP port; each AirPlay player gets the next one
    port_base: int = 5100
    # first UDP port; each AirPlay player gets a block of 10
    udp_port_base: int = 6101
    shairport: str = "shairport-sync"
    # library preloaded into shairport-sync so it runs without an Avahi daemon (see shim/)
    preload: str | None = None
    workdir: str = "/tmp/teddy-audio-bridge-airplay"


@dataclass
class SpotifyConfig:
    binary: str = "go-librespot"
    # Spotify Connect (zeroconf) port of the first Spotify player, the next ones count up
    port_base: int = 5300
    # go-librespot's local API port of the first Spotify player (127.0.0.1 only)
    api_port_base: int = 3700
    bitrate: int = 320
    # network interfaces go-librespot announces on; unset: docker0 when the bridge announces (see README)
    interfaces: list[str] | None = None
    # the bridge also answers mDNS for the speakers (go-librespot's responder does not on every host)
    announce: bool = True
    # address the bridge announces; airplay.address or the default route's address when unset
    address: str | None = None
    # keeps each player's Spotify login across restarts
    state_dir: str = "/tmp/teddy-audio-bridge-spotify"
    # figures whose source is <public_url>/spotify/<kind>/<id>.wav play that Spotify content through
    # one extra go-librespot (Spotify Connect name below, port_base+99, api_port_base+99)
    url_streams: bool = False
    url_player_name: str = "TeddyCloud"


@dataclass
class SendspinConfig:
    # WebSocket port of the first Sendspin player, the next ones count up (spec default 8928)
    port_base: int = 8928
    # keeps each player's identity and pairings across restarts
    state_dir: str = "/tmp/teddy-audio-bridge-sendspin"


@dataclass
class PlayerConfig:
    id: str
    name: str
    figures: list[str] = field(default_factory=list)
    # every source of a player feeds the same figure: e.g. AirPlay, Spotify Connect and Sendspin at once
    sources: list[dict] = field(default_factory=lambda: [{"type": "tone", "freq": 440}])

    def sources_of(self, kind: str) -> list[dict]:
        return [s for s in self.sources if s.get("type", "tone") == kind]


@dataclass
class Config:
    listen: Listen
    public_url: str
    teddycloud: TeddyCloudConfig
    mqtt: MqttConfig
    max_buffer_ms: int
    players: list[PlayerConfig]
    airplay: AirPlayConfig = field(default_factory=AirPlayConfig)
    spotify: SpotifyConfig = field(default_factory=SpotifyConfig)
    sendspin: SendspinConfig = field(default_factory=SendspinConfig)

    def figure_to_player(self) -> dict[str, str]:
        return {uid: p.id for p in self.players for uid in p.figures}


def _section(raw: dict, key: str, cls):
    value = raw.get(key) or {}
    if not isinstance(value, dict):
        raise ConfigError(f"{key}: must be a mapping")
    try:
        return cls(**value)
    except TypeError as e:
        raise ConfigError(f"{key}: {e}") from None


def load_config(path: str | Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text()) or {}
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a mapping")

    players: list[PlayerConfig] = []
    seen_ids: set[str] = set()
    seen_uids: dict[str, str] = {}
    for i, entry in enumerate(raw.get("players") or []):
        pid = str(entry.get("id", ""))
        if not PLAYER_ID.match(pid):
            raise ConfigError(f"players[{i}].id: {pid!r} must match {PLAYER_ID.pattern}")
        if pid in seen_ids:
            raise ConfigError(f"players[{i}].id: duplicate player {pid!r}")
        seen_ids.add(pid)
        figures = []
        for uid in entry.get("figures") or []:
            uid = str(uid).upper()
            if not UID.match(uid):
                raise ConfigError(f"players[{i}].figures: {uid!r} is not a 16 digit hex UID")
            if uid in seen_uids:
                raise ConfigError(f"players[{i}].figures: {uid} already belongs to {seen_uids[uid]!r}")
            seen_uids[uid] = pid
            figures.append(uid)
        player = PlayerConfig(id=pid, name=str(entry.get("name") or pid), figures=figures)
        if entry.get("source") and entry.get("sources"):
            raise ConfigError(f"players[{i}]: use either source or sources")
        raw_sources = entry.get("sources") or ([entry["source"]] if entry.get("source") else None)
        if raw_sources:
            player.sources = [dict(src) for src in raw_sources]
        for src in player.sources:
            kind = src.setdefault("type", "tone")
            if kind not in SOURCE_TYPES:
                raise ConfigError(f"players[{i}].sources: unknown type {kind!r} (one of {', '.join(SOURCE_TYPES)})")
        players.append(player)

    listen = _section(raw, "listen", Listen)
    return Config(
        listen=listen,
        public_url=str(raw.get("public_url") or f"http://audio-bridge:{listen.port}").rstrip("/"),
        teddycloud=_section(raw, "teddycloud", TeddyCloudConfig),
        mqtt=_section(raw, "mqtt", MqttConfig),
        max_buffer_ms=int(raw.get("max_buffer_ms", 100)),
        players=players,
        airplay=_section(raw, "airplay", AirPlayConfig),
        spotify=_section(raw, "spotify", SpotifyConfig),
        sendspin=_section(raw, "sendspin", SendspinConfig),
    )
