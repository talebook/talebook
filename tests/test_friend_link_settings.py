import json
import sys

from webserver import loader, settings


def test_legacy_friend_links_keep_their_order_and_reload_in_saved_order(tmp_path, monkeypatch):
    legacy_order = [
        {"text": "Library", "href": "https://example.org/library"},
        {"text": "Reviews", "href": "https://example.org/reviews"},
        {"text": "Publisher", "href": "https://example.org/publisher"},
    ]
    auto_path = tmp_path / "auto.py"
    auto_path.write_text(f"settings = {{'FRIENDS': {legacy_order!r}}}\n", encoding="utf-8")
    monkeypatch.setitem(settings.settings, "settings_path", str(tmp_path))
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.setitem(sys.modules, "manual", None)
    monkeypatch.setitem(sys.modules, "auto", None)
    del sys.modules["auto"]

    config = loader.SettingsLoader()
    assert config["FRIENDS"] == legacy_order

    updated_order = [legacy_order[1], legacy_order[0], legacy_order[2]]
    config.loads(json.dumps({"FRIENDS": updated_order}))
    config.dumpfile()

    del sys.modules["auto"]
    assert loader.SettingsLoader()["FRIENDS"] == updated_order
