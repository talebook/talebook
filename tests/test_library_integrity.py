from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver.models import user_syncdb
from webserver.services.library_integrity import capture_baseline, scan


class FakeCache:
    def __init__(self, root):
        self.root = Path(root)
        self.paths = {}
        self.book_dirs = {1: "Author/Good (1)", 2: "Author/Missing (2)", 3: "Author/Empty (3)"}
        self.formats = {1: ["EPUB"], 2: ["PDF"], 3: []}
        self.covers = {1: True, 2: False, 3: False}
        self.paths[1] = {"EPUB": str(self.root / "Author/Good (1)/book.epub")}
        self.paths[2] = {"PDF": str(self.root / "Author/Missing (2)/book.pdf")}

    def all_book_ids(self, type=None):
        ids = [1, 2, 3]
        return len(ids) if type is len else ids

    def field_for(self, field, book_id):
        if field == "formats":
            return list(self.formats.get(book_id, []))
        if field == "path":
            return self.book_dirs.get(book_id, "")
        if field == "cover":
            return self.covers.get(book_id, False)
        if field == "title":
            return "Book %d" % book_id
        return None

    def format_abspath(self, book_id, fmt):
        return self.paths.get(book_id, {}).get(fmt)


class TestLibraryIntegrity:
    def setup_method(self):
        self.temp = TemporaryDirectory()
        root = Path(self.temp.name)
        book_dir = root / "Author/Good (1)"
        book_dir.mkdir(parents=True)
        (book_dir / "book.epub").write_bytes(b"epub-content")
        (book_dir / "cover.jpg").write_bytes(b"cover")
        (book_dir / "metadata.opf").write_text("<package/>", encoding="utf-8")
        (book_dir / "notes.bak").write_text("stray", encoding="utf-8")
        (root / "Author/Missing (2)").mkdir(parents=True)
        (root / "stray.txt").write_text("orphan", encoding="utf-8")
        (root / "metadata.db").write_bytes(b"db")
        (root / ".caltrash/b/9").mkdir(parents=True)
        (root / ".caltrash/b/9/old.epub").write_bytes(b"old")
        engine = create_engine("sqlite://")
        user_syncdb(engine)
        self.sessions = sessionmaker(bind=engine)
        self.root = root
        self.cache = FakeCache(root)

    def teardown_method(self):
        self.temp.cleanup()

    def test_readonly_scan_reports_missing_cover_formats_orphans_and_drift(self):
        with self.sessions() as session:
            result = scan(self.cache, session, library_path=self.root, page=1, page_size=50)
        assert result["err"] == "ok"
        counts = result["summary"]["issue_counts"]
        assert counts["missing_file"] == 1
        assert counts["missing_format"] == 1
        assert counts["missing_cover"] == 2
        assert counts["orphan_file"] == 2
        assert counts["hash_drift"] == 0
        orphan_paths = sorted(item["path"] for item in result["items"] if item["type"] == "orphan_file")
        assert orphan_paths == ["Author/Good (1)/notes.bak", "stray.txt"]
        assert all(".caltrash" not in item.get("path", "") for item in result["items"])
        with self.sessions() as session:
            captured = capture_baseline(session, self.cache)
            assert captured["captured"] == 1
            assert captured["skipped"] == 1
        (self.root / "Author/Good (1)/book.epub").write_bytes(b"epub-changed")
        with self.sessions() as session:
            drift = scan(self.cache, session, library_path=self.root, page=1, page_size=50)
        drift_items = [item for item in drift["items"] if item["type"] == "hash_drift"]
        assert len(drift_items) == 1
        assert drift_items[0]["book_id"] == 1
        assert drift_items[0]["format"] == "EPUB"
        assert drift_items[0]["actual_sha256"] != drift_items[0]["expected_sha256"]
        with self.sessions() as session:
            no_hash = scan(self.cache, session, library_path=self.root, page=1, page_size=50, hash_check=False)
        assert no_hash["summary"]["issue_counts"]["hash_drift"] == 0

    def test_pagination_is_stable(self):
        with self.sessions() as session:
            first = scan(self.cache, session, library_path=self.root, page=1, page_size=2)
            second = scan(self.cache, session, library_path=self.root, page=2, page_size=2)
        assert first["has_more"] is True
        assert len(first["items"]) == 2 and len(second["items"]) == 2
        keys = [(item["type"], item["book_id"], item.get("path", "")) for item in first["items"] + second["items"]]
        assert keys == sorted(keys)
