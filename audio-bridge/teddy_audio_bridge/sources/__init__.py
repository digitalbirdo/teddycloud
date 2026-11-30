"""Audio sources. Each writes 48 kHz stereo s16le into its Player at 1x."""

from __future__ import annotations

from ..player import Player
from .tone import run_tone


SHARED_SOURCES = {"airplay", "spotify", "sendspin"}  # started once for all their players, see __main__.run


def start_source(player: Player, source: dict):
    kind = source.get("type", "tone")
    if kind == "tone":
        return run_tone(player, float(source.get("freq", 440)))
    raise ValueError(f"unknown source type {kind!r} for player {player.id}")
