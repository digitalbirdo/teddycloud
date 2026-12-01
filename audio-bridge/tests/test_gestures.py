import asyncio

from teddy_audio_bridge.controller import Controller, SkipRegistry
from teddy_audio_bridge.player import Player
from teddy_audio_bridge.teddycloud import BoxStateTracker, handle_message, topic_filters

A = "E0040350130F8C3D"


def test_knock_topics_subscribed():
    filters = topic_filters("tc")
    assert "tc/box/+/KnockForward" in filters and "tc/box/+/KnockBackward" in filters


def test_knock_events_reach_gesture_listeners():
    t = BoxStateTracker()
    seen = []
    t.add_gesture_listener(lambda box, action: seen.append((box, action)))
    handle_message("tc", t, "tc/box/b1/KnockForward", b'{"event_type": "triggered"}')
    handle_message("tc", t, "tc/box/b1/KnockBackward", b'{"event_type": "triggered"}')
    handle_message("tc", t, "tc/box/b1/KnockForward", b"")  # HA clears the event entity: no gesture
    assert seen == [("b1", "next"), ("b1", "previous")]


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, name):
        async def skip(action):
            self.calls.append((name, action))

        return skip


def setup():
    players = {"p1": Player("p1", "One"), "spotify-url": Player("spotify-url", "TeddyCloud")}
    tracker = BoxStateTracker()
    skips = SkipRegistry()
    ctl = Controller(players, {A: "p1"}, tracker, skips=skips)
    return players, tracker, skips, ctl


async def test_skip_goes_to_the_active_source_of_the_boxs_player():
    players, tracker, skips, ctl = setup()
    rec = Recorder()
    skips.register("p1", "spotify", rec("spotify"))
    skips.register("p1", "sendspin", rec("sendspin"))
    tracker.apply_tag_event("b1", A)
    players["p1"].subscribe()  # TeddyCloud reads this player
    players["p1"].write(b"\x01\x00" * 1920, source="sendspin")
    await ctl.on_gesture_async("b1", "next")
    players["p1"].write(b"\x01\x00" * 1920, source="spotify")  # spotify takes over
    await ctl.on_gesture_async("b1", "previous")
    assert rec.calls == [("sendspin", "next"), ("spotify", "previous")]


async def test_source_without_skip_is_ignored(caplog):
    caplog.set_level("INFO")
    players, tracker, skips, ctl = setup()
    tracker.apply_tag_event("b1", A)
    players["p1"].subscribe()  # TeddyCloud reads this player
    players["p1"].write(b"\x01\x00" * 1920, source="airplay")
    await ctl.on_gesture_async("b1", "next")  # no error
    assert "airplay" in caplog.text


async def test_unconfigured_figure_skips_the_url_player_when_it_streams():
    players, tracker, skips, ctl = setup()
    rec = Recorder()
    skips.register("spotify-url", "spotify", rec("url"))
    tracker.apply_tag_event("b1", "E0040350130F0009")  # not a configured figure: a Spotify URL figure
    await ctl.on_gesture_async("b1", "next")
    assert rec.calls == []  # nothing streams from the URL player yet
    reader = players["spotify-url"].subscribe()
    await ctl.on_gesture_async("b1", "next")
    reader.close()
    assert rec.calls == [("url", "next")]


async def test_failing_skip_is_logged(caplog):
    players, tracker, skips, ctl = setup()

    async def boom(action):
        raise RuntimeError("go-librespot down")

    skips.register("p1", "spotify", boom)
    tracker.apply_tag_event("b1", A)
    players["p1"].subscribe()  # TeddyCloud reads this player
    players["p1"].write(b"\x01\x00" * 1920, source="spotify")
    await ctl.on_gesture_async("b1", "next")
    assert "go-librespot down" in caplog.text


def test_gesture_listener_schedules_skip():
    async def main():
        players, tracker, skips, ctl = setup()
        rec = Recorder()
        skips.register("p1", "spotify", rec("spotify"))
        tracker.apply_tag_event("b1", A)
        players["p1"].subscribe()  # TeddyCloud reads this player
        players["p1"].write(b"\x01\x00" * 1920, source="spotify")
        handle_message("tc", tracker, "tc/box/b1/KnockForward", b'{"event_type": "triggered"}')
        await asyncio.sleep(0.05)
        return rec.calls

    assert asyncio.run(main()) == [("spotify", "next")]


async def test_librespot_api_next_prev(aiohttp_server):
    from aiohttp import web

    from teddy_audio_bridge.sources.spotify_url import LibrespotApi

    hits = []

    async def handler(request):
        body = await request.json() if request.can_read_body else None
        hits.append((request.path, body))
        return web.Response()

    app = web.Application()
    app.router.add_post("/player/next", handler)
    app.router.add_post("/player/prev", handler)
    server = await aiohttp_server(app)
    api = LibrespotApi(server.port, host="127.0.0.1")
    await api.skip("next")
    await api.skip("previous")
    # previous always goes back a song: with the box's delay nobody can knock twice within 3 s
    assert hits == [("/player/next", None), ("/player/prev", {"allow_seeking": False})]


def test_spotify_registers_skips_for_every_instance(tmp_path):
    from teddy_audio_bridge.config import load_config
    from teddy_audio_bridge.sources import spotify

    p = tmp_path / "c.yaml"
    p.write_text("spotify: {url_streams: true}\nplayers:\n  - {id: a, name: A, source: {type: spotify}}\n")
    skips = SkipRegistry()
    spotify.register_skips(load_config(p), skips)
    assert skips.get("a", "spotify") is not None
    assert skips.get("spotify-url", "spotify") is not None


async def test_sendspin_client_can_control_and_registers_skip(tmp_path):
    import pytest

    pytest.importorskip("aiosendspin")
    from aiosendspin.models.types import MediaCommand, Roles

    from teddy_audio_bridge.sources import sendspin

    client = await sendspin.build_client(sendspin.Instance("a", "A", 0), tmp_path, Player("a", "A"))
    assert Roles.CONTROLLER in client.roles

    sent = []

    class FakeClient:
        async def send_group_command(self, command):
            sent.append(command)

    skips = SkipRegistry()
    sendspin.register_skip(skips, "a", FakeClient())
    await skips.get("a", "sendspin")("next")
    await skips.get("a", "sendspin")("previous")
    assert sent == [MediaCommand.NEXT, MediaCommand.PREVIOUS]


async def test_configured_figure_streaming_a_spotify_url_skips_the_url_player():
    """The figure is a configured player but its content.json now names a Spotify URL: TeddyCloud reads the
    URL player, not the configured one."""
    players, tracker, skips, ctl = setup()
    rec = Recorder()
    skips.register("spotify-url", "spotify", rec("url"))
    skips.register("p1", "spotify", rec("p1"))
    tracker.apply_tag_event("b1", A)  # configured for p1, which nobody reads
    reader = players["spotify-url"].subscribe()
    await ctl.on_gesture_async("b1", "next")
    reader.close()
    assert rec.calls == [("url", "next")]


async def test_figure_without_mapping_skips_the_only_player_being_read():
    """Figures linked with `assign` aren't in the config: the open streams tell which player the box plays."""
    players = {"toniebox": Player("toniebox", "Toniebox"), "spotify-url": Player("spotify-url", "TeddyCloud")}
    tracker = BoxStateTracker()
    skips = SkipRegistry()
    ctl = Controller(players, {}, tracker, skips=skips)
    rec = Recorder()
    skips.register("toniebox", "sendspin", rec("toniebox"))
    tracker.apply_tag_event("b1", A)
    players["toniebox"].subscribe()
    players["toniebox"].write(b"\x01\x00" * 1920, source="sendspin")
    await ctl.on_gesture_async("b1", "next")
    assert rec.calls == [("toniebox", "next")]


async def test_ambiguous_open_streams_skip_nothing(caplog):
    caplog.set_level("INFO")
    players = {"a": Player("a", "A"), "b": Player("b", "B")}
    tracker = BoxStateTracker()
    skips = SkipRegistry()
    ctl = Controller(players, {}, tracker, skips=skips)
    rec = Recorder()
    skips.register("a", "spotify", rec("a"))
    skips.register("b", "spotify", rec("b"))
    tracker.apply_tag_event("b1", A)
    players["a"].subscribe()
    players["b"].subscribe()  # two boxes play two players: a knock can't be matched without figures
    await ctl.on_gesture_async("b1", "next")
    assert rec.calls == [] and "several" in caplog.text
