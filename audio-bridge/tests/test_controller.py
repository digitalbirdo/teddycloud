from teddy_audio_bridge.controller import Controller
from teddy_audio_bridge.player import Player
from teddy_audio_bridge.teddycloud import BoxStateTracker

A, B = "E0040350130F8C3D", "E0040350130F0001"


def setup():
    players = {"p1": Player("p1", "One"), "p2": Player("p2", "Two")}
    tracker = BoxStateTracker()
    ctl = Controller(players, {A: "p1", B: "p2"}, tracker)
    return players, tracker, ctl


def test_place_activates_player_and_resets():
    players, tracker, ctl = setup()
    players["p1"].write(bytes(3840))
    tracker.apply_tag_event("box1", A)
    assert ctl.active_boxes["p1"] == {"box1"}
    assert players["p1"].generation == 1
    assert players["p1"].stats.buffer_ms == 0


def test_swap_figure_resets_generation():
    players, tracker, ctl = setup()
    tracker.apply_tag_event("box1", A)
    players["p2"].write(bytes(3840))
    tracker.apply_tag_event("box1", B)
    assert players["p1"].generation == 2  # reset on activate and when its last box left
    assert players["p2"].generation == 1 and players["p2"].stats.buffer_ms == 0
    assert ctl.active_boxes["p1"] == set() and ctl.active_boxes["p2"] == {"box1"}


def test_second_box_same_figure_shares_player_without_reset():
    players, tracker, ctl = setup()
    tracker.apply_tag_event("box1", A)
    tracker.apply_tag_event("box2", A)
    assert ctl.active_boxes["p1"] == {"box1", "box2"}
    assert players["p1"].generation == 1
    tracker.apply_tag_event("box1", "-" + A)
    assert players["p1"].generation == 1
    tracker.apply_tag_event("box2", "-" + A)
    assert players["p1"].generation == 2


def test_unknown_figure_ignored():
    players, tracker, ctl = setup()
    tracker.apply_tag_event("box1", "0000000000000001")
    assert all(not boxes for boxes in ctl.active_boxes.values())
    assert ctl.status()["boxes"]["box1"]["player"] is None


def test_status_lists_boxes_and_players():
    players, tracker, ctl = setup()
    tracker.apply_tag_event("box1", A)
    s = ctl.status()
    assert s["boxes"]["box1"] == {"tag_uid": A, "player": "p1", "playback": False}
    assert s["players"]["p1"]["boxes"] == ["box1"]
    assert s["players"]["p1"]["readers"] == 0
