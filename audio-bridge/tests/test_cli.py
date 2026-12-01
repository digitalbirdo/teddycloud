from teddy_audio_bridge.__main__ import main


def test_assign_without_config_file(monkeypatch, capsys):
    monkeypatch.setenv("TAB_PUBLIC_URL", "http://bridge:8800")
    monkeypatch.delenv("TAB_CONFIG", raising=False)
    monkeypatch.setattr("teddy_audio_bridge.config.Path.exists", lambda self: False)  # no /config/config.yaml
    assert main(["assign", "E0040350130F8C3D", "player", "--dry-run"]) == 0
    assert capsys.readouterr().out.strip() == "E0040350130F8C3D -> player toniebox"


def test_config_from_tab_config(monkeypatch, tmp_path, capsys):
    p = tmp_path / "c.yaml"
    p.write_text("public_url: http://x:1\nplayers:\n  - {id: car, name: Car}\n")
    monkeypatch.setenv("TAB_CONFIG", str(p))
    assert main(["assign", "E0040350130F8C3D", "player", "--dry-run"]) == 0
    assert "player car" in capsys.readouterr().out


def test_config_error_exit_code(monkeypatch, capsys):
    monkeypatch.setenv("TAB_MQTT__PORTT", "1")
    assert main(["assign", "E0040350130F8C3D", "player", "--dry-run"]) == 2
    assert "TAB_MQTT__PORTT" in capsys.readouterr().err
