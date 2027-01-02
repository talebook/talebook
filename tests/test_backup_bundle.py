import importlib.util
import io
import json
import sqlite3
import tarfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backup_bundle.py"
SPEC = importlib.util.spec_from_file_location("backup_bundle", SCRIPT)
BACKUP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BACKUP)


def make_sqlite(path, table="items"):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute(f"INSERT INTO {table} (value) VALUES ('ok')")
        connection.commit()
    finally:
        connection.close()


def build_data_dir(root):
    make_sqlite(root / "books/calibre-webserver.db")
    make_sqlite(root / "books/library/metadata.db")
    (root / "books/settings").mkdir(parents=True)
    (root / "books/settings/auto.py").write_text("SITE_TITLE = 'Test'\n", encoding="utf-8")
    book_dir = root / "books/library/Author/Book (1)"
    book_dir.mkdir(parents=True)
    (book_dir / "book.epub").write_bytes(b"epub-data")
    trash = root / "books/library/.caltrash/b/9"
    trash.mkdir(parents=True)
    (trash / "old.epub").write_bytes(b"deleted")
    return root


def tamper_bundle(source, destination, target="books/settings/auto.py"):
    with tarfile.open(source, "r:gz") as reader, tarfile.open(destination, "w:gz") as writer:
        for member in reader.getmembers():
            data = reader.extractfile(member).read() if member.isfile() else b""
            if member.name == target:
                data = b"X" * len(data)
            info = tarfile.TarInfo(member.name)
            info.size = len(data)
            info.mode = member.mode
            info.mtime = 0
            writer.addfile(info, io.BytesIO(data))


class TestBackupBundle:
    def test_create_verify_and_isolated_restore_drill(self, tmp_path):
        data_dir = build_data_dir(tmp_path / "data")
        bundle = tmp_path / "backup.tar.gz"
        manifest = BACKUP.create_bundle(data_dir, bundle, with_books=True)
        paths = [item["path"] for item in manifest["files"]]
        assert "books/calibre-webserver.db" in paths
        assert "books/settings/auto.py" in paths
        assert "books/library/metadata.db" in paths
        assert "books/library/Author/Book (1)/book.epub" in paths
        assert all(".caltrash" not in path for path in paths)
        assert manifest["databases"] == ["books/calibre-webserver.db", "books/library/metadata.db"]
        verified = BACKUP.verify_bundle(bundle)
        assert verified["ok"] is True
        assert verified["errors"] == []
        assert verified["files_verified"] == len(paths)
        drill = BACKUP.restore_drill(bundle)
        assert drill["ok"] is True
        assert drill["errors"] == []
        assert drill["databases"] == {
            "books/calibre-webserver.db": "ok",
            "books/library/metadata.db": "ok",
        }
        assert drill["extracted_to"] is None
        kept = tmp_path / "restore"
        kept_drill = BACKUP.restore_drill(bundle, workdir=kept)
        assert kept_drill["ok"] is True
        assert kept_drill["extracted_to"] == str(kept.resolve())
        assert (kept / "books/settings/auto.py").read_text(encoding="utf-8") == "SITE_TITLE = 'Test'\n"

    def test_tampered_bundle_fails_checksum_and_bad_database_fails_drill(self, tmp_path):
        data_dir = build_data_dir(tmp_path / "data")
        bundle = tmp_path / "backup.tar.gz"
        BACKUP.create_bundle(data_dir, bundle, with_books=True)
        tampered = tmp_path / "tampered.tar.gz"
        tamper_bundle(bundle, tampered)
        verified = BACKUP.verify_bundle(tampered)
        assert verified["ok"] is False
        assert any("sha256 mismatch" in error for error in verified["errors"])
        drill = BACKUP.restore_drill(tampered)
        assert drill["ok"] is False
        bad_data = tmp_path / "bad-data"
        bad_data.mkdir()
        (bad_data / "books/settings").mkdir(parents=True)
        (bad_data / "books/settings/auto.py").write_text("not python !!!", encoding="utf-8")
        (bad_data / "books/calibre-webserver.db").parent.mkdir(parents=True, exist_ok=True)
        (bad_data / "books/calibre-webserver.db").write_bytes(b"not a sqlite database")
        bad_bundle = tmp_path / "bad.tar.gz"
        BACKUP.create_bundle(bad_data, bad_bundle)
        bad_drill = BACKUP.restore_drill(bad_bundle)
        assert bad_drill["ok"] is False
        assert bad_drill["databases"]["books/calibre-webserver.db"].startswith("error")
        assert any("python settings parse failed" in error for error in bad_drill["errors"])

    def test_cli_create_verify_round_trip(self, tmp_path, capsys):
        data_dir = build_data_dir(tmp_path / "data")
        bundle = tmp_path / "cli.tar.gz"
        assert BACKUP.main(["create", "--data-dir", str(data_dir), "--output", str(bundle)]) == 0
        created = json.loads(capsys.readouterr().out)
        assert created["ok"] is True
        assert BACKUP.main(["verify", str(bundle)]) == 0
        verified = json.loads(capsys.readouterr().out)
        assert verified["ok"] is True
        assert BACKUP.main(["restore-drill", str(bundle)]) == 0
        drilled = json.loads(capsys.readouterr().out)
        assert drilled["ok"] is True
