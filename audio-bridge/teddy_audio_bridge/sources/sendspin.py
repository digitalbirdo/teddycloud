"""Sendspin source: each player is a Sendspin player that Music Assistant (or any Sendspin server) finds
over mDNS and connects to.

Chunks arrive ahead of time with a server timestamp. The bridge holds them until their play time and
then writes them into the player, so the 1x pacing and the 100 ms buffer behave as for live sources.
Only 48 kHz stereo 16-bit PCM is offered, the bridge's own format, so nothing is decoded or resampled.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import json
import logging
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from .. import pcm
from ..config import Config
from ..player import Player
from ..resample import apply_gain

log = logging.getLogger(__name__)

ADVERTISE_MDNS = True
# what the bridge reports to the server; the bridge itself adds max_buffer_ms on top
MIN_BUFFER_MS = 75
REQUIRED_LEAD_TIME_MS = 150
BUFFER_CAPACITY_BYTES = 2_000_000  # about 10 s of 48 kHz stereo PCM


@dataclass(frozen=True)
class Instance:
    player_id: str
    name: str
    port: int


def instances(cfg: Config) -> list[Instance]:
    out = []
    for p in cfg.players:
        for src in p.sources_of("sendspin"):
            out.append(Instance(p.id, str(src.get("name") or p.name), cfg.sendspin.port_base + len(out)))
    return out


def volume_gain(volume: int, muted: bool) -> float:
    """Gain for Sendspin's perceived-loudness volume (0-100), as the spec recommends."""
    return 0.0 if muted else (max(0, min(100, volume)) / 100) ** 1.5


class ChunkScheduler:
    """Holds chunks until their play time (client clock, microseconds)."""

    def __init__(self, late_tolerance_us: int = 200_000):
        self._heap: list[tuple[int, int, bytes]] = []
        self._seq = itertools.count()
        self.late_tolerance_us = late_tolerance_us
        self.dropped_late = 0

    def submit(self, play_time_us: int, data: bytes) -> None:
        heapq.heappush(self._heap, (play_time_us, next(self._seq), data))

    def due(self, now_us: int) -> list[bytes]:
        out = []
        while self._heap and self._heap[0][0] <= now_us:
            play_time, _, data = heapq.heappop(self._heap)
            if now_us - play_time > self.late_tolerance_us:
                self.dropped_late += 1
            else:
                out.append(data)
        return out

    def next_time(self) -> int | None:
        return self._heap[0][0] if self._heap else None

    def clear(self) -> None:
        self._heap.clear()


def load_identity(path: Path):
    """The player's Noise identity; its public key is the client id servers know it by, so it persists."""
    from aiosendspin.noise import Identity, b64url_decode, b64url_encode

    try:
        return Identity.from_private_bytes(b64url_decode(json.loads(path.read_text())["private_key"]))
    except FileNotFoundError:
        pass
    identity = Identity.generate()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps({"private_key": b64url_encode(identity.private_bytes)}))
    return identity


class _PlayerSink:
    """Connects one SendspinClient to one Player."""

    def __init__(self, inst: Instance, player: Player):
        self.inst = inst
        self.player = player
        self.scheduler = ChunkScheduler()
        self.volume = 100
        self.muted = False
        self.client = None
        self._wake = asyncio.Event()

    def on_audio_chunk(self, server_timestamp_us: int, data: bytes, fmt, send_ahead_us: int) -> None:
        p = fmt.pcm_format
        if fmt.codec.value != "pcm" or (p.sample_rate, p.channels, p.bit_depth) != (pcm.RATE, pcm.CHANNELS, 16):
            log.warning("sendspin %s: dropping chunk in unexpected format %s", self.inst.name, fmt)
            return
        self.scheduler.submit(self.client.compute_play_time(server_timestamp_us), bytes(data))
        self._wake.set()

    def on_stream_reset(self, *_args) -> None:
        self.scheduler.clear()

    def on_server_command(self, payload) -> None:
        cmd = payload.player
        if cmd is None:
            return
        if cmd.command.value == "volume" and cmd.volume is not None:
            self.volume = cmd.volume
        elif cmd.command.value == "mute" and cmd.mute is not None:
            self.muted = cmd.mute
        else:
            return
        log.info("sendspin %s: volume %d%s", self.inst.name, self.volume, " (muted)" if self.muted else "")
        asyncio.get_running_loop().create_task(self._report_state())

    async def _report_state(self) -> None:
        try:
            await self.client.send_player_state(available=True, volume=self.volume, muted=self.muted)
        except RuntimeError:
            pass  # not connected any more

    async def pump(self) -> None:
        """Writes chunks into the player when their play time has come."""
        while True:
            next_time = self.scheduler.next_time()
            if next_time is None:
                self._wake.clear()
                await self._wake.wait()
                continue
            delay_us = next_time - self.client.now_us()
            if delay_us > 0:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), delay_us / 1_000_000)
                except asyncio.TimeoutError:
                    pass
                continue
            gain = volume_gain(self.volume, self.muted)
            for data in self.scheduler.due(self.client.now_us()):
                self.player.write(apply_gain(data, gain), source="sendspin")


async def build_client(inst: Instance, state_dir: Path, player: Player, sink: _PlayerSink | None = None):
    from aiosendspin.client import PairingSupport, SendspinClient
    from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
    from aiosendspin.models.types import AudioCodec, PlayerCommand, Roles
    from aiosendspin.noise import FileClientPairingStore

    state_dir.mkdir(parents=True, exist_ok=True)

    async def show_pairing_code(code: str | None, *, grouped: str | None) -> None:
        if grouped is not None:
            log.warning("sendspin %s: pairing requested, enter code %s on the server", inst.name, grouped)

    return SendspinClient(
        identity=load_identity(state_dir / "identity.json"),
        client_name=inst.name,
        # controller: knocks on the box send next/previous to the server
        roles=[Roles.PLAYER, Roles.CONTROLLER],
        pairing_store=await FileClientPairingStore.open(state_dir / "pairing-store.json"),
        pairing_support=PairingSupport(pairing_code_display=show_pairing_code),
        player_support=ClientHelloPlayerSupport(
            supported_formats=[SupportedAudioFormat(codec=AudioCodec.PCM, channels=pcm.CHANNELS, sample_rate=pcm.RATE, bit_depth=16)],
            buffer_capacity=BUFFER_CAPACITY_BYTES,
        ),
        min_buffer_ms=MIN_BUFFER_MS,
        required_lead_time_ms=REQUIRED_LEAD_TIME_MS,
        state_supported_commands=[PlayerCommand.VOLUME, PlayerCommand.MUTE],
        initial_volume=sink.volume if sink else 100,
        initial_muted=sink.muted if sink else False,
    )


def register_skip(skips, player_id: str, client) -> None:
    from aiosendspin.models.types import MediaCommand

    async def skip(action: str) -> None:
        await client.send_group_command(MediaCommand.NEXT if action == "next" else MediaCommand.PREVIOUS)

    skips.register(player_id, "sendspin", skip)


async def run_instance(player: Player, inst: Instance, state_dir: Path, skips=None) -> None:
    from aiosendspin.client import ClientListener

    sink = _PlayerSink(inst, player)
    client = await build_client(inst, state_dir / inst.player_id, player, sink)
    sink.client = client
    if skips is not None:
        register_skip(skips, inst.player_id, client)
    client.add_audio_chunk_listener(sink.on_audio_chunk)
    client.add_stream_start_listener(sink.on_stream_reset)
    client.add_stream_clear_listener(sink.on_stream_reset)
    client.add_stream_end_listener(sink.on_stream_reset)
    client.add_server_command_listener(sink.on_server_command)

    async def on_connection(ws) -> None:
        log.info("sendspin %s: server connected", inst.name)
        try:
            await client.attach_websocket(ws)
        finally:
            sink.scheduler.clear()
            log.info("sendspin %s: server connection closed", inst.name)

    listener = ClientListener(
        client_id=client.identity.peer_id,
        on_connection=on_connection,
        port=inst.port,
        client_name=inst.name,
        advertise_mdns=ADVERTISE_MDNS,
    )
    await listener.start()
    log.info("sendspin %s: listening on port %d", inst.name, inst.port)
    try:
        await sink.pump()
    finally:
        # goodbye first: the listener's cleanup waits for open connection handlers, which only return
        # once the server's connection is closed
        await _bounded(client.disconnect(), "disconnect", inst)
        await _bounded(listener.stop(), "listener stop", inst)


SHUTDOWN_TIMEOUT_S = 3


async def _bounded(coro, what: str, inst: Instance) -> None:
    try:
        await asyncio.wait_for(coro, SHUTDOWN_TIMEOUT_S)
    except asyncio.TimeoutError:
        log.warning("sendspin %s: %s did not finish within %d s", inst.name, what, SHUTDOWN_TIMEOUT_S)
    except Exception:
        log.exception("sendspin %s: %s failed", inst.name, what)


async def run_sendspin(cfg: Config, players: dict[str, Player], skips=None) -> None:
    state_dir = Path(cfg.sendspin.state_dir)
    await asyncio.gather(*(run_instance(players[i.player_id], i, state_dir, skips) for i in instances(cfg)))
