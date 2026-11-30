"""One logical player: a bounded ring buffer paced at 1x and fanned out to readers."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Callable

from . import pcm

log = logging.getLogger(__name__)

READER_QUEUE_TICKS = 5
# a source that sent no audible audio for this long gives up the player to another source
SWITCH_IDLE_S = 1.0


@dataclass
class PlayerStats:
    dropped_frames: int = 0
    underruns: int = 0
    reader_drops: int = 0
    readers: int = 0
    generation: int = 0
    buffered_bytes: int = 0
    active_source: str | None = None
    muted_bytes: int = 0
    switches: int = 0

    @property
    def buffer_ms(self) -> int:
        return pcm.bytes_to_ms(self.buffered_bytes)

    def as_dict(self) -> dict:
        return {
            "dropped_frames": self.dropped_frames,
            "underruns": self.underruns,
            "reader_drops": self.reader_drops,
            "readers": self.readers,
            "generation": self.generation,
            "buffer_ms": self.buffer_ms,
            "active_source": self.active_source,
            "muted_bytes": self.muted_bytes,
            "switches": self.switches,
        }


class Reader:
    """Async iterator of TICK_BYTES chunks for one consumer (e.g. one TeddyCloud ffmpeg)."""

    def __init__(self, player: Player):
        self._player = player
        self._queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=READER_QUEUE_TICKS)
        self.closed = False

    def end(self) -> None:
        """Ends iteration, waking a consumer that is waiting for the next chunk."""
        if not self.closed:
            self.closed = True
            while self._queue.full():
                self._queue.get_nowait()
            self._queue.put_nowait(b"")  # sentinel: an empty chunk ends __anext__

    def _push(self, chunk: bytes) -> None:
        if self._queue.full():
            self._queue.get_nowait()
            self._player.stats.reader_drops += 1
        self._queue.put_nowait(chunk)

    def get_nowait(self) -> bytes:
        return self._queue.get_nowait()

    def qsize(self) -> int:
        return self._queue.qsize()

    def __aiter__(self) -> Reader:
        return self

    async def __anext__(self) -> bytes:
        if self.closed and self._queue.empty():
            raise StopAsyncIteration
        chunk = await self._queue.get()
        if not chunk:
            raise StopAsyncIteration
        return chunk

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._player._unsubscribe(self)


class Player:
    def __init__(self, id: str, name: str, max_buffer_ms: int = 100, clock: Callable[[], float] = time.monotonic):
        self.id = id
        self.name = name
        self.max_bytes = pcm.ms_to_bytes(max_buffer_ms)
        self.clock = clock
        self.stats = PlayerStats()
        self._buf = bytearray()
        self._partial = b""
        self._readers: list[Reader] = []
        self._task: asyncio.Task | None = None
        self._last_audible: dict[str, float] = {}

    @property
    def generation(self) -> int:
        return self.stats.generation

    def _admit(self, data: bytes, source: str) -> bool:
        """Several sources can feed one player (AirPlay, Spotify, Sendspin). The one that started playing
        last wins and the others are muted; silence neither takes the player nor keeps it."""
        now = self.clock()
        audible = bool(data.strip(b"\0"))
        previous = self._last_audible.get(source)
        if audible:
            self._last_audible[source] = now
        active = self.stats.active_source
        if source == active:
            return True
        if not audible:
            return False
        active_idle = active is None or now - self._last_audible.get(active, float("-inf")) > SWITCH_IDLE_S
        newly_started = previous is None or now - previous > SWITCH_IDLE_S
        if active_idle or newly_started:
            if active is not None:
                log.info("player %s: %s takes over from %s", self.id, source, active)
                self.stats.switches += 1
            self.stats.active_source = source
            # the previous source's queued audio must not play after the switch
            self._buf.clear()
            self._partial = b""
            return True
        return False

    def write(self, data: bytes, source: str = "default") -> None:
        if not self._admit(data, source):
            self.stats.muted_bytes += len(data)
            return
        data = self._partial + data
        whole = len(data) - len(data) % pcm.FRAME_BYTES
        self._partial = data[whole:]
        self._buf += data[:whole]
        excess = len(self._buf) - self.max_bytes
        if excess > 0:
            del self._buf[:excess]
            self.stats.dropped_frames += excess // pcm.FRAME_BYTES
        self.stats.buffered_bytes = len(self._buf)

    def reset(self) -> int:
        self._buf.clear()
        self._partial = b""
        self.stats.buffered_bytes = 0
        self.stats.generation += 1
        log.info("player %s reset, generation %d", self.id, self.stats.generation)
        return self.stats.generation

    def subscribe(self) -> Reader:
        reader = Reader(self)
        self._readers.append(reader)
        self.stats.readers = len(self._readers)
        if self._task is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                self._task = loop.create_task(self._pace())
        return reader

    def close_readers(self) -> None:
        """Ends every reader, e.g. on shutdown, so HTTP stream handlers return."""
        for reader in list(self._readers):
            reader.end()
            self._unsubscribe(reader)

    def _unsubscribe(self, reader: Reader) -> None:
        if reader in self._readers:
            self._readers.remove(reader)
        self.stats.readers = len(self._readers)
        if not self._readers and self._task is not None:
            self._task.cancel()
            self._task = None

    def tick(self) -> None:
        """Emit one TICK_BYTES chunk to every reader, padding with silence on underrun."""
        chunk = bytes(self._buf[: pcm.TICK_BYTES])
        del self._buf[: pcm.TICK_BYTES]
        self.stats.buffered_bytes = len(self._buf)
        if len(chunk) < pcm.TICK_BYTES:
            self.stats.underruns += 1
            chunk += bytes(pcm.TICK_BYTES - len(chunk))
        for reader in list(self._readers):
            reader._push(chunk)

    async def _pace(self) -> None:
        interval = pcm.TICK_MS / 1000
        deadline = self.clock()
        while True:
            self.tick()
            deadline += interval
            delay = deadline - self.clock()
            if delay < -interval * 5:
                # fell far behind (suspended loop): resync instead of bursting
                deadline = self.clock()
                delay = 0
            await asyncio.sleep(max(delay, 0))
