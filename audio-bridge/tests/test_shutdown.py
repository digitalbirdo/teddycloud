import os
import signal
import subprocess
import sys
import time
from pathlib import Path

FAKE = Path(__file__).with_name("fake_librespot.py")


def test_sigterm_stops_child_processes(tmp_path):
    wrapper = tmp_path / "go-librespot"
    wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} \"$@\"\n")
    wrapper.chmod(0o755)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"""
listen: {{host: 127.0.0.1, port: 0}}
teddycloud: {{url: "http://127.0.0.1:9"}}
mqtt: {{host: 127.0.0.1, port: 9}}
spotify: {{binary: {wrapper}, state_dir: {tmp_path / "spotify"}}}
players:
  - {{id: a, name: A, source: {{type: spotify}}}}
"""
    )
    env = dict(os.environ, FAKE_LOG=str(tmp_path / "log"), PYTHONPATH=str(Path(__file__).parents[1]))
    bridge = subprocess.Popen([sys.executable, "-m", "teddy_audio_bridge", "run", "-c", cfg], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if (tmp_path / "log").exists():
                break
            time.sleep(0.1)
        else:
            raise AssertionError("child never started")
        time.sleep(0.3)
        child = subprocess.run(["pgrep", "-f", f"{FAKE} --config_dir {tmp_path}"], capture_output=True, text=True).stdout.split()
        assert child, "child not found"
        bridge.send_signal(signal.SIGTERM)
        assert bridge.wait(timeout=10) == 0
        for _ in range(50):
            alive = subprocess.run(["pgrep", "-f", f"{FAKE} --config_dir {tmp_path}"], capture_output=True, text=True).stdout.split()
            if not alive:
                break
            time.sleep(0.1)
        assert not alive, f"child still running after SIGTERM: {alive}"
    finally:
        if bridge.poll() is None:
            bridge.kill()
        subprocess.run(["pkill", "-f", f"{FAKE} --config_dir {tmp_path}"])


def test_sigterm_with_open_stream_exits_quickly(tmp_path):
    """TeddyCloud keeps /stream/<player>.wav open; shutdown must not wait for it to hang up."""
    import socket
    import urllib.request

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"""
listen: {{host: 127.0.0.1, port: {port}}}
teddycloud: {{url: "http://127.0.0.1:9"}}
mqtt: {{host: 127.0.0.1, port: 9}}
players:
  - {{id: a, name: A, source: {{type: tone}}}}
"""
    )
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).parents[1]))
    bridge = subprocess.Popen([sys.executable, "-m", "teddy_audio_bridge", "run", "-c", cfg], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                stream = urllib.request.urlopen(f"http://127.0.0.1:{port}/stream/a.wav", timeout=5)
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("bridge did not start")
        stream.read(44 + 3840)
        started = time.monotonic()
        bridge.send_signal(signal.SIGTERM)
        assert bridge.wait(timeout=30) == 0
        assert time.monotonic() - started < 8, f"shutdown took {time.monotonic() - started:.1f} s"
        stream.close()
    finally:
        if bridge.poll() is None:
            bridge.kill()
