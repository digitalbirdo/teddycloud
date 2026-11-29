# Latency measurements

## Simulated box (tests/py/test_audio_bridge_e2e.py)

From the box's content request to the first TAF audio block. It uses the tone source, Opus at 96 kbit/s
(4096-byte blocks ≈ 341 ms of audio) and runs on an ASan build.

| Build | Settings | First block | 3 blocks |
|---|---|---|---|
| upstream behaviour (no `stream_low_latency`) | sweep 2000 ms + buffer 2000 ms | 4.30 s | 4.56 s (burst) |
| this branch | `stream_low_latency`, `low_latency_buffer_ms=300` | 0.60 s | 1.37 s (1x) |

Upstream encodes the whole lead and sends it in one burst, so the box starts about 4 s behind the live
signal and stays there. With the low-latency profile the box is about 0.6 s behind, plus its own buffer.

ffmpeg probing alone, reading 3 s of the bridge's WAV over HTTP: 4.3 s with default probing, 3.3 s with
`-probesize 32 -analyzeduration 0 -fflags nobuffer`.

## Real box

Still to do (spec 8.1 t5): place a provisioned figure, then measure the time from placing to sound and
the delay of a change in the tone with an external microphone.
