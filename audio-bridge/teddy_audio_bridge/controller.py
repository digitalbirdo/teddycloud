"""Maps figures on boxes to players."""

from __future__ import annotations

import asyncio
import logging

from .player import Player
from .teddycloud import BoxStateTracker

log = logging.getLogger(__name__)


URL_PLAYER_ID = "spotify-url"


class SkipRegistry:
    """Who skips tracks for which source of which player: async skip(action), action "next"/"previous"."""

    def __init__(self):
        self._skips: dict[tuple[str, str], object] = {}

    def register(self, player_id: str, source: str, skip) -> None:
        self._skips[(player_id, source)] = skip

    def get(self, player_id: str, source: str | None):
        return self._skips.get((player_id, source))


class Controller:
    def __init__(self, players: dict[str, Player], figure_to_player: dict[str, str], tracker: BoxStateTracker, skips: SkipRegistry | None = None):
        self.players = players
        self.figure_to_player = figure_to_player
        self.tracker = tracker
        self.skips = skips or SkipRegistry()
        self.active_boxes: dict[str, set[str]] = {pid: set() for pid in players}
        tracker.add_listener(self.on_change)
        tracker.add_gesture_listener(self.on_gesture)

    def on_gesture(self, box: str, action: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self.on_gesture_async(box, action))

    async def on_gesture_async(self, box: str, action: str) -> None:
        """Knocks skip on whatever the box plays: its figure's player (the source playing there), or
        for a figure named by a Spotify URL, the URL player."""
        state = self.tracker.boxes.get(box)
        uid = state.tag_uid if state else None
        player_id = self.figure_to_player.get(uid) if uid else None
        # what TeddyCloud actually reads counts: a configured figure may name another stream in its source,
        # and figures linked with `assign` aren't in the config at all
        if player_id is None or self.players[player_id].stats.readers == 0:
            being_read = [pid for pid, p in self.players.items() if p.stats.readers > 0]
            if not being_read:
                log.info("box %s: knock, but nothing the bridge plays there", box)
                return
            if len(being_read) > 1:
                log.info("box %s: knock, but several players are being read (%s); add the figure to its player's figures to tell", box, ", ".join(being_read))
                return
            player_id = being_read[0]
        source = "spotify" if player_id == URL_PLAYER_ID else self.players[player_id].stats.active_source
        skip = self.skips.get(player_id, source)
        if skip is None:
            log.info("box %s: %s can't skip on %s", box, source, player_id)
            return
        try:
            await skip(action)
            log.info("box %s: %s %s on %s", box, action, source, player_id)
        except Exception as e:
            log.warning("box %s: %s on %s failed: %s", box, action, player_id, e)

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
