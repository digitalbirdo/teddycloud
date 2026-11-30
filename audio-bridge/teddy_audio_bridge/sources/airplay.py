"""AirPlay 1 source: one shairport-sync per player, writing 44.1 kHz PCM to stdout.

shairport-sync only receives the audio. The bridge announces every player as an AirPlay speaker itself
(python-zeroconf), so no Avahi daemon is needed, and none clashes with the host's. shairport-sync then
runs with a stub Avahi client (shim/avahi_stub.c, preloaded) that never registers anything.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import socket
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soxr

from .. import pcm
from ..config import Config
from ..player import Player

log = logging.getLogger(__name__)

SOURCE_RATE = 44100
SERVICE_TYPE = "_raop._tcp.local."
RESTART_DELAYS = (1, 2, 5, 10, 30)
# a shairport-sync that ran this long counts as healthy again
HEALTHY_AFTER_S = 30
READ_SIZE = 4096


@dataclass(frozen=True)
class Instance:
    player_id: str
    name: str
    port: int
    udp_port_base: int


def device_id(name: str) -> str:
    """The hardware address shairport-sync 3.3.8 derives from its name: the first 6 bytes of MD5(name)."""
    return hashlib.md5(name.encode()).digest()[:6].hex().upper()


def txt_record() -> dict[str, str]:
    """MDNS_RECORD_WITH_METADATA of shairport-sync 3.3.8 (mdns.h), without cover art and password."""
    return {
        "sf": "0x4", "fv": "76400.10", "am": "ShairportSync", "vs": "105.1", "tp": "TCP,UDP",
        "vn": "65537", "md": "0,2", "ss": "16", "sr": "44100", "da": "true", "sv": "false",
        "et": "0,1", "ek": "1", "cn": "0,1", "ch": "2", "txtvers": "1", "pw": "false",
    }


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def shairport_config(name: str, port: int, udp_port_base: int) -> str:
    return f"""general = {{
  name = {_quote(name)};
  port = {port};
  udp_port_base = {udp_port_base};
  udp_port_range = 10;
}};
sessioncontrol = {{
  allow_session_interruption = "yes";
}};
metadata = {{
  enabled = "no";
}};
"""


def instances(cfg: Config) -> list[Instance]:
    out = []
    for p in cfg.players:
        if p.source.get("type") != "airplay":
            continue
        n = len(out)
        out.append(Instance(p.id, str(p.source.get("name") or p.name), cfg.airplay.port_base + n, cfg.airplay.udp_port_base + 10 * n))
    return out


def service_info(inst: Instance, address: str):
    from zeroconf import ServiceInfo

    return ServiceInfo(
        SERVICE_TYPE,
        f"{device_id(inst.name)}@{inst.name}.{SERVICE_TYPE}",
        port=inst.port,
        properties=txt_record(),
        addresses=[socket.inet_aton(address)],
        server=f"teddy-audio-{inst.player_id}.local.",
    )


def default_address() -> str:
    """The local address of the default route (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    finally:
        s.close()


class Resampler:
    """44.1 kHz → 48 kHz, stereo s16le, streaming. Keeps partial frames between calls."""

    def __init__(self):
        self._stream = soxr.ResampleStream(SOURCE_RATE, pcm.RATE, pcm.CHANNELS, dtype="int16")
        self._partial = b""

    def feed(self, data: bytes) -> bytes:
        data = self._partial + data
        whole = len(data) - len(data) % pcm.FRAME_BYTES
        self._partial = data[whole:]
        if not whole:
            return b""
        frames = np.frombuffer(data[:whole], dtype="<i2").reshape(-1, pcm.CHANNELS)
        return self._stream.resample_chunk(frames).astype("<i2").tobytes()


async def run_instance(player: Player, inst: Instance, command: list[str], env: dict[str, str], workdir: Path) -> None:
    """Runs one shairport-sync for `player` and keeps it running."""
    workdir.mkdir(parents=True, exist_ok=True)
    conf = workdir / f"{inst.player_id}.conf"
    conf.write_text(shairport_config(inst.name, inst.port, inst.udp_port_base))
    failures = 0
    while True:
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *command, "-c", str(conf), "-o", "stdout",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env={**os.environ, **env},
        )
        log.info("airplay %s: shairport-sync started (pid %d, port %d)", inst.name, proc.pid, inst.port)
        stderr_task = asyncio.create_task(_log_stderr(inst, proc))
        resampler = Resampler()
        try:
            while chunk := await proc.stdout.read(READ_SIZE):
                player.write(resampler.feed(chunk))
            code = await proc.wait()
        except asyncio.CancelledError:
            await _stop(proc)
            raise
        finally:
            stderr_task.cancel()
        if time.monotonic() - started >= HEALTHY_AFTER_S:
            failures = 0
        delay = RESTART_DELAYS[min(failures, len(RESTART_DELAYS) - 1)]
        failures += 1
        log.warning("airplay %s: shairport-sync exited with %s, restarting in %s s", inst.name, code, delay)
        await asyncio.sleep(delay)


async def _log_stderr(inst: Instance, proc) -> None:
    while line := await proc.stderr.readline():
        text = line.decode(errors="replace").rstrip()
        # D-Bus and MPRIS are not available without a system bus, which is expected
        if ("fatal" in text or "warning" in text) and "on the system bus" not in text:
            log.warning("airplay %s: %s", inst.name, text)
        else:
            log.debug("airplay %s: %s", inst.name, text)


async def _stop(proc) -> None:
    if proc.returncode is not None:
        return
    proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), 3)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()


async def run_airplay(cfg: Config, players: dict[str, Player]) -> None:
    """Announces every AirPlay player and runs its shairport-sync."""
    insts = instances(cfg)
    if not insts:
        return
    from zeroconf.asyncio import AsyncZeroconf

    a = cfg.airplay
    address = a.address or default_address()
    env = {"LD_PRELOAD": a.preload} if a.preload else {}
    zc = AsyncZeroconf()
    infos = [service_info(i, address) for i in insts]
    try:
        for info in infos:
            await zc.async_register_service(info, allow_name_change=True)
            log.info("airplay: announced %s on %s:%d", info.name, address, info.port)
        await asyncio.gather(
            *(run_instance(players[i.player_id], i, [a.shairport], env, Path(a.workdir)) for i in insts)
        )
    finally:
        for info in infos:
            await zc.async_unregister_service(info)
        await zc.async_close()
