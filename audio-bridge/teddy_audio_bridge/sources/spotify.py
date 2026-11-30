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
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from ..player import Player
from ..resample import Resampler

log = logging.getLogger(__name__)

RESTART_DELAYS = (1, 2, 5, 10, 30)
HEALTHY_AFTER_S = 30
READ_SIZE = 4096


@dataclass(frozen=True)
class Instance:
    player_id: str
    name: str
    zeroconf_port: int
    api_port: int


def instances(cfg: Config) -> list[Instance]:
    out = []
    for p in cfg.players:
        for src in p.sources_of("spotify"):
            n = len(out)
            out.append(Instance(p.id, str(src.get("name") or p.name), cfg.spotify.port_base + n, cfg.spotify.api_port_base + n))
    return out


def librespot_config(inst: Instance, pipe: Path, bitrate: int) -> str:
    # JSON is valid YAML, which spares quoting the device name by hand
    return json.dumps(
        {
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
        },
        indent=2,
    )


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
    try:
        while chunk := await reader.read(READ_SIZE):
            player.write(resampler.feed(chunk), source="spotify")
    finally:
        transport.close()
        os.close(keepalive)


async def run_instance(player: Player, inst: Instance, command: list[str], state_dir: Path, bitrate: int) -> None:
    """Runs one go-librespot for `player` and keeps it running."""
    config_dir = state_dir / inst.player_id
    config_dir.mkdir(parents=True, exist_ok=True)
    pipe = config_dir / "audio.pcm"
    _ensure_fifo(pipe)
    (config_dir / "config.yml").write_text(librespot_config(inst, pipe, bitrate))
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


async def _log_output(inst: Instance, proc) -> None:
    while line := await proc.stderr.readline():
        text = line.decode(errors="replace").rstrip()
        level = logging.WARNING if any(f"level={lv}" in text for lv in ("fatal", "error", "warn")) else logging.DEBUG
        log.log(level, "spotify %s: %s", inst.name, text)


async def _stop(proc) -> None:
    if proc.returncode is not None:
        return
    proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), 3)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()


async def run_spotify(cfg: Config, players: dict[str, Player]) -> None:
    s = cfg.spotify
    await asyncio.gather(
        *(run_instance(players[i.player_id], i, [s.binary], Path(s.state_dir), s.bitrate) for i in instances(cfg))
    )
