"""HTTP output: one endless WAV stream per player, read by TeddyCloud's ffmpeg."""

from __future__ import annotations

import logging
from typing import Callable

from aiohttp import web

from . import pcm
from .player import Player

log = logging.getLogger(__name__)


def make_app(players: dict[str, Player], status: Callable[[], dict]) -> web.Application:
    async def stream(request: web.Request) -> web.StreamResponse:
        player = players.get(request.match_info["player_id"])
        if player is None:
            raise web.HTTPNotFound()
        resp = web.StreamResponse(headers={"Content-Type": "audio/wav", "Cache-Control": "no-store"})
        resp.enable_chunked_encoding()
        await resp.prepare(request)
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
    app.router.add_get("/status", status_handler)
    return app
