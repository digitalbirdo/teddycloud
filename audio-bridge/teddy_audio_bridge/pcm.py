"""Internal PCM format: 48 kHz, stereo, signed 16-bit little-endian."""

import struct

RATE = 48000
CHANNELS = 2
FRAME_BYTES = 4
TICK_MS = 20
TICK_BYTES = RATE * TICK_MS // 1000 * FRAME_BYTES
SILENCE_TICK = bytes(TICK_BYTES)

_STREAMING_SIZE = 0xFFFFFFFF


def ms_to_bytes(ms: int) -> int:
    return RATE * ms // 1000 * FRAME_BYTES


def bytes_to_ms(n: int) -> int:
    return n // FRAME_BYTES * 1000 // RATE


def wav_header() -> bytes:
    """WAV header for an endless stream: both size fields are 0xFFFFFFFF."""
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        _STREAMING_SIZE,
        b"WAVE",
        b"fmt ",
        16,
        1,
        CHANNELS,
        RATE,
        RATE * FRAME_BYTES,
        FRAME_BYTES,
        16,
        b"data",
        _STREAMING_SIZE,
    )
