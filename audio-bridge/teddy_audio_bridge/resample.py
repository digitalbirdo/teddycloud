"""Sample rate conversion into the bridge's 48 kHz stereo s16le."""

from __future__ import annotations

import numpy as np
import soxr

from . import pcm


class Resampler:
    """Streaming conversion of stereo s16le from `rate` to 48 kHz. Keeps partial frames between calls."""

    def __init__(self, rate: int = 44100):
        self._stream = soxr.ResampleStream(rate, pcm.RATE, pcm.CHANNELS, dtype="int16")
        self._partial = b""

    def feed(self, data: bytes) -> bytes:
        data = self._partial + data
        whole = len(data) - len(data) % pcm.FRAME_BYTES
        self._partial = data[whole:]
        if not whole:
            return b""
        frames = np.frombuffer(data[:whole], dtype="<i2").reshape(-1, pcm.CHANNELS)
        return self._stream.resample_chunk(frames).astype("<i2").tobytes()


def apply_gain(data: bytes, gain: float) -> bytes:
    """Scales s16le samples; gain 1.0 returns the data unchanged."""
    if gain >= 1.0:
        return data
    samples = np.frombuffer(data, dtype="<i2").astype(np.float32) * max(gain, 0.0)
    return samples.astype("<i2").tobytes()
