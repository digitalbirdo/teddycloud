"""Sine test tone, useful for checking the TeddyCloud path without a real source."""

from __future__ import annotations

import asyncio
import math
import struct
import time

from .. import pcm
from ..player import Player

AMPLITUDE = 0.3 * 32767


def tone_chunk(freq: float, start_frame: int, frames: int) -> bytes:
    out = bytearray()
    for n in range(start_frame, start_frame + frames):
        v = int(AMPLITUDE * math.sin(2 * math.pi * freq * n / pcm.RATE))
        out += struct.pack("<hh", v, v)
    return bytes(out)


async def run_tone(player: Player, freq: float) -> None:
    frames = pcm.RATE * pcm.TICK_MS // 1000
    interval = pcm.TICK_MS / 1000
    pos = 0
    deadline = time.monotonic()
    while True:
        player.write(tone_chunk(freq, pos, frames), source="tone")
        pos = (pos + frames) % pcm.RATE
        deadline += interval
        await asyncio.sleep(max(deadline - time.monotonic(), 0))
