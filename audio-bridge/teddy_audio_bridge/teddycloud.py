"""TeddyCloud side: box state from MQTT plus the /api/boxState snapshot, and the content API."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Callable, Literal

import aiohttp

from .config import Config

log = logging.getLogger(__name__)

_UID = re.compile(r"^[0-9A-F]{16}$")

ChangeListener = Callable[[str, "str | None", "str | None"], None]


def ruid(uid: str) -> str:
    """Byte-reversed lowercase UID, as used in TeddyCloud content paths."""
    b = bytes.fromhex(uid)
    return b[::-1].hex()


def parse_tag_payload(payload: str) -> tuple[Literal["placed", "removed", "cleared"], str | None]:
    payload = payload.strip().upper()
    if payload == "":
        return "cleared", None
    kind: Literal["placed", "removed"] = "removed" if payload.startswith("-") else "placed"
    uid = payload.lstrip("-")
    if not _UID.match(uid):
        raise ValueError(f"not a tag payload: {payload!r}")
    return kind, uid


def topic_filters(prefix: str) -> list[str]:
    # <prefix>/status is TeddyCloud's online/offline (last will) topic: "online" after a (re)start
    return [
        f"{prefix}/box/+/State",
        f"{prefix}/box/+/TagValid",
        f"{prefix}/box/+/KnockForward",
        f"{prefix}/box/+/KnockBackward",
        f"{prefix}/status",
    ]


GESTURES = {"KnockForward": "next", "KnockBackward": "previous"}


def topic_box_item(prefix: str, topic: str) -> tuple[str, str] | None:
    head = f"{prefix}/box/"
    if not topic.startswith(head):
        return None
    parts = topic[len(head) :].split("/")
    if len(parts) != 2:
        return None
    return parts[0], parts[1]


class SnapshotUnsupported(RuntimeError):
    """TeddyCloud without /api/boxState (upstream builds): retrying won't help."""


@dataclass
class Snapshot:
    seq: int
    boxes: list[dict]


@dataclass
class BoxState:
    box: str
    tag_uid: str | None = None
    playback: bool = False
    seq: int = 0


@dataclass
class BoxStateTracker:
    on_change: ChangeListener | None = None
    boxes: dict[str, BoxState] = field(default_factory=dict)
    last_seq: int = 0
    _listeners: list[ChangeListener] = field(default_factory=list)
    _gesture_listeners: list = field(default_factory=list)
    _state_boxes: set[str] = field(default_factory=set)

    def __post_init__(self):
        if self.on_change is not None:
            self._listeners.append(self.on_change)

    def add_listener(self, listener: ChangeListener) -> None:
        self._listeners.append(listener)

    def add_gesture_listener(self, listener) -> None:
        """listener(box, action) with action "next" or "previous"."""
        self._gesture_listeners.append(listener)

    def gesture(self, box: str, action: str) -> None:
        log.info("box %s: knock -> %s", box, action)
        for listener in self._gesture_listeners:
            listener(box, action)

    def _set(self, box: str, uid: str | None, playback: bool | None = None, seq: int | None = None) -> None:
        state = self.boxes.setdefault(box, BoxState(box))
        old = state.tag_uid
        state.tag_uid = uid
        if playback is not None:
            state.playback = playback
        if seq is not None:
            state.seq = seq
        if old != uid:
            log.info("box %s: tag %s -> %s", box, old, uid)
            for listener in self._listeners:
                listener(box, old, uid)

    @staticmethod
    def _uid_of(entry: dict) -> str | None:
        uid = str(entry.get("tag_uid") or "").upper()
        return uid if entry.get("tag_valid") and _UID.match(uid) else None

    def apply_snapshot(self, snap: Snapshot) -> None:
        # the snapshot is authoritative, also when its seq is lower: TeddyCloud restarted and counts from 0.
        # Every known box gets the snapshot's seq: older events of any box are part of the snapshot.
        self.last_seq = snap.seq
        for state in self.boxes.values():
            state.seq = snap.seq
        for entry in snap.boxes:
            box = entry["box"]
            self._state_boxes.add(box)
            self._set(box, self._uid_of(entry), bool(entry.get("playback")), snap.seq)

    def reset_seq(self) -> None:
        """TeddyCloud (re)started: its sequence numbers start over."""
        self.last_seq = 0
        for state in self.boxes.values():
            state.seq = 0

    def apply_state_event(self, box: str, data: dict) -> bool:
        # compared per box: MQTT does not order messages of different topics
        seq = int(data.get("seq", 0))
        state = self.boxes.get(box)
        if state is not None and seq <= state.seq:
            return False
        self.last_seq = max(self.last_seq, seq)
        self._state_boxes.add(box)
        self._set(box, self._uid_of(data), bool(data.get("playback")), seq)
        return True

    def apply_tag_event(self, box: str, payload: str) -> None:
        """Fallback for TeddyCloud builds without the State event."""
        if box in self._state_boxes:
            return
        try:
            kind, uid = parse_tag_payload(payload)
        except ValueError:
            log.warning("box %s: ignoring TagValid payload %r", box, payload)
            return
        current = self.boxes.get(box, BoxState(box)).tag_uid
        if kind == "placed":
            self._set(box, uid)
        elif kind == "cleared" or uid == current:
            self._set(box, None)


class TeddyCloudApi:
    def __init__(self, url: str, username: str | None = None, password: str | None = None, session: aiohttp.ClientSession | None = None):
        self.url = url.rstrip("/")
        self.username = username
        self.password = password
        self._session = session

    async def _sess(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        return self._session

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def login(self) -> None:
        sess = await self._sess()
        async with sess.post(f"{self.url}/api/auth/login", json={"username": self.username, "password": self.password}) as r:
            if r.status != 200:
                raise PermissionError(f"TeddyCloud login failed: HTTP {r.status}")

    async def _request(self, method: str, path: str, **kw) -> str:
        sess = await self._sess()
        for attempt in (0, 1):
            async with sess.request(method, f"{self.url}{path}", **kw) as r:
                if r.status == 401 and attempt == 0 and self.username:
                    await self.login()
                    continue
                if r.status >= 400:
                    raise RuntimeError(f"{method} {path}: HTTP {r.status}")
                return await r.text()
        raise PermissionError(f"{method} {path}: unauthorized")

    async def get_box_state(self) -> Snapshot:
        try:
            text = await self._request("GET", "/api/boxState")
        except RuntimeError as e:
            if "HTTP 404" in str(e):
                raise SnapshotUnsupported(str(e)) from None
            raise
        data = json.loads(text)
        return Snapshot(seq=int(data.get("seq", 0)), boxes=list(data.get("boxes", [])))

    async def set_content_json(self, uid: str, **fields: str) -> None:
        await self._request("POST", f"/content/json/set/{ruid(uid)}", data=fields)


RESYNC_DELAYS = (1, 2, 5, 10, 30)
RESYNC_INTERVAL = 300


async def run_state_client(cfg: Config, tracker: BoxStateTracker, api: TeddyCloudApi) -> None:
    import aiomqtt

    m = cfg.mqtt
    while True:
        try:
            async with aiomqtt.Client(m.host, m.port, username=m.username, password=m.password) as client:
                for f in topic_filters(m.prefix):
                    await client.subscribe(f)
                # subscribe first, then snapshot: events older than the snapshot are dropped by seq
                need_resync = asyncio.Event()
                need_resync.set()
                worker = asyncio.create_task(resync_worker(tracker, api, need_resync))
                try:
                    async for msg in client.messages:
                        try:
                            action = handle_message(m.prefix, tracker, str(msg.topic), msg.payload)
                        except Exception:
                            log.exception("failed to handle MQTT message on %s", msg.topic)
                            continue
                        if action == "resync":
                            log.info("TeddyCloud came online, resyncing box state")
                            tracker.reset_seq()
                            need_resync.set()
                finally:
                    worker.cancel()
        except aiomqtt.MqttError as e:
            log.warning("MQTT connection lost (%s), reconnecting in 5 s", e)
            await asyncio.sleep(5)


async def resync_worker(tracker: BoxStateTracker, api: TeddyCloudApi, need_resync: asyncio.Event) -> None:
    """Fetches a snapshot when asked and every RESYNC_INTERVAL s: TeddyCloud drops MQTT events when its
    send buffer is full, and nothing else would repair such a loss."""
    while True:
        try:
            await asyncio.wait_for(need_resync.wait(), RESYNC_INTERVAL)
        except asyncio.TimeoutError:
            pass
        need_resync.clear()
        await resync_with_retry(tracker, api)


async def resync_with_retry(tracker: BoxStateTracker, api: TeddyCloudApi, delays=RESYNC_DELAYS) -> bool:
    for delay in (*delays, None):
        try:
            tracker.apply_snapshot(await api.get_box_state())
            return True
        except SnapshotUnsupported:
            log.info("TeddyCloud has no /api/boxState (upstream build): following tag events only")
            return False
        except Exception as e:  # TeddyCloud still starting, auth failing, or upstream without /api/boxState
            if delay is None:
                log.warning("box state snapshot unavailable (%s); following events only until the next resync", e)
                return False
            log.info("box state snapshot failed (%s), retrying in %s s", e, delay)
            await asyncio.sleep(delay)
    return False


def handle_message(prefix: str, tracker: BoxStateTracker, topic: str, payload: bytes | str) -> str | None:
    """Applies one MQTT message. Returns "resync" when a fresh snapshot is needed."""
    text = payload.decode(errors="replace") if isinstance(payload, (bytes, bytearray)) else str(payload)
    if topic == f"{prefix}/status":
        return "resync" if text.strip() == "online" else None
    parsed = topic_box_item(prefix, topic)
    if parsed is None:
        return None
    box, item = parsed
    if item == "State":
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("not an object")
            tracker.apply_state_event(box, data)
        except (ValueError, TypeError) as e:
            log.warning("box %s: bad State payload %r (%s)", box, text, e)
    elif item == "TagValid":
        tracker.apply_tag_event(box, text)
    elif item in GESTURES and "triggered" in text:
        tracker.gesture(box, GESTURES[item])
    return None
