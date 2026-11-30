import asyncio
import struct
import time

from teddy_audio_bridge import pcm
from teddy_audio_bridge.player import Player


def ms_bytes(ms, value=1):
    frames = pcm.RATE * ms // 1000
    return struct.pack("<hh", value, value) * frames


def test_wav_header_is_streaming_pcm():
    h = pcm.wav_header()
    assert len(h) == 44
    riff, riff_size, wave, fmt, fmt_size, tag, ch, rate, byte_rate, align, bits, data, data_size = struct.unpack(
        "<4sI4s4sIHHIIHH4sI", h
    )
    assert (riff, wave, fmt, data) == (b"RIFF", b"WAVE", b"fmt ", b"data")
    assert (tag, ch, rate, bits) == (1, 2, 48000, 16)
    assert byte_rate == 48000 * 4 and align == 4 and fmt_size == 16
    assert riff_size == 0xFFFFFFFF and data_size == 0xFFFFFFFF


def test_overflow_drops_oldest():
    p = Player("p", "P", max_buffer_ms=100)
    p.write(ms_bytes(100, 1))
    p.write(ms_bytes(100, 2))
    assert p.stats.buffer_ms == 100
    assert p.stats.dropped_frames == 4800
    r = p.subscribe()
    p.tick()
    assert r.get_nowait() == ms_bytes(20, 2)


def test_partial_frame_kept():
    p = Player("p", "P")
    data = ms_bytes(20, 3)
    p.write(data[:3])
    assert p.stats.buffer_ms == 0
    p.write(data[3:])
    r = p.subscribe()
    p.tick()
    assert r.get_nowait() == data
    assert p.stats.underruns == 0


def test_reader_gets_silence_without_source():
    p = Player("p", "P")
    r = p.subscribe()
    p.tick()
    p.tick()
    assert r.get_nowait() == pcm.SILENCE_TICK
    assert r.get_nowait() == pcm.SILENCE_TICK
    assert p.stats.underruns == 2


def test_short_buffer_padded_with_silence():
    p = Player("p", "P")
    r = p.subscribe()
    p.write(ms_bytes(10, 5))
    p.tick()
    out = r.get_nowait()
    assert len(out) == pcm.TICK_BYTES
    assert out == ms_bytes(10, 5) + bytes(pcm.TICK_BYTES // 2)


def test_two_readers_get_same_frames():
    p = Player("p", "P")
    a, b = p.subscribe(), p.subscribe()
    p.write(ms_bytes(40, 7))
    p.tick()
    p.tick()
    assert [a.get_nowait(), a.get_nowait()] == [b.get_nowait(), b.get_nowait()]
    assert p.stats.readers == 2


def test_close_one_reader_other_continues():
    p = Player("p", "P")
    a, b = p.subscribe(), p.subscribe()
    a.close()
    p.tick()
    assert p.stats.readers == 1
    assert b.get_nowait() == pcm.SILENCE_TICK


def test_slow_reader_queue_is_bounded():
    p = Player("p", "P")
    r = p.subscribe()
    for _ in range(8):
        p.tick()
    assert r.qsize() == 5
    assert p.stats.reader_drops == 3


def test_reset_clears_buffer_and_bumps_generation():
    p = Player("p", "P")
    p.write(ms_bytes(60, 9))
    g = p.reset()
    assert g == 1 and p.stats.generation == 1
    assert p.stats.buffer_ms == 0
    r = p.subscribe()
    p.tick()
    assert r.get_nowait() == pcm.SILENCE_TICK


async def test_reader_async_iteration():
    p = Player("p", "P")
    r = p.subscribe()
    p.write(ms_bytes(20, 4))
    chunk = await asyncio.wait_for(r.__anext__(), 1)
    assert chunk == ms_bytes(20, 4)
    r.close()
    assert p.stats.readers == 0


async def test_pacing_is_1x():
    p = Player("p", "P")
    r = p.subscribe()
    start = time.monotonic()
    n = 0
    async for _ in r:
        n += 1
        if n == 25:
            break
    elapsed = time.monotonic() - start
    r.close()
    # first tick is immediate, then one per 20 ms
    assert 0.46 <= elapsed <= 0.56


async def test_close_readers_ends_waiting_iteration():
    p = Player("p", "P")
    r = p.subscribe()
    received = []

    async def consume():
        async for chunk in r:
            received.append(chunk)

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    p.close_readers()
    await asyncio.wait_for(task, 1)  # returns instead of waiting for the next chunk forever
    assert p.stats.readers == 0
