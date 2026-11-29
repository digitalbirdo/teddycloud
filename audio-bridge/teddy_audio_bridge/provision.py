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
