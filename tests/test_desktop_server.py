import json

import desktop_server


def test_new_install_uses_local_app_data(monkeypatch, tmp_path):
    monkeypatch.setattr(desktop_server, "user_root", lambda: tmp_path / "profile" / "SONE")
    monkeypatch.setattr(desktop_server, "load_settings", lambda: {})
    monkeypatch.setattr(desktop_server.sys, "frozen", False, raising=False)
    monkeypatch.setattr(desktop_server, "__file__", str(tmp_path / "install" / "desktop_server.py"))
    assert desktop_server.data_directory() == (tmp_path / "profile" / "SONE" / "dados")


def test_existing_legacy_database_is_reused(monkeypatch, tmp_path):
    install = tmp_path / "install"
    legacy = install / "dados"
    legacy.mkdir(parents=True)
    (legacy / "base.sqlite3").write_bytes(b"existing-db")
    monkeypatch.setattr(desktop_server, "load_settings", lambda: {})
    monkeypatch.setattr(desktop_server.sys, "frozen", False, raising=False)
    monkeypatch.setattr(desktop_server, "__file__", str(install / "desktop_server.py"))
    assert desktop_server.data_directory() == legacy


def test_configured_data_directory_takes_precedence(monkeypatch, tmp_path):
    configured = tmp_path / "custom-data"
    monkeypatch.setattr(desktop_server, "load_settings", lambda: {"data_dir": str(configured)})
    assert desktop_server.data_directory() == configured.resolve()


def test_settings_are_written_atomically(monkeypatch, tmp_path):
    monkeypatch.setattr(desktop_server, "settings_path", lambda: tmp_path / "config" / "server-settings.json")
    selected = tmp_path / "data"
    desktop_server.save_settings(selected)
    result = json.loads((tmp_path / "config" / "server-settings.json").read_text(encoding="utf-8"))
    assert result["data_dir"] == str(selected.resolve())
    assert not (tmp_path / "config" / "server-settings.tmp").exists()


def test_frozen_runtime_finds_bundled_tesseract(monkeypatch, tmp_path):
    runtime = tmp_path / "_internal"
    ocr_dir = runtime / "tesseract"
    ocr_dir.mkdir(parents=True)
    binary = ocr_dir / "tesseract.exe"
    binary.write_bytes(b"test-binary")
    monkeypatch.setattr(desktop_server.sys, "frozen", True, raising=False)
    monkeypatch.setattr(desktop_server.sys, "_MEIPASS", str(runtime), raising=False)
    assert desktop_server.bundled_tesseract() == binary


def test_source_runtime_finds_packaged_tesseract(monkeypatch, tmp_path):
    project = tmp_path / "project"
    ocr_dir = project / "packaging" / "tesseract"
    ocr_dir.mkdir(parents=True)
    binary = ocr_dir / "tesseract.exe"
    binary.write_bytes(b"test-binary")
    monkeypatch.setattr(desktop_server.sys, "frozen", False, raising=False)
    monkeypatch.setattr(desktop_server, "__file__", str(project / "desktop_server.py"))
    assert desktop_server.bundled_tesseract() == binary
