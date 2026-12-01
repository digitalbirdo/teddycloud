import pytest

from teddy_audio_bridge.config import ConfigError, load_config


def test_env_only_without_file():
    cfg = load_config(
        None,
        env={
            "TAB_PUBLIC_URL": "http://192.0.2.10:8800/",
            "TAB_TEDDYCLOUD__URL": "http://192.0.2.20",
            "TAB_MQTT__HOST": "192.0.2.30",
            "TAB_MQTT__PORT": "1884",
            "TAB_MQTT__PASSWORD": "pw",
            "TAB_SPOTIFY__URL_STREAMS": "true",
            "TAB_SPOTIFY__INTERFACES": "docker0, br0",
            "TAB_MAX_BUFFER_MS": "150",
        },
    )
    assert cfg.public_url == "http://192.0.2.10:8800"
    assert cfg.teddycloud.url == "http://192.0.2.20"
    assert (cfg.mqtt.host, cfg.mqtt.port, cfg.mqtt.password) == ("192.0.2.30", 1884, "pw")
    assert cfg.spotify.url_streams is True
    assert cfg.spotify.interfaces == ["docker0", "br0"]
    assert cfg.max_buffer_ms == 150


def test_env_overrides_file(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("mqtt: {host: from-file, port: 1883}\nspotify: {url_streams: false}\n")
    cfg = load_config(p, env={"TAB_MQTT__HOST": "from-env", "TAB_SPOTIFY__URL_STREAMS": "yes"})
    assert cfg.mqtt.host == "from-env" and cfg.mqtt.port == 1883
    assert cfg.spotify.url_streams is True


@pytest.mark.parametrize(
    "name, value, match",
    [
        ("TAB_MQTT__HOTS", "x", "TAB_MQTT__HOTS"),
        ("TAB_NOPE__X", "x", "TAB_NOPE__X"),
        ("TAB_MQTT__PORT", "eighteen", "TAB_MQTT__PORT"),
        ("TAB_SPOTIFY__URL_STREAMS", "maybe", "TAB_SPOTIFY__URL_STREAMS"),
    ],
)
def test_bad_env_named_in_error(name, value, match):
    with pytest.raises(ConfigError, match=match):
        load_config(None, env={name: value})


def test_players_as_yaml_in_env():
    cfg = load_config(None, env={"TAB_PLAYERS": "- {id: kids, name: Kids, sources: [{type: airplay}]}\n"})
    assert [(p.id, p.name, p.sources) for p in cfg.players] == [("kids", "Kids", [{"type": "airplay"}])]


def test_default_player_when_none_configured():
    cfg = load_config(None, env={})
    assert len(cfg.players) == 1
    p = cfg.players[0]
    assert (p.id, p.name, p.figures) == ("toniebox", "Toniebox", [])
    assert [s["type"] for s in p.sources] == ["airplay", "spotify", "sendspin"]


def test_default_player_name_and_opt_out():
    assert load_config(None, env={"TAB_DEFAULT_PLAYER__NAME": "Kinderzimmer"}).players[0].name == "Kinderzimmer"
    assert load_config(None, env={"TAB_DEFAULT_PLAYER__ENABLED": "false"}).players == []


def test_no_default_player_when_players_configured(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("players:\n  - {id: a, name: A, source: {type: tone}}\n")
    assert [x.id for x in load_config(p, env={}).players] == ["a"]


def test_non_tab_env_ignored():
    assert load_config(None, env={"PATH": "/bin", "HOME": "/root"}).mqtt.host == "teddycloud"


def test_docker_defaults_follow_the_image(monkeypatch, tmp_path):
    from teddy_audio_bridge import config as config_mod

    state, stub = tmp_path / "state", tmp_path / "libavahi_stub.so"
    monkeypatch.setattr(config_mod, "STATE_ROOT", state)
    monkeypatch.setattr(config_mod, "IMAGE_AVAHI_STUB", stub)
    cfg = load_config(None, env={})
    assert cfg.spotify.state_dir == "/tmp/teddy-audio-bridge-spotify"
    assert cfg.airplay.preload is None
    state.mkdir()
    stub.write_bytes(b"")
    cfg = load_config(None, env={})
    assert cfg.spotify.state_dir == str(state / "spotify")
    assert cfg.sendspin.state_dir == str(state / "sendspin")
    assert cfg.airplay.preload == str(stub)
    # the file still wins over these defaults
    p = tmp_path / "c.yaml"
    p.write_text("spotify: {state_dir: /elsewhere}\n")
    assert load_config(p, env={}).spotify.state_dir == "/elsewhere"
