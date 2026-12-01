"""HTTP output: one endless WAV stream per player, read by TeddyCloud's ffmpeg."""

from __future__ import annotations

import logging
from typing import Callable

from aiohttp import web

from . import pcm
from .player import Player

log = logging.getLogger(__name__)


def make_app(players: dict[str, Player], status: Callable[[], dict], url_streams=None) -> web.Application:
    async def stream(request: web.Request) -> web.StreamResponse:
        player = players.get(request.match_info["player_id"])
        if player is None:
            raise web.HTTPNotFound()
        return await _serve(request, player)

    async def spotify_stream(request: web.Request) -> web.StreamResponse:
        from .sources.spotify_url import parse_ref

        try:
            kind, spotify_id = parse_ref(f"{request.match_info['kind']}/{request.match_info['id']}")
        except ValueError:
            raise web.HTTPNotFound() from None
        await url_streams.opened(kind, spotify_id)
        try:
            return await _serve(request, url_streams.player)
        finally:
            url_streams.closed()

    async def _serve(request: web.Request, player: Player) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "audio/wav", "Cache-Control": "no-store"})
        resp.enable_chunked_encoding()
        await resp.prepare(request)
        if player.stats.readers == 0:
            # nobody listened: what is buffered is from before, e.g. a figure placed again
            player.reset()
        reader = player.subscribe()
        log.info("stream open: peer=%s player=%s generation=%d", request.remote, player.id, player.generation)
        try:
            await resp.write(pcm.wav_header())
            async for chunk in reader:
                await resp.write(chunk)
        except (ConnectionResetError, ConnectionError):
            pass
        finally:
            reader.close()
            log.info("stream closed: peer=%s player=%s", request.remote, player.id)
        return resp

    async def status_handler(request: web.Request) -> web.Response:
        return web.json_response(status())

    app = web.Application()
    app.router.add_get("/stream/{player_id}.wav", stream)
    if url_streams is not None:
        app.router.add_get("/spotify/{kind}/{id}.wav", spotify_stream)
    app.router.add_get("/status", status_handler)
    return app
