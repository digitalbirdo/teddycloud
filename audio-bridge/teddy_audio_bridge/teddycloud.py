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
    return [f"{prefix}/box/+/State", f"{prefix}/box/+/TagValid", f"{prefix}/status"]


def topic_box_item(prefix: str, topic: str) -> tuple[str, str] | None:
    head = f"{prefix}/box/"
    if not topic.startswith(head):
        return None
    parts = topic[len(head) :].split("/")
    if len(parts) != 2:
        return None
    return parts[0], parts[1]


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
    _state_boxes: set[str] = field(default_factory=set)

    def __post_init__(self):
        if self.on_change is not None:
            self._listeners.append(self.on_change)

    def add_listener(self, listener: ChangeListener) -> None:
        self._listeners.append(listener)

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
        # the snapshot is authoritative, also when its seq is lower: TeddyCloud restarted and counts from 0
        self.last_seq = snap.seq
        for entry in snap.boxes:
            box = entry["box"]
            self._state_boxes.add(box)
            self._set(box, self._uid_of(entry), bool(entry.get("playback")), snap.seq)

    def apply_state_event(self, box: str, data: dict) -> bool:
        seq = int(data.get("seq", 0))
        if seq <= self.last_seq:
            return False
        self.last_seq = seq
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
        data = json.loads(await self._request("GET", "/api/boxState"))
        return Snapshot(seq=int(data.get("seq", 0)), boxes=list(data.get("boxes", [])))

    async def set_content_json(self, uid: str, **fields: str) -> None:
        await self._request("POST", f"/content/json/set/{ruid(uid)}", data=fields)


async def run_state_client(cfg: Config, tracker: BoxStateTracker, api: TeddyCloudApi) -> None:
    import aiomqtt

    m = cfg.mqtt
    while True:
        try:
            async with aiomqtt.Client(m.host, m.port, username=m.username, password=m.password) as client:
                for f in topic_filters(m.prefix):
                    await client.subscribe(f)
                # subscribe first, then snapshot: events older than the snapshot are dropped by seq
                await resync(tracker, api)
                async for msg in client.messages:
                    if handle_message(cfg.mqtt.prefix, tracker, str(msg.topic), msg.payload) == "resync":
                        log.info("TeddyCloud came online, resyncing box state")
                        await resync(tracker, api)
        except aiomqtt.MqttError as e:
            log.warning("MQTT connection lost (%s), reconnecting in 5 s", e)
            await asyncio.sleep(5)


async def resync(tracker: BoxStateTracker, api: TeddyCloudApi) -> None:
    try:
        tracker.apply_snapshot(await api.get_box_state())
    except Exception as e:  # upstream TeddyCloud has no /api/boxState
        log.warning("box state snapshot unavailable (%s); following tag events only", e)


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
            tracker.apply_state_event(box, json.loads(text))
        except (ValueError, TypeError):
            log.warning("box %s: bad State payload %r", box, text)
    elif item == "TagValid":
        tracker.apply_tag_event(box, text)
    return None
