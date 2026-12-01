import asyncio

from teddy_audio_bridge import pcm
from teddy_audio_bridge.http_out import make_app
from teddy_audio_bridge.player import Player


def app_with(players):
    return make_app({p.id: p for p in players}, lambda: {"players": {p.id: p.stats.as_dict() for p in players}})


async def test_stream_returns_wav_then_ticks(aiohttp_client):
    p = Player("kitchen", "Kitchen")
    client = await aiohttp_client(app_with([p]))
    resp = await client.get("/stream/kitchen.wav")
    assert resp.status == 200
    assert resp.headers["Content-Type"] == "audio/wav"
    assert "Content-Length" not in resp.headers
    data = await resp.content.readexactly(44 + 3 * pcm.TICK_BYTES)
    assert data[:44] == pcm.wav_header()
    assert data[44:] == pcm.SILENCE_TICK * 3
    resp.close()


async def test_unknown_player_404(aiohttp_client):
    client = await aiohttp_client(app_with([Player("kitchen", "K")]))
    resp = await client.get("/stream/nope.wav")
    assert resp.status == 404


async def test_disconnect_releases_reader(aiohttp_client):
    p = Player("kitchen", "Kitchen")
    client = await aiohttp_client(app_with([p]))
    resp = await client.get("/stream/kitchen.wav")
    await resp.content.readexactly(44 + pcm.TICK_BYTES)
    assert p.stats.readers == 1
    resp.close()
    for _ in range(50):
        if p.stats.readers == 0:
            break
        await asyncio.sleep(0.02)
    assert p.stats.readers == 0


async def test_status_json(aiohttp_client):
    p = Player("kitchen", "Kitchen")
    client = await aiohttp_client(app_with([p]))
    resp = await client.get("/status")
    body = await resp.json()
    assert body["players"]["kitchen"]["readers"] == 0


async def test_first_reader_clears_old_audio(aiohttp_client):
    """A figure linked with `assign` isn't known to the controller: the first stream after a pause starts
    without the audio left over from before."""
    p = Player("kitchen", "Kitchen", max_buffer_ms=1000)
    p.write(bytes(pcm.TICK_BYTES * 10))
    client = await aiohttp_client(app_with([p]))
    resp = await client.get("/stream/kitchen.wav")
    await resp.content.readexactly(44)
    assert p.generation == 1
    resp.close()
