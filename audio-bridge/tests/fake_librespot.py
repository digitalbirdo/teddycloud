"""Stands in for go-librespot in tests: logs its config, then writes 44.1 kHz s16le stereo into the
configured FIFO in real time, closing and reopening it like go-librespot does between tracks."""

import os
import struct
import sys
import time

import yaml

config_dir = sys.argv[sys.argv.index("--config_dir") + 1]  # like the real CLI: -config_dir would parse as -c onfig_dir
config = open(os.path.join(config_dir, "config.yml")).read()
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(config + "\n===\n")
if os.environ.get("FAKE_EXIT"):
    sys.exit(3)
pipe = yaml.safe_load(config)["audio_output_pipe"]
chunk = struct.pack("<hh", 2000, -2000) * 441  # 10 ms
while True:
    with open(pipe, "wb", buffering=0) as f:  # a "track"
        deadline = time.monotonic()
        for _ in range(20):
            f.write(chunk)
            deadline += 0.01
            time.sleep(max(0, deadline - time.monotonic()))
    time.sleep(0.05)
