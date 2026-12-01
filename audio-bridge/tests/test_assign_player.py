import pytest
from aiohttp import web

from teddy_audio_bridge.config import load_config
from teddy_audio_bridge.provision import assign
from teddy_audio_bridge.teddycloud import TeddyCloudApi

UID = "E0040350130F8C3D"


async def run_assign(tmp_path, aiohttp_server, env, target):
    calls = []

    async def set_json(request):
        calls.append(dict(await request.post()))
        return web.Response(text="OK")

    app = web.Application()
    app.router.add_post("/content/json/set/{ruid}", set_json)
    server = await aiohttp_server(app)
    cfg = load_config(None, env={"TAB_PUBLIC_URL": "http://bridge:8800", **env})
    api = TeddyCloudApi(str(server.make_url("")))
    try:
        line = await assign(cfg, api, UID, target)
    finally:
        await api.close()
    return line, calls


async def test_assign_default_player(tmp_path, aiohttp_server):
    line, calls = await run_assign(tmp_path, aiohttp_server, {}, "player")
    assert calls[0]["source"] == "http://bridge:8800/stream/toniebox.wav"
    assert calls[0]["stream_low_latency"] == "true"
    assert line == f"{UID} -> player toniebox"


async def test_assign_named_player(tmp_path, aiohttp_server):
    env = {"TAB_PLAYERS": "- {id: kids, name: Kids, sources: [{type: airplay}]}\n- {id: car, name: Car}\n"}
    line, calls = await run_assign(tmp_path, aiohttp_server, env, "player:car")
    assert calls[0]["source"] == "http://bridge:8800/stream/car.wav"


async def test_assign_player_needs_a_name_when_several(tmp_path, aiohttp_server):
    env = {"TAB_PLAYERS": "- {id: kids, name: Kids}\n- {id: car, name: Car}\n"}
    with pytest.raises(ValueError, match="kids, car"):
        await run_assign(tmp_path, aiohttp_server, env, "player")


async def test_assign_unknown_player(tmp_path, aiohttp_server):
    with pytest.raises(ValueError, match="nope"):
        await run_assign(tmp_path, aiohttp_server, {}, "player:nope")
