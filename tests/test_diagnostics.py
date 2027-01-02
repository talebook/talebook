import json
from pathlib import Path
from tempfile import TemporaryDirectory

from webserver.services.diagnostics import build_diagnostics, export_json, redacted_config, startup_status


class FakeCache:
    def __init__(self, count):
        self.count = count

    def all_book_ids(self, type=None):
        return self.count if type is len else list(range(self.count))


class TestDiagnostics:
    def test_snapshot_redacts_secrets_and_whitelists_status_and_tasks(self):
        with TemporaryDirectory() as tmp:
            status_dir = Path(tmp)
            (status_dir / "status.json").write_text(
                json.dumps(
                    {
                        "phase": "ready",
                        "updated_at": "2026-01-01T00:00:00Z",
                        "steps": [
                            {"name": "permission", "status": "ok", "code": None},
                            {"name": "migrate", "status": "ok", "code": None},
                        ],
                        "secret": "should-not-leak",
                    }
                ),
                encoding="utf-8",
            )
            conf = {
                "site_title": "My Library",
                "ALLOW_REGISTER": False,
                "SMTP_PASSWORD": "supersecret",
                "cookie_secret": "cookie-secret-value",
                "VOICEBOOK_OPENAI_API_KEY": "sk-test",
            }
            tasks = [
                {
                    "id": 7,
                    "service_type": "scan",
                    "service_item": "Scan",
                    "status": "running",
                    "progress": 10,
                    "error_message": "token=leak",
                    "owner_id": 1,
                }
            ]
            diagnostics = build_diagnostics(cache=FakeCache(12), status_dir=status_dir, conf=conf, tasks=tasks)
            assert diagnostics["version"]
            assert diagnostics["startup"]["available"] is True
            assert diagnostics["startup"]["phase"] == "ready"
            assert [step["name"] for step in diagnostics["startup"]["steps"]] == ["permission", "migrate"]
            assert "secret" not in diagnostics["startup"]
            assert diagnostics["config"]["values"]["site_title"] == "My Library"
            assert diagnostics["config"]["values"]["ALLOW_REGISTER"] is False
            assert "SMTP_PASSWORD" in diagnostics["config"]["redacted_keys"]
            assert diagnostics["index"] == {"available": True, "book_count": 12}
            assert diagnostics["tasks"]["running_count"] == 1
            assert diagnostics["tasks"]["items"][0]["id"] == 7
            assert "error_message" not in diagnostics["tasks"]["items"][0]
            assert "owner_id" not in diagnostics["tasks"]["items"][0]
            exported = export_json(diagnostics)
            for secret in ("supersecret", "cookie-secret-value", "sk-test", "token=leak", "should-not-leak"):
                assert secret not in exported
            assert json.loads(exported)["schema_version"] == 1

    def test_missing_status_file_and_invalid_config_are_safe(self):
        with TemporaryDirectory() as tmp:
            assert startup_status(tmp) == {"available": False, "phase": "unknown", "steps": []}
        redacted = redacted_config({"site_title": "X", "secret": "value"})
        assert redacted["values"] == {"site_title": "X"}
        assert redacted["redacted_key_count"] == 1
        assert redacted["redacted_keys"] == ["secret"]
