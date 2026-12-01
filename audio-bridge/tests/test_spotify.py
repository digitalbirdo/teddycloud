import asyncio
import sys
from pathlib import Path

import pytest
import yaml

from teddy_audio_bridge.config import load_config
from teddy_audio_bridge.player import Player
from teddy_audio_bridge.sources import spotify

FAKE = str(Path(__file__).with_name("fake_librespot.py"))


def test_config_assigns_unique_ports(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        """
spotify: {port_base: 5400, api_port_base: 3800}
players:
  - {id: a, name: A, source: {type: spotify}}
  - {id: b, name: B, source: {type: airplay}}
  - {id: c, name: C, source: {type: spotify, name: Custom C}}
"""
    )
    cfg = load_config(p)
    assert [(i.player_id, i.name, i.zeroconf_port, i.api_port) for i in spotify.instances(cfg)] == [
        ("a", "A", 5400, 3800),
        ("c", "Custom C", 5401, 3801),
    ]


def test_librespot_config():
    inst = spotify.Instance("kids", "Kids Tonie", 5300, 3700)
    conf = yaml.safe_load(spotify.librespot_config(inst, Path("/x/kids/audio.pcm"), bitrate=320))
    assert conf["device_name"] == "Kids Tonie"
    assert conf["audio_backend"] == "pipe"
    assert conf["audio_output_pipe"] == "/x/kids/audio.pcm"
    assert conf["audio_output_pipe_format"] == "s16le"
    assert conf["zeroconf_enabled"] is True and conf["zeroconf_port"] == 5300
    assert conf["credentials"] == {"type": "zeroconf", "zeroconf": {"persist_credentials": True}}
    assert conf["server"] == {"enabled": True, "address": "127.0.0.1", "port": 3700}
    assert conf["bitrate"] == 320


def test_librespot_config_quotes_name():
    inst = spotify.Instance("x", "Ann's: \"Tonie\"", 5300, 3700)
    assert yaml.safe_load(spotify.librespot_config(inst, Path("/p"), 160))["device_name"] == "Ann's: \"Tonie\""


async def test_source_feeds_player_across_tracks(tmp_path, monkeypatch):
    log = tmp_path / "log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    player = Player("a", "A", max_buffer_ms=2000)
    inst = spotify.Instance("a", "Kids Tonie", 5300, 3700)
    task = asyncio.create_task(spotify.run_instance(player, inst, [sys.executable, FAKE], tmp_path, bitrate=160))
    await asyncio.sleep(1.0)  # several 200 ms "tracks", the FIFO is closed and reopened in between
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert player.stats.buffer_ms > 400
    assert '"device_name": "Kids Tonie"' in log.read_text()
    assert (tmp_path / "a" / "audio.pcm").exists()


async def test_source_restarts_librespot(tmp_path, monkeypatch):
    log = tmp_path / "log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_EXIT", "1")
    monkeypatch.setattr(spotify, "RESTART_DELAYS", (0.05,))
    task = asyncio.create_task(
        spotify.run_instance(Player("a", "A"), spotify.Instance("a", "A", 5300, 3700), [sys.executable, FAKE], tmp_path, bitrate=160)
    )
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


async def test_existing_regular_file_replaced_by_fifo(tmp_path, monkeypatch):
    import stat

    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "audio.pcm").write_text("not a fifo")
    task = asyncio.create_task(
        spotify.run_instance(Player("a", "A"), spotify.Instance("a", "A", 5300, 3700), [sys.executable, FAKE], tmp_path, bitrate=160)
    )
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stat.S_ISFIFO((tmp_path / "a" / "audio.pcm").stat().st_mode)


def test_librespot_config_limits_interfaces():
    inst = spotify.Instance("x", "X", 5300, 3700)
    assert "zeroconf_interfaces_to_advertise" not in yaml.safe_load(spotify.librespot_config(inst, Path("/p"), 160))
    conf = yaml.safe_load(spotify.librespot_config(inst, Path("/p"), 160, interfaces=["br0"]))
    assert conf["zeroconf_interfaces_to_advertise"] == ["br0"]


def test_service_info_points_at_librespot():
    inst = spotify.Instance("kids", "Kids Tonie", 5300, 3700)
    info = spotify.service_info(inst, "192.0.2.10")
    assert info.type == "_spotify-connect._tcp.local."
    assert info.name == "Kids Tonie._spotify-connect._tcp.local."
    assert info.port == 5300
    assert info.parsed_addresses() == ["192.0.2.10"]
    assert info.properties == {b"CPath": b"/", b"VERSION": b"1.0", b"Stack": b"SP"}


async def test_announce_only_speakers_that_do_not_resolve():
    class FakeZc:
        def __init__(self):
            self.registered = []

        async def async_register_service(self, info, allow_name_change=False, cooperating_responders=False):
            self.registered.append(info.name)

    async def resolves(zc, name, address):
        assert address == "192.0.2.10"
        return name.startswith("Answers")  # go-librespot answers for this one itself

    zc = FakeZc()
    insts = [spotify.Instance("a", "Answers", 5300, 3700), spotify.Instance("b", "Silent", 5301, 3701)]
    infos = await spotify.announce(zc, insts, "192.0.2.10", resolves=resolves)
    assert zc.registered == ["Silent._spotify-connect._tcp.local."]
    assert [i.name for i in infos] == ["Silent._spotify-connect._tcp.local."]


async def test_fifo_is_read_at_real_time(tmp_path):
    """go-librespot writes the pipe as fast as it is read; the reader must set the pace."""
    import struct
    import threading

    pipe = tmp_path / "audio.pcm"
    spotify._ensure_fifo(pipe)
    player = Player("a", "A", max_buffer_ms=5000)
    task = asyncio.create_task(spotify._read_fifo(player, pipe))
    await asyncio.sleep(0.1)
    one_second = struct.pack("<hh", 3000, -3000) * 44100

    def write():
        with open(pipe, "wb") as f:
            f.write(one_second)

    threading.Thread(target=write, daemon=True).start()
    await asyncio.sleep(0.3)
    buffered = player.stats.buffer_ms
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert 150 <= buffered <= 450, f"{buffered} ms read in 0.3 s"


def test_librespot_interfaces_default():
    """go-librespot announces on the LAN interface (the one holding the announced address): an announcement
    on docker0 leaked to the LAN on Unraid with an unreachable address."""
    from teddy_audio_bridge.config import SpotifyConfig

    ifaces = {"docker0": "172.17.0.1", "br0": "192.0.2.10", "shim-br0": "192.0.2.10"}
    assert spotify.librespot_interfaces(SpotifyConfig(), "192.0.2.10", ifaces) == ["br0"]
    assert spotify.librespot_interfaces(SpotifyConfig(interfaces=["eth1"]), "192.0.2.10", ifaces) == ["eth1"]
    assert spotify.librespot_interfaces(SpotifyConfig(), "198.51.100.1", ifaces) is None


async def test_announce_registers_alongside_librespot():
    """go-librespot's own announcement exists but answers no lookups: the bridge answers too, as a
    cooperating responder, instead of treating the name as taken."""

    class FakeZc:
        def __init__(self):
            self.calls = []

        async def async_register_service(self, info, allow_name_change=False, cooperating_responders=False):
            self.calls.append((info.name, cooperating_responders))

    async def resolves(zc, name, address):
        return False

    zc = FakeZc()
    await spotify.announce(zc, [spotify.Instance("a", "Toniebox", 5300, 3700)], "192.0.2.10", resolves=resolves)
    assert zc.calls == [("Toniebox._spotify-connect._tcp.local.", True)]


async def test_resolve_only_counts_the_announced_address(monkeypatch):
    """go-librespot answering on docker0 (172.17.0.1) is no answer for phones on the LAN."""

    class FakeInfo:
        def __init__(self, type_, name):
            pass

        async def async_request(self, zc, timeout):
            return True

        def parsed_addresses(self):
            return ["172.17.0.1"]

    class FakeZc:
        zeroconf = None

    import zeroconf.asyncio

    monkeypatch.setattr(zeroconf.asyncio, "AsyncServiceInfo", FakeInfo)
    assert await spotify.resolves(FakeZc(), "X._spotify-connect._tcp.local.", "192.0.2.10") is False
    assert await spotify.resolves(FakeZc(), "X._spotify-connect._tcp.local.", "172.17.0.1") is True
