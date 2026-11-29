"""Maps figures on boxes to players."""

from __future__ import annotations

import logging

from .player import Player
from .teddycloud import BoxStateTracker

log = logging.getLogger(__name__)


class Controller:
    def __init__(self, players: dict[str, Player], figure_to_player: dict[str, str], tracker: BoxStateTracker):
        self.players = players
        self.figure_to_player = figure_to_player
        self.tracker = tracker
        self.active_boxes: dict[str, set[str]] = {pid: set() for pid in players}
        tracker.add_listener(self.on_change)

    def on_change(self, box: str, old_uid: str | None, new_uid: str | None) -> None:
        old_pid = self.figure_to_player.get(old_uid) if old_uid else None
        new_pid = self.figure_to_player.get(new_uid) if new_uid else None
        if old_pid:
            boxes = self.active_boxes[old_pid]
            boxes.discard(box)
            if not boxes:
                # nobody listens any more: a returning figure must not hear the old buffer
                self.players[old_pid].reset()
        if new_pid:
            boxes = self.active_boxes[new_pid]
            if not boxes:
                self.players[new_pid].reset()
            boxes.add(box)
            log.info("box %s now plays player %s", box, new_pid)

    def status(self) -> dict:
        return {
            "boxes": {
                b.box: {"tag_uid": b.tag_uid, "player": self.figure_to_player.get(b.tag_uid or ""), "playback": b.playback}
                for b in self.tracker.boxes.values()
            },
            "players": {
                pid: {**p.stats.as_dict(), "name": p.name, "boxes": sorted(self.active_boxes[pid])}
                for pid, p in self.players.items()
            },
        }
