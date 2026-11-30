import asyncio
import hashlib
import struct
import sys
from pathlib import Path

import pytest

from teddy_audio_bridge import pcm
from teddy_audio_bridge.config import load_config
from teddy_audio_bridge.player import Player
from teddy_audio_bridge.resample import Resampler
from teddy_audio_bridge.sources import airplay

FAKE = str(Path(__file__).with_name("fake_shairport.py"))


def test_device_id_matches_shairport():
    # shairport-sync 3.3.8 uses the first 6 bytes of MD5(name) as its hardware address
    assert airplay.device_id("Kitchen Tonie") == hashlib.md5(b"Kitchen Tonie").digest()[:6].hex().upper()


def test_txt_record_matches_shairport_338():
    txt = airplay.txt_record()
    assert txt["am"] == "ShairportSync" and txt["sr"] == "44100" and txt["ch"] == "2"
    assert txt["md"] == "0,2" and txt["pw"] == "false" and txt["tp"] == "TCP,UDP"


def test_shairport_config_per_instance():
    conf = airplay.shairport_config("Kitchen Tonie", port=5100, udp_port_base=6101)
    assert 'name = "Kitchen Tonie";' in conf
    assert "port = 5100;" in conf and "udp_port_base = 6101;" in conf
    assert 'enabled = "no";' in conf  # metadata pipe off: instances would share /tmp/shairport-sync-metadata


def test_shairport_config_escapes_quotes():
    assert 'name = "Ann\\"s Tonie";' in airplay.shairport_config('Ann"s Tonie', 5100, 6101)


def test_config_assigns_unique_ports(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        """
airplay: {address: 192.0.2.10, port_base: 5200, udp_port_base: 6200}
players:
  - {id: a, name: A, source: {type: airplay}}
  - {id: b, name: B, source: {type: tone}}
  - {id: c, name: C, source: {type: airplay, name: Custom C}}
"""
    )
    cfg = load_config(p)
    instances = airplay.instances(cfg)
    assert [(i.player_id, i.name, i.port, i.udp_port_base) for i in instances] == [
        ("a", "A", 5200, 6200),
        ("c", "Custom C", 5201, 6210),
    ]
    assert cfg.airplay.address == "192.0.2.10"


def test_service_info():
    inst = airplay.Instance("a", "Kitchen Tonie", 5100, 6101)
    info = airplay.service_info(inst, "192.0.2.10")
    assert info.type == "_raop._tcp.local."
    assert info.name == airplay.device_id("Kitchen Tonie") + "@Kitchen Tonie._raop._tcp.local."
    assert info.port == 5100
    assert info.parsed_addresses() == ["192.0.2.10"]
    assert info.properties[b"am"] == b"ShairportSync"


def test_resampler_44100_to_48000():
    r = Resampler()
    out = b"".join(r.feed(struct.pack("<hh", 1000, -1000) * 441) for _ in range(100))  # 1 s
    frames = len(out) // pcm.FRAME_BYTES
    assert len(out) % pcm.FRAME_BYTES == 0
    assert abs(frames - 48000) < 1000  # resampler delay, about 15 ms
    left, right = struct.unpack("<hh", out[-4:])
    assert abs(left - 1000) < 20 and abs(right + 1000) < 20


def test_resampler_handles_odd_chunks():
    r = Resampler()
    data = struct.pack("<hh", 5, 5) * 4410
    out = b"".join(r.feed(data[i : i + 7]) for i in range(0, len(data), 7))
    assert len(out) % pcm.FRAME_BYTES == 0 and len(out) > 0


async def test_source_feeds_player(tmp_path, monkeypatch):
    log = tmp_path / "log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    player = Player("a", "A", max_buffer_ms=1000)
    inst = airplay.Instance("a", "Kitchen Tonie", 5100, 6101)
    task = asyncio.create_task(airplay.run_instance(player, inst, [sys.executable, FAKE], {}, tmp_path))
    await asyncio.sleep(0.6)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert player.stats.buffer_ms > 200  # ~0.5 s of audio arrived, resampled
    text = log.read_text()
    assert 'name = "Kitchen Tonie";' in text and "-o stdout" in text


async def test_source_restarts_shairport(tmp_path, monkeypatch):
    log = tmp_path / "log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_EXIT", "1")
    monkeypatch.setattr(airplay, "RESTART_DELAYS", (0.05, 0.05, 0.05))
    player = Player("a", "A")
    task = asyncio.create_task(airplay.run_instance(player, airplay.Instance("a", "A", 5100, 6101), [sys.executable, FAKE], {}, tmp_path))
    starts = 0
    for _ in range(200):  # wait for the third start, each fake start takes a while on a busy machine
        starts = log.read_text().count("===") if log.exists() else 0
        if starts >= 3:
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert starts >= 3


async def test_cancel_kills_shairport(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    player = Player("a", "A")
    started = []
    real = asyncio.create_subprocess_exec

    async def spy(*a, **kw):
        proc = await real(*a, **kw)
        started.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    task = asyncio.create_task(airplay.run_instance(player, airplay.Instance("a", "A", 5100, 6101), [sys.executable, FAKE], {}, tmp_path))
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert started and started[0].returncode is not None
