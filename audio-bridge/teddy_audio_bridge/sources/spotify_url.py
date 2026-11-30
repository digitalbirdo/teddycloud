"""Spotify content named by the stream URL: /spotify/<kind>/<id>.wav.

A figure whose content.json source is such a URL plays that playlist, album, track, ... on placing:
the bridge tells a dedicated go-librespot (logged in once) to play it and streams its audio. Nothing
per figure is configured in the bridge.
"""

from __future__ import annotations

import asyncio
import logging
import re

import aiohttp

from ..player import Player

log = logging.getLogger(__name__)

URL_PLAYER_ID = "spotify-url"
URL_PORT_OFFSET = 99
KINDS = ("playlist", "album", "track", "artist", "show", "episode")
_ID = r"[A-Za-z0-9]{22}"
_PATTERNS = [
    re.compile(rf"^spotify:(?P<kind>{'|'.join(KINDS)}):(?P<id>{_ID})$"),
    re.compile(rf"^https://open\.spotify\.com/(?:intl-[a-z]{{2}}(?:-[a-z]{{2}})?/)?(?P<kind>{'|'.join(KINDS)})/(?P<id>{_ID})(?:\?.*)?$"),
    re.compile(rf"^(?P<kind>{'|'.join(KINDS)})/(?P<id>{_ID})$"),
]


def parse_ref(text: str) -> tuple[str, str]:
    """(kind, id) from a Spotify URI, an open.spotify.com share link or 'kind/id'."""
    text = text.strip()
    for pattern in _PATTERNS:
        m = pattern.match(text)
        if m:
            return m["kind"], m["id"]
    raise ValueError(f"not a Spotify playlist/album/track/artist/show/episode reference: {text!r}")


def stream_path(kind: str, spotify_id: str) -> str:
    return f"/spotify/{kind}/{spotify_id}.wav"


class LibrespotApi:
    """go-librespot's local REST API."""

    def __init__(self, port: int, host: str = "127.0.0.1"):
        self.base = f"http://{host}:{port}"

    async def _post(self, path: str, body: dict | None = None) -> None:
        async with aiohttp.ClientSession() as session:
            async with session.post(self.base + path, json=body, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status >= 400:
                    raise RuntimeError(f"go-librespot {path}: HTTP {r.status} {await r.text()}")

    async def play(self, uri: str) -> None:
        await self._post("/player/play", {"uri": uri})

    async def pause(self) -> None:
        await self._post("/player/pause")

    async def resume(self) -> None:
        await self._post("/player/resume")

    async def skip(self, action: str) -> None:
        """action "next" or "previous"."""
        if action == "next":
            await self._post("/player/next")
        else:
            # always the previous song, not a restart of the current one after 3 s: with the box's
            # delay nobody can knock twice quickly enough
            await self._post("/player/prev", {"allow_seeking": False})


class UrlStreams:
    """Starts, pauses and resumes the URL player as TeddyCloud opens and closes its streams."""

    def __init__(self, api, player: Player, pause_grace_s: float = 3.0):
        self.api = api
        self.player = player
        self.pause_grace_s = pause_grace_s
        self.current_uri: str | None = None
        self.paused = False
        self.readers = 0
        self._pause_task: asyncio.Task | None = None

    async def opened(self, kind: str, spotify_id: str) -> None:
        uri = f"spotify:{kind}:{spotify_id}"
        self.readers += 1
        if self._pause_task is not None:
            self._pause_task.cancel()
            self._pause_task = None
        try:
            if uri != self.current_uri:
                log.info("spotify url: playing %s", uri)
                self.player.reset()
                self.current_uri, self.paused = uri, False
                await self.api.play(uri)
            elif self.paused:
                log.info("spotify url: resuming %s", uri)
                self.paused = False
                await self.api.resume()
        except Exception as e:  # the box then gets silence; the next placement tries again
            log.warning("spotify url: could not start %s: %s", uri, e)
            self.current_uri = None

    def closed(self) -> None:
        self.readers = max(0, self.readers - 1)
        if self.readers == 0 and self._pause_task is None:
            # TeddyCloud re-requests right away after a reconnect: don't pause for that
            self._pause_task = asyncio.get_running_loop().create_task(self._pause_later())

    async def _pause_later(self) -> None:
        await asyncio.sleep(self.pause_grace_s)
        self._pause_task = None
        if self.readers == 0 and self.current_uri and not self.paused:
            log.info("spotify url: pausing %s", self.current_uri)
            self.paused = True
            try:
                await self.api.pause()
            except Exception as e:
                log.warning("spotify url: could not pause: %s", e)
