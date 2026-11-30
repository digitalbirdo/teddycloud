import pytest

from teddy_audio_bridge.config import ConfigError, load_config

BASE = """
public_url: http://audio-bridge:8800
teddycloud: {url: http://teddycloud}
mqtt: {host: teddycloud, prefix: tc/home}
players:
"""


def write(tmp_path, players):
    p = tmp_path / "c.yaml"
    p.write_text(BASE + players)
    return p


def test_defaults_and_uid_normalized_upper(tmp_path):
    cfg = load_config(write(tmp_path, "  - {id: kitchen, name: Kitchen, figures: [e0040350130f8c3d]}\n"))
    assert cfg.players[0].figures == ["E0040350130F8C3D"]
    assert cfg.listen.port == 8800 and cfg.max_buffer_ms == 100
    assert cfg.mqtt.prefix == "tc/home" and cfg.mqtt.port == 1883
    assert cfg.players[0].sources == [{"type": "tone", "freq": 440}]
    assert cfg.figure_to_player() == {"E0040350130F8C3D": "kitchen"}


def test_duplicate_figure_rejected(tmp_path):
    with pytest.raises(ConfigError, match="E0040350130F8C3D"):
        load_config(
            write(
                tmp_path,
                "  - {id: a, name: A, figures: [E0040350130F8C3D]}\n"
                "  - {id: b, name: B, figures: [E0040350130F8C3D]}\n",
            )
        )


def test_duplicate_player_rejected(tmp_path):
    with pytest.raises(ConfigError, match="players"):
        load_config(write(tmp_path, "  - {id: a, name: A}\n  - {id: a, name: B}\n"))


@pytest.mark.parametrize("pid", ["Kitchen", "a b", "", "x" * 33, "../x"])
def test_bad_player_id_rejected(tmp_path, pid):
    with pytest.raises(ConfigError, match="id"):
        load_config(write(tmp_path, f"  - {{id: '{pid}', name: A}}\n"))


def test_bad_uid_rejected(tmp_path):
    with pytest.raises(ConfigError, match="figures"):
        load_config(write(tmp_path, "  - {id: a, name: A, figures: [XYZ]}\n"))


def test_player_with_several_sources(tmp_path):
    from teddy_audio_bridge.sources import airplay, sendspin, spotify

    cfg = load_config(write(tmp_path, "  - {id: kids, name: Kids, sources: [{type: airplay}, {type: spotify}, {type: sendspin}]}\n"))
    assert [s["type"] for s in cfg.players[0].sources] == ["airplay", "spotify", "sendspin"]
    assert [i.player_id for i in airplay.instances(cfg)] == ["kids"]
    assert [i.player_id for i in spotify.instances(cfg)] == ["kids"]
    assert [i.player_id for i in sendspin.instances(cfg)] == ["kids"]


def test_single_source_still_accepted(tmp_path):
    cfg = load_config(write(tmp_path, "  - {id: kids, name: Kids, source: {type: airplay}}\n"))
    assert cfg.players[0].sources == [{"type": "airplay"}]


def test_unknown_source_type_rejected(tmp_path):
    with pytest.raises(ConfigError, match="bluetooth"):
        load_config(write(tmp_path, "  - {id: kids, name: Kids, source: {type: bluetooth}}\n"))


def test_source_and_sources_together_rejected(tmp_path):
    with pytest.raises(ConfigError, match="sources"):
        load_config(write(tmp_path, "  - {id: kids, name: Kids, source: {type: tone}, sources: [{type: airplay}]}\n"))
