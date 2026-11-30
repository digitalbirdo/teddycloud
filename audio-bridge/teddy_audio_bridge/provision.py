"""Points every configured figure's content.json at its player's stream."""

from __future__ import annotations

from .config import Config
from .teddycloud import TeddyCloudApi


def stream_url(cfg: Config, player_id: str) -> str:
    return f"{cfg.public_url}/stream/{player_id}.wav"


async def provision(cfg: Config, api: TeddyCloudApi, dry_run: bool = False) -> list[str]:
    lines = []
    for player in cfg.players:
        for uid in player.figures:
            if not dry_run:
                await api.set_content_json(
                    uid,
                    source=stream_url(cfg, player.id),
                    live="true",
                    nocloud="true",
                    stream_low_latency="true",
                )
            lines.append(f"{uid} -> {player.id}")
    return lines


async def assign(cfg: Config, api: TeddyCloudApi, uid: str, ref: str, dry_run: bool = False) -> str:
    """Points one figure at Spotify content: a playlist, album, track, ... URI or share link."""
    from .config import UID
    from .sources.spotify_url import parse_ref, stream_path

    uid = uid.upper()
    if not UID.match(uid):
        raise ValueError(f"not a 16 digit hex figure UID: {uid!r}")
    kind, spotify_id = parse_ref(ref)
    if not cfg.spotify.url_streams:
        raise ValueError("spotify.url_streams is off in the config")
    if not dry_run:
        await api.set_content_json(
            uid,
            source=cfg.public_url + stream_path(kind, spotify_id),
            live="true",
            nocloud="true",
            stream_low_latency="true",
        )
    return f"{uid} -> spotify:{kind}:{spotify_id}"
