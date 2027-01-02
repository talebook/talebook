import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, create_signed_value

from webserver.handlers.library_maintenance import routes
from webserver.models import Reader, user_syncdb


SECRET = "library-maintenance-test-key"


class FakeCache:
    def __init__(self, root):
        self.root = Path(root)
        self.backend = SimpleNamespace(library_path=str(self.root))
        self.books = {
            1: {"title": "The Book!", "authors": ["Alice"], "tags": ["old"], "formats": ["EPUB"]},
            2: {"title": "the book", "authors": ["alice"], "tags": ["old"], "formats": ["PDF"]},
        }
        self.paths = {
            1: {"EPUB": str(self.root / "Author/Book (1)/book.epub")},
            2: {"PDF": str(self.root / "Author/Book (2)/book.pdf")},
        }

    def all_book_ids(self, type=None):
        ids = sorted(self.books)
        return len(ids) if type is len else ids

    def has_id(self, book_id):
        return int(book_id) in self.books

    def field_for(self, field, book_id):
        book = self.books.get(book_id, {})
        if field == "path":
            return "Author/Book (%d)" % book_id
        if field == "cover":
            return True
        if field == "title":
            return book.get("title")
        if field == "authors":
            return book.get("authors", [])
        if field == "tags":
            return list(book.get("tags", []))
        if field == "formats":
            return list(book.get("formats", []))
        if field == "identifiers":
            return {}
        return None

    def format_abspath(self, book_id, fmt):
        return self.paths.get(book_id, {}).get(fmt)

    def get_item_id(self, field, name):
        assert field == "tags"
        names = sorted({tag for book in self.books.values() for tag in book["tags"]})
        return names.index(name) + 1 if name in names else None

    def search(self, query):
        if 'tags:"=old"' in query:
            return {book_id for book_id, book in self.books.items() if "old" in book["tags"]}
        return set()

    def rename_items(self, field, mapping):
        assert field == "tags"
        names = sorted({tag for book in self.books.values() for tag in book["tags"]})
        old_by_id = {index + 1: name for index, name in enumerate(names)}
        rename = {old_by_id[tag_id]: new_name for tag_id, new_name in mapping.items() if tag_id in old_by_id}
        for book in self.books.values():
            updated = []
            for tag in book["tags"]:
                replacement = rename.get(tag, tag)
                if replacement not in updated:
                    updated.append(replacement)
            book["tags"] = updated
        return {}, {}


class FakeLibrary:
    def __init__(self, root):
        self.new_api = FakeCache(root)
        self.cache = self.new_api

    def set_tags(self, book_id, tags):
        self.cache.books[int(book_id)]["tags"] = list(tags)


class TestLibraryMaintenanceHTTP(AsyncHTTPTestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.root = Path(temp)
        book_dir = self.root / "Author/Book (1)"
        book_dir.mkdir(parents=True)
        (book_dir / "book.epub").write_bytes(b"epub")
        (book_dir / "cover.jpg").write_bytes(b"cover")
        (book_dir / "metadata.opf").write_text("<package/>", encoding="utf-8")
        (self.root / "Author/Book (2)").mkdir(parents=True)
        engine = create_engine(f"sqlite:///{(self.root / 'users.db').as_posix()}")
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        user_syncdb(engine)
        with self.sessions.begin() as session:
            session.add_all(
                [
                    Reader(id=1, username="admin", email="admin@example.com", admin=True),
                    Reader(id=2, username="reader", email="reader@example.com"),
                ]
            )
        self.library = FakeLibrary(self.root)
        self.enterContext(patch.dict("webserver.handlers.base.CONF", {"installed": True, "INVITE_MODE": False}))
        super().setUp()

    def get_app(self):
        return Application(
            routes(),
            SessionMaker=self.sessions,
            legacy=self.library,
            build_time=0,
            default_cover="",
            cookie_secret=SECRET,
        )

    def call(self, path, *, method="GET", data=None, user=1, admin=True):
        headers = {}
        if user is not None:
            values = {"user_id": str(user), "lt": str(int(time.time()))}
            if admin:
                values["admin_id"] = str(user)
            headers["Cookie"] = "; ".join(
                f"{key}={create_signed_value(SECRET, key, value).decode()}" for key, value in values.items()
            )
        if data is not None:
            body = json.dumps(data).encode("utf-8")
        elif method in ("POST", "PATCH", "PUT"):
            body = b"{}"
        else:
            body = None
        response = self.fetch(path, method=method, headers=headers, body=body)
        assert response.code == 200
        return json.loads(response.body)

    def test_admin_guard_and_integrity_storage_duplicate_diagnostics(self):
        assert self.call("/api/admin/diagnostics", user=None, admin=False)["err"] == "user.need_login"
        assert self.call("/api/admin/diagnostics", user=2, admin=False)["err"] == "permission.not_admin"
        integrity = self.call("/api/admin/library/integrity")
        assert integrity["err"] == "ok"
        assert integrity["summary"]["issue_counts"]["missing_file"] == 1
        baseline = self.call("/api/admin/library/integrity/baseline", method="POST")
        assert baseline["err"] == "ok" and baseline["captured"] == 1
        with patch(
            "webserver.handlers.library_maintenance.TrashManager.get_trash_sizes", return_value={"trash": 3, "upload": 4}
        ):
            with patch("webserver.handlers.library_maintenance.TrashManager.list_books", return_value=[]):
                storage = self.call("/api/admin/storage/attribution")
        assert storage["err"] == "ok"
        assert storage["summary"]["reclaimable"]["total_bytes"] == 7
        assert self.call("/api/admin/storage/reclaim", method="POST", data={})["err"] == "params.confirm"
        with patch("webserver.handlers.library_maintenance.TrashManager.clear_trashs", return_value=[]) as clear:
            with patch(
                "webserver.handlers.library_maintenance.TrashManager.get_trash_sizes", return_value={"trash": 0, "upload": 0}
            ):
                reclaimed = self.call("/api/admin/storage/reclaim", method="POST", data={"confirm": True})
        assert reclaimed["err"] == "ok"
        clear.assert_called_once()
        duplicates = self.call("/api/admin/duplicate/review")
        assert duplicates["err"] == "ok" and duplicates["total_groups"] == 1
        assert duplicates["readonly"] is True
        diagnostics = self.call("/api/admin/diagnostics")
        assert diagnostics["err"] == "ok"
        assert diagnostics["diagnostics"]["index"]["book_count"] == 2
        response = self.fetch(
            "/api/admin/diagnostics/export",
            headers={
                "Cookie": "; ".join(
                    f"{key}={create_signed_value(SECRET, key, value).decode()}"
                    for key, value in {
                        "user_id": "1",
                        "lt": str(int(time.time())),
                        "admin_id": "1",
                    }.items()
                )
            },
        )
        assert response.code == 200
        assert response.headers["Content-Type"].startswith("application/json")
        assert "attachment" in response.headers["Content-Disposition"]
        assert json.loads(response.body)["schema_version"] == 1
        assert (
            self.fetch(
                "/api/admin/diagnostics/export",
                headers={
                    "Cookie": "; ".join(
                        f"{key}={create_signed_value(SECRET, key, value).decode()}"
                        for key, value in {"user_id": "2", "lt": str(int(time.time()))}.items()
                    )
                },
            ).code
            == 403
        )

    def test_tag_preview_rename_history_and_undo(self):
        preview = self.call("/api/admin/tag/preview?old_name=old&new_name=new")
        assert preview["err"] == "ok"
        assert preview["affected_count"] == 2
        assert preview["merge"] is False
        renamed = self.call("/api/admin/tag/rename", method="POST", data={"old_name": "old", "new_name": "new"})
        assert renamed["err"] == "ok"
        snapshot_id = renamed["snapshot"]["id"]
        assert self.library.cache.books[1]["tags"] == ["new"]
        history = self.call("/api/admin/tag/rename/history")
        assert history["err"] == "ok" and history["history"][0]["can_undo"] is True
        undone = self.call("/api/admin/tag/undo", method="POST", data={"snapshot_id": snapshot_id})
        assert undone["err"] == "ok" and undone["restored"] == 2
        assert self.library.cache.books[1]["tags"] == ["old"]
        assert self.call("/api/admin/tag/undo", method="POST", data={"snapshot_id": snapshot_id})["err"] == (
            "tag.snapshot.undone"
        )
