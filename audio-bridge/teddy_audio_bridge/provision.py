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


def _assign_target(cfg: Config, ref: str) -> tuple[str, str]:
    """(source URL path, description) for `player`, `player:<id>` or Spotify content."""
    if ref == "player" or ref.startswith("player:"):
        ids = [p.id for p in cfg.players]
        player_id = ref.partition(":")[2]
        if not player_id:
            if len(ids) != 1:
                raise ValueError(f"several players, name one: player:<id> ({', '.join(ids)})")
            player_id = ids[0]
        if player_id not in ids:
            raise ValueError(f"no player {player_id!r} (players: {', '.join(ids) or 'none'})")
        return f"/stream/{player_id}.wav", f"player {player_id}"
    from .sources.spotify_url import parse_ref, stream_path

    kind, spotify_id = parse_ref(ref)
    if not cfg.spotify.url_streams:
        raise ValueError("spotify.url_streams is off in the config")
    return stream_path(kind, spotify_id), f"spotify:{kind}:{spotify_id}"


async def assign(cfg: Config, api: TeddyCloudApi, uid: str, ref: str, dry_run: bool = False) -> str:
    """Points one figure at a player (`player`, `player:<id>`) or at Spotify content (URI or share link)."""
    from .config import UID

    uid = uid.upper()
    if not UID.match(uid):
        raise ValueError(f"not a 16 digit hex figure UID: {uid!r}")
    path, what = _assign_target(cfg, ref.strip())
    if not dry_run:
        await api.set_content_json(
            uid,
            source=cfg.public_url + path,
            live="true",
            nocloud="true",
            stream_low_latency="true",
        )
    return f"{uid} -> {what}"
