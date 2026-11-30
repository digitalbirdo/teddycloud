import asyncio
import socket

import pytest

pytest.importorskip("aiosendspin")

from teddy_audio_bridge.config import load_config  # noqa: E402
from teddy_audio_bridge.player import Player  # noqa: E402
from teddy_audio_bridge.sources import sendspin  # noqa: E402


def test_config_assigns_unique_ports(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(
        """
sendspin: {port_base: 9000}
players:
  - {id: a, name: A, source: {type: sendspin}}
  - {id: b, name: B, source: {type: tone}}
  - {id: c, name: C, source: {type: sendspin, name: Custom C}}
"""
    )
    assert [(i.player_id, i.name, i.port) for i in sendspin.instances(load_config(p))] == [("a", "A", 9000), ("c", "Custom C", 9001)]


def test_scheduler_releases_chunks_at_play_time():
    s = sendspin.ChunkScheduler()
    s.submit(1_000_000, b"b")
    s.submit(500_000, b"a")
    s.submit(2_000_000, b"c")
    assert s.due(400_000) == []
    assert s.due(600_000) == [b"a"]
    assert s.due(1_000_000) == [b"b"]
    assert s.next_time() == 2_000_000


def test_scheduler_drops_late_chunks():
    s = sendspin.ChunkScheduler(late_tolerance_us=200_000)
    s.submit(1_000_000, b"late")
    s.submit(1_900_000, b"ok")
    assert s.due(2_000_000) == [b"ok"]
    assert s.dropped_late == 1


def test_scheduler_clear():
    s = sendspin.ChunkScheduler()
    s.submit(1, b"x")
    s.clear()
    assert s.due(10) == [] and s.next_time() is None


def test_volume_gain():
    assert sendspin.volume_gain(100, False) == 1.0
    assert sendspin.volume_gain(50, False) == pytest.approx(0.5**1.5)
    assert sendspin.volume_gain(80, True) == 0.0


def test_identity_persists(tmp_path):
    a = sendspin.load_identity(tmp_path / "identity.json")
    b = sendspin.load_identity(tmp_path / "identity.json")
    assert a.peer_id == b.peer_id
    assert oct((tmp_path / "identity.json").stat().st_mode & 0o777) == "0o600"


async def test_client_advertises_48k_pcm(tmp_path):
    inst = sendspin.Instance("a", "Kids Tonie", 0)
    client = await sendspin.build_client(inst, tmp_path / "a", Player("a", "A"))
    support = client.player_support
    assert client.client_name == "Kids Tonie"
    assert [(f.codec.value, f.sample_rate, f.channels, f.bit_depth) for f in support.supported_formats] == [("pcm", 48000, 2, 16)]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


async def test_run_instance_listens(tmp_path, monkeypatch):
    monkeypatch.setattr(sendspin, "ADVERTISE_MDNS", False)
    port = free_port()
    task = asyncio.create_task(sendspin.run_instance(Player("a", "A"), sendspin.Instance("a", "A", port), tmp_path))
    for _ in range(50):
        try:
            _, w = await asyncio.open_connection("127.0.0.1", port)
            w.close()
            break
        except OSError:
            await asyncio.sleep(0.05)
    else:
        pytest.fail("listener did not open its port")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_cancel_finishes_while_a_server_is_connected(tmp_path, monkeypatch):
    import aiohttp

    monkeypatch.setattr(sendspin, "ADVERTISE_MDNS", False)
    port = free_port()
    task = asyncio.create_task(sendspin.run_instance(Player("a", "A"), sendspin.Instance("a", "A", port), tmp_path))
    async with aiohttp.ClientSession() as session:
        for _ in range(50):
            try:
                ws = await session.ws_connect(f"http://127.0.0.1:{port}/sendspin")
                break
            except aiohttp.ClientError:
                await asyncio.sleep(0.05)
        else:
            pytest.fail("could not connect")
        await asyncio.sleep(0.2)  # the bridge is now handling an open server connection
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=8)
        await ws.close()
    assert done, "run_instance did not finish after cancel while a server was connected"
