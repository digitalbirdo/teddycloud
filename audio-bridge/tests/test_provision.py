from aiohttp import web

from teddy_audio_bridge.config import load_config
from teddy_audio_bridge.provision import provision
from teddy_audio_bridge.teddycloud import TeddyCloudApi

CONFIG = """
public_url: http://audio-bridge:8800
players:
  - {id: kitchen, name: Kitchen, figures: [E0040350130F8C3D, E0040350130F0001]}
  - {id: kids, name: Kids, figures: [E0040350130F0002]}
"""


def cfg(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(CONFIG)
    return load_config(p)


def fake_teddycloud(require_login=False):
    calls, state = [], {"logged_in": not require_login}

    async def login(request):
        body = await request.json()
        if body == {"username": "admin", "password": "pw"}:
            state["logged_in"] = True
            resp = web.json_response({"ok": True})
            resp.set_cookie("tc_web_session", "tok")
            return resp
        return web.Response(status=401)

    async def set_json(request):
        if not state["logged_in"] or (require_login and request.cookies.get("tc_web_session") != "tok"):
            return web.Response(status=401)
        calls.append((request.match_info["ruid"], dict(await request.post())))
        return web.Response(text="OK")

    app = web.Application()
    app.router.add_post("/api/auth/login", login)
    app.router.add_post("/content/json/set/{ruid}", set_json)
    return app, calls


async def test_provision_sets_source_per_figure(tmp_path, aiohttp_server):
    app, calls = fake_teddycloud()
    server = await aiohttp_server(app)
    api = TeddyCloudApi(str(server.make_url("")))
    lines = await provision(cfg(tmp_path), api)
    await api.close()
    assert calls[0] == (
        "3d8c0f13500304e0",
        {
            "source": "http://audio-bridge:8800/stream/kitchen.wav",
            "live": "true",
            "nocloud": "true",
            "stream_low_latency": "true",
        },
    )
    assert [c[1]["source"].rsplit("/", 1)[1] for c in calls] == ["kitchen.wav", "kitchen.wav", "kids.wav"]
    assert lines[0] == "E0040350130F8C3D -> kitchen"


async def test_provision_with_auth(tmp_path, aiohttp_server):
    app, calls = fake_teddycloud(require_login=True)
    server = await aiohttp_server(app)
    api = TeddyCloudApi(str(server.make_url("")), "admin", "pw")
    await provision(cfg(tmp_path), api)
    await api.close()
    assert len(calls) == 3


async def test_dry_run_makes_no_calls(tmp_path, aiohttp_server):
    app, calls = fake_teddycloud()
    server = await aiohttp_server(app)
    api = TeddyCloudApi(str(server.make_url("")))
    lines = await provision(cfg(tmp_path), api, dry_run=True)
    await api.close()
    assert calls == [] and len(lines) == 3
