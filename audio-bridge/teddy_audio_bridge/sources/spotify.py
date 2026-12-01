"""Spotify Connect source: one go-librespot per player, writing 44.1 kHz PCM into a named pipe.

go-librespot announces itself as a Spotify Connect speaker (its built-in mDNS responder) and keeps the
login it gets from the Spotify app in its config dir. Its local API (127.0.0.1) stays available for
skip gestures later.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from ..player import Player
from ..resample import Resampler

log = logging.getLogger(__name__)

SERVICE_TYPE = "_spotify-connect._tcp.local."
RESTART_DELAYS = (1, 2, 5, 10, 30)
SOURCE_RATE = 44100
# how far reading may run ahead of real time; the bridge's own buffer is 100 ms
PACE_LEAD_S = 0.05
HEALTHY_AFTER_S = 30
READ_SIZE = 4096


@dataclass(frozen=True)
class Instance:
    player_id: str
    name: str
    zeroconf_port: int
    api_port: int
    # a Spotify Connect speaker in the app; the URL player isn't, it logs in once by a code instead
    discoverable: bool = True


def instances(cfg: Config) -> list[Instance]:
    out = []
    for p in cfg.players:
        for src in p.sources_of("spotify"):
            n = len(out)
            out.append(Instance(p.id, str(src.get("name") or p.name), cfg.spotify.port_base + n, cfg.spotify.api_port_base + n))
    if cfg.spotify.url_streams:
        from .spotify_url import URL_PLAYER_ID, URL_PORT_OFFSET

        out.append(
            Instance(
                URL_PLAYER_ID,
                cfg.spotify.url_player_name,
                cfg.spotify.port_base + URL_PORT_OFFSET,
                cfg.spotify.api_port_base + URL_PORT_OFFSET,
                discoverable=False,
            )
        )
    return out


def librespot_config(inst: Instance, pipe: Path, bitrate: int, interfaces: list[str] | None = None) -> str:
    # JSON is valid YAML, which spares quoting the device name by hand
    conf = {
            "device_name": inst.name,
            "device_type": "speaker",
            "audio_backend": "pipe",
            "audio_output_pipe": str(pipe),
            "audio_output_pipe_format": "s16le",
            "zeroconf_enabled": True,
            "zeroconf_port": inst.zeroconf_port,
            "zeroconf_backend": "builtin",
            "credentials": {"type": "zeroconf", "zeroconf": {"persist_credentials": True}},
            "server": {"enabled": True, "address": "127.0.0.1", "port": inst.api_port},
            "bitrate": bitrate,
            "log_level": "info",
        }
    if not inst.discoverable:
        # no announcement at all: logged in once with a code at spotify.com/pair (device_auth)
        for key in ("zeroconf_port", "zeroconf_backend"):
            conf.pop(key)
        conf["zeroconf_enabled"] = False
        conf["credentials"] = {"type": "device_auth"}
    elif interfaces:
        # on hosts with Docker/VPN bridges the built-in responder otherwise announces unreachable addresses
        conf["zeroconf_interfaces_to_advertise"] = list(interfaces)
    return json.dumps(conf, indent=2)


def service_info(inst: Instance, address: str):
    from zeroconf import ServiceInfo

    return ServiceInfo(
        SERVICE_TYPE,
        f"{inst.name}.{SERVICE_TYPE}",
        port=inst.zeroconf_port,
        properties={"CPath": "/", "VERSION": "1.0", "Stack": "SP"},
        addresses=[socket.inet_aton(address)],
        server=f"teddy-audio-spotify-{inst.player_id}.local.",
    )


async def resolves(zc, name: str, address: str) -> bool:
    """Whether a fresh lookup for the speaker answers with `address`, the one phones can reach. An answer
    from go-librespot on docker0 doesn't count."""
    from zeroconf.asyncio import AsyncServiceInfo

    info = AsyncServiceInfo(SERVICE_TYPE, name)
    return bool(await info.async_request(zc.zeroconf, 3000)) and address in info.parsed_addresses()


async def announce(zc, insts: list[Instance], address: str, resolves=resolves) -> list:
    """Announces the speakers on go-librespot's behalf. Its built-in responder sends its startup
    announcement but answers no queries on some hosts (seen on Unraid with Docker bridges), so Spotify
    sees the speaker and then reports "client not found". The bridge answers alongside it, with the same
    address and port. A speaker that already resolves to the announced address is left alone.

    `zc` must be started after go-librespot's announcement: a cached copy of it would count as a name
    conflict, although nobody answers for it."""
    from zeroconf import NonUniqueNameException

    infos = []
    for inst in insts:
        if not inst.discoverable:
            continue
        info = service_info(inst, address)
        if await resolves(zc, info.name, address):
            log.info("spotify %s: go-librespot answers mDNS itself", inst.name)
            continue
        try:
            # cooperating: go-librespot's own announcement of the same name exists but answers no lookups
            await zc.async_register_service(info, allow_name_change=False, cooperating_responders=True)
        except NonUniqueNameException:
            log.warning("spotify %s: the name is taken on the network, not announcing", inst.name)
            continue
        log.info("spotify: announced %s on %s:%d", info.name, address, info.port)
        infos.append(info)
    return infos


class _Pacer:
    """Keeps a reader at real time: returns how long to wait after consuming `seconds` of audio."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.start = None
        self.audio_s = 0.0

    def delay_after(self, seconds: float) -> float:
        now = self.clock()
        if self.start is None or now - self.start > self.audio_s + 0.5:
            # first audio, or a pause (between tracks): don't catch up with a burst
            self.start, self.audio_s = now, 0.0
        self.audio_s += seconds
        return max(0.0, self.audio_s - (now - self.start) - PACE_LEAD_S)


def local_ipv4_interfaces(net_dir: Path = Path("/sys/class/net")) -> dict[str, str]:
    """Interface name -> IPv4 address."""
    import fcntl
    import struct

    out = {}
    for name in sorted(os.listdir(net_dir)) if net_dir.is_dir() else []:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                packed = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))  # SIOCGIFADDR
            except OSError:
                continue
        out[name] = socket.inet_ntoa(packed[20:24])
    return out


def librespot_interfaces(s, address: str, ifaces: dict[str, str] | None = None) -> list[str] | None:
    """Interfaces go-librespot announces on: the LAN interface holding the announced address. Its
    announcement then carries the right address, while the bridge answers the lookups it ignores. On other
    interfaces (e.g. docker0 on Unraid) the announcement can leak to the LAN with an unreachable address."""
    if s.interfaces:
        return list(s.interfaces)
    if not s.announce:
        return None
    ifaces = local_ipv4_interfaces() if ifaces is None else ifaces
    names = sorted(name for name, ip in ifaces.items() if ip == address)
    return names[:1] or None


def _ensure_fifo(path: Path) -> None:
    if path.exists() and not stat.S_ISFIFO(path.stat().st_mode):
        path.unlink()
    if not path.exists():
        os.mkfifo(path, 0o600)


async def _read_fifo(player: Player, path: Path) -> None:
    """Reads the pipe for as long as the source runs. go-librespot opens and closes it per track."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    # holding a write end ourselves means a closing writer never turns into an endless EOF
    keepalive = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    transport, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(fd, "rb", 0))
    resampler = Resampler()
    pacer = _Pacer()
    try:
        while chunk := await reader.read(READ_SIZE):
            player.write(resampler.feed(chunk), source="spotify")
            # go-librespot writes as fast as the pipe is read, like to a sound card that never fills:
            # reading at 1x makes it block, otherwise a song rushes through in a second
            await asyncio.sleep(pacer.delay_after(len(chunk) / (SOURCE_RATE * 4)))
    finally:
        transport.close()
        os.close(keepalive)


async def run_instance(
    player: Player, inst: Instance, command: list[str], state_dir: Path, bitrate: int, interfaces: list[str] | None = None
) -> None:
    """Runs one go-librespot for `player` and keeps it running."""
    config_dir = state_dir / inst.player_id
    config_dir.mkdir(parents=True, exist_ok=True)
    pipe = config_dir / "audio.pcm"
    _ensure_fifo(pipe)
    (config_dir / "config.yml").write_text(librespot_config(inst, pipe, bitrate, interfaces))
    fifo_task = asyncio.create_task(_read_fifo(player, pipe))
    failures = 0
    try:
        while True:
            started = time.monotonic()
            proc = await asyncio.create_subprocess_exec(
                *command, "--config_dir", str(config_dir),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            )
            log.info("spotify %s: go-librespot started (pid %d, port %d)", inst.name, proc.pid, inst.zeroconf_port)
            try:
                await _log_output(inst, proc)
                code = await proc.wait()
            except asyncio.CancelledError:
                await _stop(proc)
                raise
            if time.monotonic() - started >= HEALTHY_AFTER_S:
                failures = 0
            delay = RESTART_DELAYS[min(failures, len(RESTART_DELAYS) - 1)]
            failures += 1
            log.warning("spotify %s: go-librespot exited with %s, restarting in %s s", inst.name, code, delay)
            await asyncio.sleep(delay)
    finally:
        fifo_task.cancel()


def librespot_log_level(line: str) -> int:
    """Problems and the one-time login code (spotify.com/pair) are warnings, the rest debug."""
    if any(f"level={lv}" in line for lv in ("fatal", "error", "warn")) or "spotify.com/pair" in line:
        return logging.WARNING
    return logging.DEBUG


async def _log_output(inst: Instance, proc) -> None:
    while line := await proc.stderr.readline():
        text = line.decode(errors="replace").rstrip()
        log.log(librespot_log_level(text), "spotify %s: %s", inst.name, text)


async def _stop(proc) -> None:
    if proc.returncode is not None:
        return
    proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), 3)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()


def register_skips(cfg: Config, skips) -> None:
    """Knocks on the box skip tracks through go-librespot's API."""
    from .spotify_url import LibrespotApi

    for inst in instances(cfg):
        skips.register(inst.player_id, "spotify", LibrespotApi(inst.api_port).skip)


async def run_spotify(cfg: Config, players: dict[str, Player], skips=None) -> None:
    from zeroconf.asyncio import AsyncZeroconf

    from .airplay import default_address

    s = cfg.spotify
    insts = instances(cfg)
    if skips is not None:
        register_skips(cfg, skips)
    address = s.address or cfg.airplay.address or default_address()
    interfaces = librespot_interfaces(s, address)
    runs = [run_instance(players[i.player_id], i, [s.binary], Path(s.state_dir), s.bitrate, interfaces) for i in insts]
    if not s.announce:
        await asyncio.gather(*runs)
        return
    tasks = [asyncio.ensure_future(r) for r in runs]
    zc = None
    infos = []
    try:
        await asyncio.sleep(3)  # let go-librespot announce first; our cache must not contain that announcement
        # only on the LAN address: go-librespot's own announcement on docker0 would otherwise count as a
        # name conflict and as an answer, while phones never see it
        zc = AsyncZeroconf(interfaces=[address])
        infos = await announce(zc, insts, address)
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()
        if zc is not None:
            for info in infos:
                await zc.async_unregister_service(info)
            await zc.async_close()
