"""Box state for sidecars: the State MQTT event with its sequence number and the /api/boxState snapshot.

    make test_py TESTS=box_state
"""

import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sim import rtnl  # noqa: E402
from sim.box import Box  # noqa: E402
from sim.mqtt_broker import FakeBroker  # noqa: E402

BASE = urlparse(os.environ.get("TEDDYCLOUD_BASE_URL", "http://127.0.0.1:80"))
SANDBOX = os.environ.get("TC_SANDBOX")
HTTPS_API_PORT = int(os.environ.get("TEDDYCLOUD_HTTPS_API_PORT", "0"))
CN = "deadbeef0002"
# 8 bytes as the box sends them: the two 32-bit halves of the UID swapped, see reported()
UID_A = 0x130F8C3DE0040350  # reported as E0040350130F8C3D
UID_B = 0x130F0001E0040350  # reported as E0040350130F0001


def reported(raw):
    """The UID as TeddyCloud reports it (read_big_endian64 in handler_rtnl.c: the first 4 bytes become the low
    word, sign extended, the last 4 the high word), formatted like the TagValid topic."""
    lo, hi = raw >> 32, raw & 0xFFFFFFFF
    if lo & 0x80000000:
        lo |= 0xFFFFFFFF00000000
    return "%016X" % ((lo | hi << 32) & 0xFFFFFFFFFFFFFFFF)


A, B = reported(UID_A), reported(UID_B)

pytestmark = pytest.mark.skipif(not SANDBOX or not HTTPS_API_PORT, reason="needs the sandbox from tests/py/with_server.sh")


def api(method, path, body=None):
    import http.client

    conn = http.client.HTTPConnection(BASE.hostname, BASE.port, timeout=10)
    try:
        conn.request(method, path, body)
        resp = conn.getresponse()
        return resp.status, resp.read().decode(errors="replace")
    finally:
        conn.close()


@pytest.fixture(scope="module")
def broker(box):
    # the box is registered first: a box that registers while MQTT is connected subscribes its command topics
    # from the request thread, concurrently with the MQTT thread, and its request stalls (upstream race)
    box.rtnl(rtnl.frame(rtnl.volume_changed(5, -20)))
    b = FakeBroker()
    for key, value in (("mqtt.hostname", "127.0.0.1"), ("mqtt.port", str(b.port)), ("mqtt.topic", "tc/test"), ("mqtt.enabled", "true")):
        assert api("POST", f"/api/settings/set/{key}", value)[0] == 200
    b.wait_quiet()
    yield b
    api("POST", "/api/settings/set/mqtt.enabled", "false")
    b.close()


@pytest.fixture(scope="module")
def box():
    b = Box(CN, SANDBOX, BASE.hostname, HTTPS_API_PORT)
    assert b.request("GET", "/v1/time")[0] == 200  # registers the box (overlay)
    yield b
    b.close()


def state(payload):
    return json.loads(payload.decode())


def test_state_event_on_tag_place(broker, box):
    topic = f"tc/test/box/{CN}/State"
    box.rtnl(rtnl.frame(rtnl.tag_placed(UID_A)))
    first = state(broker.wait_for(topic, lambda p: state(p)["tag_uid"] == A))
    assert first["tag_valid"] is True
    assert first["box"] == CN
    assert first["seq"] >= 1
    assert isinstance(first["updated"], int)
    box.rtnl(rtnl.frame(rtnl.tag_placed(UID_B)))
    second = state(broker.wait_for(topic, lambda p: state(p)["tag_uid"] == B))
    assert second["seq"] > first["seq"]


def test_state_event_on_tag_removed(broker, box):
    topic = f"tc/test/box/{CN}/State"
    box.rtnl(rtnl.frame(rtnl.tag_placed(UID_A)))
    broker.wait_for(topic, lambda p: state(p)["tag_valid"])
    box.rtnl(rtnl.frame(rtnl.tag_removed(UID_A)))
    gone = state(broker.wait_for(topic, lambda p: not state(p)["tag_valid"]))
    assert gone["tag_uid"] == ""


def snapshot():
    status, body = api("GET", "/api/boxState")
    assert status == 200, body
    return json.loads(body)


def box_entry(snap):
    return next(b for b in snap["boxes"] if b["box"] == CN)


def test_box_state_snapshot_lists_box_with_tag(box):
    box.rtnl(rtnl.frame(rtnl.tag_placed(UID_A)))
    time.sleep(0.3)
    snap = snapshot()
    entry = box_entry(snap)
    assert entry["tag_uid"] == A
    assert entry["tag_valid"] is True
    assert entry["seq"] == snap["seq"] and snap["seq"] >= 1


def test_box_state_after_removal(box):
    box.rtnl(rtnl.frame(rtnl.tag_placed(UID_A)))
    time.sleep(0.3)
    before = snapshot()["seq"]
    box.rtnl(rtnl.frame(rtnl.tag_removed(UID_A)))
    time.sleep(0.3)
    snap = snapshot()
    entry = box_entry(snap)
    assert entry["tag_valid"] is False and entry["tag_uid"] == ""
    assert snap["seq"] > before


def test_snapshot_seq_matches_latest_event(broker, box):
    box.rtnl(rtnl.frame(rtnl.tag_placed(UID_B)))
    event = state(broker.wait_for(f"tc/test/box/{CN}/State", lambda p: state(p)["tag_uid"] == B))
    time.sleep(0.2)
    assert snapshot()["seq"] >= event["seq"]
