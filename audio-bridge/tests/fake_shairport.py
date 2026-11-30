"""Stands in for shairport-sync in tests: checks its config, then writes 44.1 kHz s16le stereo to stdout
in real time (or exits at once with FAKE_EXIT=1)."""

import os
import struct
import sys
import time

conf = sys.argv[sys.argv.index("-c") + 1]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(open(conf).read() + "\n---\n")
    log.write(" ".join(sys.argv[1:]) + "\n===\n")
if os.environ.get("FAKE_EXIT"):
    sys.exit(3)
frame = struct.pack("<hh", 1000, -1000)
chunk = frame * 441  # 10 ms
deadline = time.monotonic()
while True:
    sys.stdout.buffer.write(chunk)
    sys.stdout.buffer.flush()
    deadline += 0.01
    time.sleep(max(0, deadline - time.monotonic()))
