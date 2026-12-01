import asyncio

import pytest

from teddy_audio_bridge import pcm
from teddy_audio_bridge.http_out import make_app
from teddy_audio_bridge.player import Player
from teddy_audio_bridge.sources import spotify_url

PL = "37i9dQZF1DXcBWIGoYBM5M"


@pytest.mark.parametrize(
    "text",
    [
        f"spotify:playlist:{PL}",
        f"https://open.spotify.com/playlist/{PL}?si=abc123",
        f"https://open.spotify.com/intl-de/playlist/{PL}",
        f"playlist/{PL}",
    ],
)
def test_parse_ref(text):
    assert spotify_url.parse_ref(text) == ("playlist", PL)


@pytest.mark.parametrize("kind", ["album", "track", "artist", "show", "episode"])
def test_parse_ref_kinds(kind):
    assert spotify_url.parse_ref(f"spotify:{kind}:{PL}") == (kind, PL)


@pytest.mark.parametrize("text", ["spotify:user:abc", f"spotify:playlist:{PL[:-1]}", "https://example.com/playlist/x", "", f"spotify:playlist:{PL}/../x"])
def test_parse_ref_rejects(text):
    with pytest.raises(ValueError):
        spotify_url.parse_ref(text)


def test_stream_path():
    assert spotify_url.stream_path("playlist", PL) == f"/spotify/playlist/{PL}.wav"


class FakeApi:
    def __init__(self):
        self.calls = []

    async def play(self, uri):
        self.calls.append(("play", uri))

    async def pause(self):
        self.calls.append(("pause",))

    async def resume(self):
        self.calls.append(("resume",))


def make(grace=0.05):
    api = FakeApi()
    player = Player("spotify-url", "TeddyCloud")
    return api, player, spotify_url.UrlStreams(api, player, pause_grace_s=grace)


async def test_first_open_plays_uri():
    api, player, ctl = make()
    await ctl.opened("playlist", PL)
    assert api.calls == [("play", f"spotify:playlist:{PL}")]


async def test_last_close_pauses_after_grace():
    api, player, ctl = make()
    await ctl.opened("playlist", PL)
    ctl.closed()
    await asyncio.sleep(0.1)
    assert api.calls[-1] == ("pause",)


async def test_quick_reopen_does_not_pause():
    # TeddyCloud re-requests right away (range request after a reconnect)
    api, player, ctl = make(grace=0.2)
    await ctl.opened("playlist", PL)
    ctl.closed()
    await ctl.opened("playlist", PL)
    await asyncio.sleep(0.3)
    assert api.calls == [("play", f"spotify:playlist:{PL}")]


async def test_same_uri_again_resumes():
    api, player, ctl = make()
    await ctl.opened("playlist", PL)
    ctl.closed()
    await asyncio.sleep(0.1)
    await ctl.opened("playlist", PL)
    assert api.calls == [("play", f"spotify:playlist:{PL}"), ("pause",), ("resume",)]


async def test_other_uri_plays_from_start_and_resets_buffer():
    api, player, ctl = make()
    await ctl.opened("playlist", PL)
    player.write(bytes(pcm.TICK_BYTES))
    ctl.closed()
    await asyncio.sleep(0.1)
    await ctl.opened("album", PL)
    assert api.calls[-1] == ("play", f"spotify:album:{PL}")
    assert player.stats.buffer_ms == 0


async def test_second_reader_same_uri_does_not_restart():
    api, player, ctl = make()
    await ctl.opened("playlist", PL)
    await ctl.opened("playlist", PL)  # same figure on a second box
    ctl.closed()
    await asyncio.sleep(0.1)
    assert api.calls == [("play", f"spotify:playlist:{PL}")]  # one reader left: no pause


async def test_api_failure_does_not_break_the_stream(caplog):
    class Failing(FakeApi):
        async def play(self, uri):
            raise ConnectionRefusedError("go-librespot not up")

    player = Player("spotify-url", "TeddyCloud")
    ctl = spotify_url.UrlStreams(Failing(), player, pause_grace_s=0.05)
    await ctl.opened("playlist", PL)  # logs, the box gets silence
    assert "go-librespot not up" in caplog.text


async def test_http_route(aiohttp_client):
    api, player, ctl = make()
    app = make_app({}, lambda: {}, url_streams=ctl)
    client = await aiohttp_client(app)
    resp = await client.get(f"/spotify/playlist/{PL}.wav")
    assert resp.status == 200
    assert (await resp.content.readexactly(44)) == pcm.wav_header()
    resp.close()
    assert api.calls[0] == ("play", f"spotify:playlist:{PL}")
    assert (await client.get("/spotify/user/abc.wav")).status == 404
    assert (await client.get(f"/spotify/playlist/{PL[:-2]}.wav")).status == 404


async def test_http_route_absent_without_url_streams(aiohttp_client):
    client = await aiohttp_client(make_app({}, lambda: {}))
    assert (await client.get(f"/spotify/playlist/{PL}.wav")).status == 404


def test_url_player_instance(tmp_path):
    from teddy_audio_bridge.config import load_config
    from teddy_audio_bridge.sources import spotify

    p = tmp_path / "c.yaml"
    p.write_text("spotify: {url_streams: true, port_base: 5400, api_port_base: 3800}\nplayers:\n  - {id: a, name: A, source: {type: spotify}}\n")
    cfg = load_config(p)
    insts = spotify.instances(cfg)
    assert [(i.player_id, i.name, i.zeroconf_port, i.api_port) for i in insts] == [
        ("a", "A", 5400, 3800),
        (spotify_url.URL_PLAYER_ID, "TeddyCloud", 5499, 3899),
    ]
    assert [i.discoverable for i in insts] == [True, False]
    p.write_text("players:\n  - {id: a, name: A, source: {type: spotify}}\n")
    assert [i.player_id for i in spotify.instances(load_config(p))] == ["a"]


async def test_assign_sets_figure_source(tmp_path, aiohttp_server):
    from aiohttp import web

    from teddy_audio_bridge.config import load_config
    from teddy_audio_bridge.provision import assign
    from teddy_audio_bridge.teddycloud import TeddyCloudApi

    calls = []

    async def set_json(request):
        calls.append((request.match_info["ruid"], dict(await request.post())))
        return web.Response(text="OK")

    app = web.Application()
    app.router.add_post("/content/json/set/{ruid}", set_json)
    server = await aiohttp_server(app)
    p = tmp_path / "c.yaml"
    p.write_text("public_url: http://bridge:8800\nspotify: {url_streams: true}\nplayers: []\n")
    api = TeddyCloudApi(str(server.make_url("")))
    line = await assign(load_config(p), api, "e0040350130f8c3d", f"https://open.spotify.com/playlist/{PL}?si=x")
    await api.close()
    assert calls == [("3d8c0f13500304e0", {"source": f"http://bridge:8800/spotify/playlist/{PL}.wav", "live": "true", "nocloud": "true", "stream_low_latency": "true"})]
    assert line == f"E0040350130F8C3D -> spotify:playlist:{PL}"


async def test_assign_rejects_bad_input(tmp_path):
    from teddy_audio_bridge.config import load_config
    from teddy_audio_bridge.provision import assign

    p = tmp_path / "c.yaml"
    p.write_text("spotify: {url_streams: true}\nplayers: []\n")
    with pytest.raises(ValueError):
        await assign(load_config(p), None, "nothex", f"spotify:playlist:{PL}")
    with pytest.raises(ValueError):
        await assign(load_config(p), None, "E0040350130F8C3D", "spotify:user:x")


def test_url_player_is_not_discoverable_and_logs_in_by_code():
    import yaml

    from teddy_audio_bridge.sources import spotify

    inst = spotify.Instance(spotify_url.URL_PLAYER_ID, "TeddyCloud", 5499, 3899, discoverable=False)
    conf = yaml.safe_load(spotify.librespot_config(inst, __import__("pathlib").Path("/p"), 320, interfaces=["docker0"]))
    assert conf["zeroconf_enabled"] is False
    assert conf["credentials"] == {"type": "device_auth"}
    assert "zeroconf_port" not in conf and "zeroconf_interfaces_to_advertise" not in conf
    assert conf["server"]["port"] == 3899


async def test_announce_skips_undiscoverable_instances():
    from teddy_audio_bridge.sources import spotify

    class FakeZc:
        def __init__(self):
            self.registered = []

        async def async_register_service(self, info, allow_name_change=False, cooperating_responders=False):
            self.registered.append(info.name)

    async def resolves(zc, name, address):
        return False

    zc = FakeZc()
    insts = [spotify.Instance("a", "A", 5300, 3700), spotify.Instance(spotify_url.URL_PLAYER_ID, "TeddyCloud", 5499, 3899, discoverable=False)]
    await spotify.announce(zc, insts, "192.0.2.10", resolves=resolves)
    assert zc.registered == ["A._spotify-connect._tcp.local."]


def test_pairing_code_lines_are_warnings():
    from teddy_audio_bridge.sources import spotify

    assert spotify.librespot_log_level('time="x" level=info msg="to authenticate go to https://www.spotify.com/pair and enter code ABCD-1234"') == 30
    assert spotify.librespot_log_level('time="x" level=info msg="playing track"') == 10
    assert spotify.librespot_log_level('time="x" level=fatal msg="boom"') == 30
