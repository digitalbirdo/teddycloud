"""Tags with stream_low_latency in their content.json: no sweep, encode.low_latency_buffer_ms of lead, and a
returning box always starts over.

    make test_py TESTS=stream_low_latency
"""

import os
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sim import profiles  # noqa: E402
from sim.box import Box  # noqa: E402

BASE = urlparse(os.environ.get("TEDDYCLOUD_BASE_URL", "http://127.0.0.1:80"))
SANDBOX = os.environ.get("TC_SANDBOX")
HTTPS_API_PORT = int(os.environ.get("TEDDYCLOUD_HTTPS_API_PORT", "0"))
STREAM_MAX_SIZE = 251658239

pytestmark = pytest.mark.skipif(not SANDBOX or not HTTPS_API_PORT, reason="needs the sandbox from tests/py/with_server.sh")

WAV_HEADER = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 0xFFFFFFFF, b"WAVE", b"fmt ", 16, 1, 2, 48000, 192000, 4, 16, b"data", 0xFFFFFFFF)
TICK = bytes(3840)  # 20 ms of silence


class LiveWav(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.end_headers()
        try:
            self.wfile.write(WAV_HEADER)
            deadline = time.monotonic()
            while True:
                self.wfile.write(TICK)
                deadline += 0.02
                time.sleep(max(0, deadline - time.monotonic()))
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def live_source():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), LiveWav)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/live.wav"
    srv.shutdown()


def api(method, path, body=None, headers=None):
    import http.client

    conn = http.client.HTTPConnection(BASE.hostname, BASE.port, timeout=10)
    try:
        conn.request(method, path, body, headers or {})
        resp = conn.getresponse()
        return resp.status, resp.read().decode(errors="replace")
    finally:
        conn.close()


@pytest.fixture(scope="module")
def box():
    b = Box("deadbeef0003", SANDBOX, BASE.hostname, HTTPS_API_PORT)
    yield b
    b.close()


def set_content(ruid, **fields):
    body = urlencode(fields)
    status, text = api("POST", f"/content/json/set/{ruid}", body, {"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 200, text


def open_stream(box, ruid, headers=None):
    """GET the content; returns (socket, status line, headers, time of request, already read body bytes)."""
    s = box.connect()
    s.settimeout(30)
    extra = "".join(f"{k}: {v}\r\n" for k, v in dict({"Authorization": profiles.AUTHORIZATION}, **(headers or {})).items())
    start = time.monotonic()
    s.sendall(f"GET /v2/content/{ruid} HTTP/1.1\r\nHost: {box.host}\r\nUser-Agent: {box.user_agent}\r\n{extra}\r\n".encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = s.recv(65536)
        assert chunk, "connection closed before headers"
        buf += chunk
    head, body = buf.split(b"\r\n\r\n", 1)
    lines = head.decode().split("\r\n")
    return s, lines[0], dict(l.split(": ", 1) for l in lines[1:] if ": " in l), start, body


def first_block_after(box, ruid):
    s, status, headers, start, body = open_stream(box, ruid)
    try:
        assert " 200 " in status + " ", status
        while len(body) < 4096:
            chunk = s.recv(65536)
            assert chunk
            body += chunk
        return time.monotonic() - start
    finally:
        s.close()


def test_low_latency_tag_starts_within_budget(box, live_source):
    ruid = box.mac[4:] + "500304e0"
    assert api("POST", "/api/settings/set/encode.low_latency_buffer_ms", "300")[0] == 200
    set_content(ruid, source=live_source, stream_low_latency="true")
    assert first_block_after(box, ruid) < 1.5


def test_low_latency_tag_restarts_on_range_request(box, live_source):
    ruid = box.mac[4:] + "500304e0"
    set_content(ruid, source=live_source, stream_low_latency="true")
    first_block_after(box, ruid)
    time.sleep(0.5)  # let the stream task stop after the box went away
    s, status, headers, _, _ = open_stream(box, ruid, {"Range": "bytes=4096-"})
    s.close()
    # the box must not be allowed to resume the endless stream: either a range of the real (finite) file,
    # or the whole stream again from offset 0
    if " 206 " in status + " ":
        assert int(headers["Content-Range"].rsplit("/", 1)[1]) != STREAM_MAX_SIZE, headers
    else:
        assert " 200 " in status + " ", status


def test_quick_rerequest_waits_for_previous_stream(box, live_source):
    """A request right after the previous one of the same box must not reuse its stream context while the
    old stream task still runs (use after free under ASan)."""
    ruid = box.mac[4:] + "500304e0"
    set_content(ruid, source=live_source, stream_low_latency="true")
    for _ in range(3):
        first_block_after(box, ruid)
        time.sleep(0.5)
        s, *_ = open_stream(box, ruid, {"Range": "bytes=4096-"})
        s.close()
    assert api("GET", "/web/")[0] in (200, 302, 404)  # server still alive


def test_regular_stream_tag_keeps_sweep(box, live_source):
    ruid = box.mac[4:6] + "aa" + box.mac[8:] + "500304e0"
    set_content(ruid, source=live_source)
    assert first_block_after(box, ruid) >= 2.0
