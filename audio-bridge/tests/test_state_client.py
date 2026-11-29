import pytest

from teddy_audio_bridge.teddycloud import (
    BoxStateTracker,
    Snapshot,
    parse_tag_payload,
    ruid,
    topic_filters,
    topic_box_item,
)


def test_parse_tag_payload():
    assert parse_tag_payload("E0040350130F8C3D") == ("placed", "E0040350130F8C3D")
    assert parse_tag_payload("e0040350130f8c3d") == ("placed", "E0040350130F8C3D")
    assert parse_tag_payload("-E0040350130F8C3D") == ("removed", "E0040350130F8C3D")
    assert parse_tag_payload("") == ("cleared", None)
    with pytest.raises(ValueError):
        parse_tag_payload("garbage")


def test_ruid():
    assert ruid("E0040350130F8C3D") == "3d8c0f13500304e0"


def test_custom_prefix():
    assert topic_filters("tc/home") == ["tc/home/box/+/State", "tc/home/box/+/TagValid", "tc/home/status"]
    assert topic_box_item("tc/home", "tc/home/box/abc123/TagValid") == ("abc123", "TagValid")
    assert topic_box_item("tc/home", "teddyCloud/box/abc123/TagValid") is None


def snap(seq, *boxes):
    return Snapshot(
        seq=seq,
        boxes=[{"box": b, "tag_uid": uid or "", "tag_valid": bool(uid), "playback": False, "seq": seq} for b, uid in boxes],
    )


def test_snapshot_then_stale_event_ignored():
    changes = []
    t = BoxStateTracker(on_change=lambda *a: changes.append(a))
    t.apply_snapshot(snap(10, ("box1", "E0040350130F8C3D")))
    assert changes == [("box1", None, "E0040350130F8C3D")]
    stale = {"seq": 9, "box": "box1", "tag_uid": "", "tag_valid": False, "playback": False}
    assert t.apply_state_event("box1", stale) is False
    assert t.boxes["box1"].tag_uid == "E0040350130F8C3D"
    fresh = {"seq": 11, "box": "box1", "tag_uid": "", "tag_valid": False, "playback": False}
    assert t.apply_state_event("box1", fresh) is True
    assert changes[-1] == ("box1", "E0040350130F8C3D", None)


def test_snapshot_clears_boxes_missing_a_tag():
    changes = []
    t = BoxStateTracker(on_change=lambda *a: changes.append(a))
    t.apply_tag_event("box1", "E0040350130F8C3D")
    t.apply_snapshot(snap(3, ("box1", None)))
    assert changes[-1] == ("box1", "E0040350130F8C3D", None)


def test_duplicate_tag_event_no_change():
    changes = []
    t = BoxStateTracker(on_change=lambda *a: changes.append(a))
    t.apply_tag_event("box1", "E0040350130F8C3D")
    t.apply_tag_event("box1", "E0040350130F8C3D")
    assert changes == [("box1", None, "E0040350130F8C3D")]
    t.apply_tag_event("box1", "-E0040350130F8C3D")
    assert changes[-1] == ("box1", "E0040350130F8C3D", None)


def test_cleared_payload_removes_tag():
    # TeddyCloud publishes "" on TagValid when playback stops or an invalid tag is placed
    changes = []
    t = BoxStateTracker(on_change=lambda *a: changes.append(a))
    t.apply_tag_event("box1", "E0040350130F8C3D")
    t.apply_tag_event("box1", "")
    assert changes[-1] == ("box1", "E0040350130F8C3D", None)


def test_removal_of_other_uid_ignored():
    changes = []
    t = BoxStateTracker(on_change=lambda *a: changes.append(a))
    t.apply_tag_event("box1", "E0040350130F8C3D")
    t.apply_tag_event("box1", "-E0040350130F0000")
    assert t.boxes["box1"].tag_uid == "E0040350130F8C3D"


def test_tag_events_ignored_once_state_events_seen():
    t = BoxStateTracker(on_change=lambda *a: None)
    t.apply_state_event("box1", {"seq": 1, "box": "box1", "tag_uid": "E0040350130F8C3D", "tag_valid": True, "playback": True})
    t.apply_tag_event("box1", "-E0040350130F8C3D")
    assert t.boxes["box1"].tag_uid == "E0040350130F8C3D"


def test_handle_message_routes_by_prefix():
    from teddy_audio_bridge.teddycloud import handle_message

    t = BoxStateTracker()
    handle_message("tc/home", t, "tc/home/box/b1/TagValid", b"E0040350130F8C3D")
    handle_message("tc/home", t, "other/box/b2/TagValid", b"E0040350130F8C3D")
    handle_message("tc/home", t, "tc/home/box/b3/State", b"not json")
    assert set(t.boxes) == {"b1"}


def test_snapshot_after_teddycloud_restart_resets_seq():
    t = BoxStateTracker()
    t.apply_snapshot(snap(50, ("box1", "E0040350130F8C3D")))
    # TeddyCloud restarted: its sequence starts over
    t.apply_snapshot(snap(2, ("box1", None)))
    assert t.boxes["box1"].tag_uid is None
    fresh = {"seq": 3, "box": "box1", "tag_uid": "E0040350130F8C3D", "tag_valid": True, "playback": False}
    assert t.apply_state_event("box1", fresh) is True


def test_status_online_requests_resync():
    from teddy_audio_bridge.teddycloud import handle_message

    t = BoxStateTracker()
    assert handle_message("tc", t, "tc/status", b"online") == "resync"
    assert handle_message("tc", t, "tc/status", b"offline") is None
    assert handle_message("tc", t, "tc/box/b1/TagValid", b"") is None


def test_topic_filters_include_status():
    assert "tc/status" in topic_filters("tc")
