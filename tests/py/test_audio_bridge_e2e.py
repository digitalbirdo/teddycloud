"""End to end: the audio bridge (audio-bridge/) serves a tone, TeddyCloud streams it to a simulated box.

    make test_py TESTS=audio_bridge_e2e
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sim import profiles, rtnl, taf  # noqa: E402
from sim.box import Box  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
BASE = urlparse(os.environ.get("TEDDYCLOUD_BASE_URL", "http://127.0.0.1:80"))
SANDBOX = os.environ.get("TC_SANDBOX")
HTTPS_API_PORT = int(os.environ.get("TEDDYCLOUD_HTTPS_API_PORT", "0"))
UID = "E0040350DEADBEEF"

pytestmark = pytest.mark.skipif(not SANDBOX or not HTTPS_API_PORT, reason="needs the sandbox from tests/py/with_server.sh")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def bridge(tmp_path_factory):
    port = free_port()
    cfg = tmp_path_factory.mktemp("bridge") / "config.yaml"
    cfg.write_text(
        f"""
listen: {{host: 127.0.0.1, port: {port}}}
public_url: http://127.0.0.1:{port}
teddycloud: {{url: "http://{BASE.hostname}:{BASE.port}"}}
mqtt: {{host: 127.0.0.1, port: {free_port()}, prefix: teddyCloud}}
players:
  - {{id: kitchen, name: Kitchen, figures: [{UID}], source: {{type: tone, freq: 440}}}}
"""
    )
    env = dict(os.environ, PYTHONPATH=str(REPO / "audio-bridge"))
    proc = subprocess.Popen([sys.executable, "-m", "teddy_audio_bridge", "run", "-c", cfg], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{url}/status", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("bridge did not start: " + proc.stdout.read().decode(errors="replace"))
    prov = subprocess.run([sys.executable, "-m", "teddy_audio_bridge", "provision", "-c", cfg], env=env,
                          capture_output=True, text=True, timeout=30)
    assert prov.returncode == 0, prov.stdout + prov.stderr
    yield url
    proc.terminate()
    proc.wait(timeout=5)


def status(url):
    return json.load(urllib.request.urlopen(f"{url}/status", timeout=2))


def ruid(uid):
    return bytes.fromhex(uid)[::-1].hex()


def test_bridge_stream_reaches_box(bridge):
    import http.client

    conn = http.client.HTTPConnection(BASE.hostname, BASE.port, timeout=10)
    conn.request("POST", "/api/settings/set/encode.low_latency_buffer_ms", "300")
    assert conn.getresponse().status == 200
    conn.close()

    box = Box("deadbeef0004", SANDBOX, BASE.hostname, HTTPS_API_PORT)
    try:
        box.rtnl(rtnl.frame(rtnl.tag_placed(int(UID, 16))))
        s = box.connect()
        s.settimeout(30)
        start = time.monotonic()
        s.sendall(f"GET /v2/content/{ruid(UID)} HTTP/1.1\r\nHost: {box.host}\r\nUser-Agent: {box.user_agent}\r\n"
                  f"Authorization: {profiles.AUTHORIZATION}\r\n\r\n".encode())
        buf, first_block = b"", None
        while True:
            chunk = s.recv(65536)
            assert chunk, "stream ended"
            buf += chunk
            if b"\r\n\r\n" in buf:
                body = buf.split(b"\r\n\r\n", 1)[1]
                if first_block is None and len(body) >= 4096:
                    first_block = time.monotonic() - start
                if len(body) >= 3 * 4096:
                    break
        readers = status(bridge)["players"]["kitchen"]["readers"]
        s.close()
    finally:
        box.close()

    assert taf.parse_header(body[:4096]) is not None
    assert body[4096:4100] == b"OggS"  # audio blocks are Ogg pages, so the tone was encoded
    print(f"first TAF block after {first_block:.3f} s, 3 blocks after {time.monotonic() - start:.3f} s")
    assert first_block < 1.5
    assert readers == 1
