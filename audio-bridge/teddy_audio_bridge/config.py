"""YAML configuration for the bridge."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml

PLAYER_ID = re.compile(r"^[a-z0-9-]{1,32}$")
UID = re.compile(r"^[0-9A-F]{16}$")
SOURCE_TYPES = ("tone", "airplay", "spotify", "sendspin")


# set up by the Docker image: the /state volume and the preloadable Avahi stub
STATE_ROOT = Path("/state")
IMAGE_AVAHI_STUB = Path("/usr/local/lib/libavahi_stub.so")


def _state_dir(name: str) -> str:
    return str(STATE_ROOT / name) if STATE_ROOT.is_dir() else f"/tmp/teddy-audio-bridge-{name}"


def _image_stub() -> str | None:
    return str(IMAGE_AVAHI_STUB) if IMAGE_AVAHI_STUB.exists() else None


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
    preload: str | None = field(default_factory=_image_stub)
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
    state_dir: str = field(default_factory=lambda: _state_dir("spotify"))
    # figures whose source is <public_url>/spotify/<kind>/<id>.wav play that Spotify content through
    # one extra go-librespot (Spotify Connect name below, port_base+99, api_port_base+99)
    url_streams: bool = False
    url_player_name: str = "TeddyCloud"


@dataclass
class SendspinConfig:
    # WebSocket port of the first Sendspin player, the next ones count up (spec default 8928)
    port_base: int = 8928
    # keeps each player's identity and pairings across restarts
    state_dir: str = field(default_factory=lambda: _state_dir("sendspin"))


@dataclass
class DefaultPlayerConfig:
    # without configured players, one player with every streaming source; figures join it with `assign`
    enabled: bool = True
    id: str = "toniebox"
    name: str = "Toniebox"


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
    default_player: DefaultPlayerConfig = field(default_factory=DefaultPlayerConfig)

    def figure_to_player(self) -> dict[str, str]:
        return {uid: p.id for p in self.players for uid in p.figures}


ENV_PREFIX = "TAB_"
SECTIONS = {
    "listen": Listen,
    "teddycloud": TeddyCloudConfig,
    "mqtt": MqttConfig,
    "airplay": AirPlayConfig,
    "spotify": SpotifyConfig,
    "sendspin": SendspinConfig,
    "default_player": DefaultPlayerConfig,
}
TOP_LEVEL = {"public_url": "str", "max_buffer_ms": "int", "players": "yaml"}
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _convert(name: str, value: str, kind: str):
    kind = kind.replace(" | None", "")
    if kind == "int":
        try:
            return int(value)
        except ValueError:
            raise ConfigError(f"{name}: {value!r} is not a number") from None
    if kind == "bool":
        if value.strip().lower() in _TRUE:
            return True
        if value.strip().lower() in _FALSE:
            return False
        raise ConfigError(f"{name}: {value!r} is not true/false")
    if kind == "list[str]":
        return [item.strip() for item in value.split(",") if item.strip()]
    if kind == "yaml":
        try:
            return yaml.safe_load(value)
        except yaml.YAMLError as e:
            raise ConfigError(f"{name}: not valid YAML: {e}") from None
    return value


def apply_env(raw: dict, env) -> dict:
    """TAB_<KEY> for top-level settings, TAB_<SECTION>__<KEY> for sections (e.g. TAB_MQTT__HOST); they
    override the config file. TAB_PLAYERS holds the player list as YAML. Unknown names are errors."""
    for name, value in sorted(env.items()):
        if not name.startswith(ENV_PREFIX) or name == "TAB_CONFIG":
            continue
        key = name[len(ENV_PREFIX):].lower()
        if "__" in key:
            section, _, option = key.partition("__")
            cls = SECTIONS.get(section)
            kinds = {f.name: f.type for f in fields(cls)} if cls else {}
            if option not in kinds:
                raise ConfigError(f"{name}: unknown setting")
            target = raw.setdefault(section, {})
            if not isinstance(target, dict):
                raise ConfigError(f"{section}: must be a mapping")
            target[option] = _convert(name, value, kinds[option])
        elif key in TOP_LEVEL:
            raw[key] = _convert(name, value, TOP_LEVEL[key])
        else:
            raise ConfigError(f"{name}: unknown setting")
    return raw


def default_config_path(env=None) -> Path | None:
    """TAB_CONFIG, else /config/config.yaml if it exists (Docker), else no file."""
    env = os.environ if env is None else env
    if env.get("TAB_CONFIG"):
        return Path(env["TAB_CONFIG"])
    docker = Path("/config/config.yaml")
    return docker if docker.exists() else None


def _section(raw: dict, key: str, cls):
    value = raw.get(key) or {}
    if not isinstance(value, dict):
        raise ConfigError(f"{key}: must be a mapping")
    try:
        return cls(**value)
    except TypeError as e:
        raise ConfigError(f"{key}: {e}") from None


def load_config(path: str | Path | None, env=None) -> Config:
    """Config from an optional YAML file, overridden by TAB_* environment variables."""
    raw = {}
    if path is not None:
        raw = yaml.safe_load(Path(path).read_text()) or {}
        if not isinstance(raw, dict):
            raise ConfigError("config root must be a mapping")
    raw = apply_env(raw, os.environ if env is None else env)

    players: list[PlayerConfig] = []
    seen_ids: set[str] = set()
    seen_uids: dict[str, str] = {}
    raw_players = raw.get("players") or []
    if not isinstance(raw_players, list):
        raise ConfigError("players: must be a list")
    for i, entry in enumerate(raw_players):
        if not isinstance(entry, dict):
            raise ConfigError(f"players[{i}]: must be a mapping")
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

    default_player = _section(raw, "default_player", DefaultPlayerConfig)
    if not players and default_player.enabled:
        if not PLAYER_ID.match(default_player.id):
            raise ConfigError(f"default_player.id: {default_player.id!r} must match {PLAYER_ID.pattern}")
        players.append(
            PlayerConfig(
                id=default_player.id,
                name=default_player.name,
                sources=[{"type": "airplay"}, {"type": "spotify"}, {"type": "sendspin"}],
            )
        )

    listen = _section(raw, "listen", Listen)
    try:
        max_buffer_ms = int(raw.get("max_buffer_ms", 100))
    except (TypeError, ValueError):
        raise ConfigError("max_buffer_ms: must be a number") from None
    return Config(
        listen=listen,
        public_url=str(raw.get("public_url") or f"http://audio-bridge:{listen.port}").rstrip("/"),
        teddycloud=_section(raw, "teddycloud", TeddyCloudConfig),
        mqtt=_section(raw, "mqtt", MqttConfig),
        max_buffer_ms=max_buffer_ms,
        players=players,
        airplay=_section(raw, "airplay", AirPlayConfig),
        spotify=_section(raw, "spotify", SpotifyConfig),
        sendspin=_section(raw, "sendspin", SendspinConfig),
        default_player=default_player,
    )
