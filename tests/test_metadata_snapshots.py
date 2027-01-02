import datetime
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, create_signed_value

from webserver.handlers.metadata_snapshots import routes
from webserver.models import Item, MetadataSnapshot, Reader, user_syncdb
from webserver.services.metadata_snapshots import (
    current_fields,
    diff_fields,
    record_change,
    restore_snapshot,
    snapshot_fields,
)


SECRET = "metadata-snapshots-test-key"


class FakeMetadata:
    def __init__(self, **values):
        self.title = values.get("title", "Title")
        self.authors = list(values.get("authors", ["Author"]))
        self.comments = values.get("comments", "")
        self.tags = list(values.get("tags", []))
        self.publisher = values.get("publisher", "")
        self.isbn = values.get("isbn", "")
        self.series = values.get("series", "")
        self.series_index = values.get("series_index", 1.0)
        self.rating = values.get("rating")
        self.language = values.get("language", "zho")
        self.pubdate = values.get("pubdate")

    def set(self, key, value):
        setattr(self, key, value)


class FakeLibrary:
    def __init__(self, metadata):
        self.metadata = metadata
        self.new_api = SimpleNamespace()
        self.set_tags_calls = []

    def get_metadata(self, book_id, index_is_id=False):
        return self.metadata.get(int(book_id))

    def set_metadata(self, book_id, mi, **kwargs):
        self.metadata[int(book_id)] = mi
        return mi

    def set_tags(self, book_id, tags):
        self.set_tags_calls.append((int(book_id), list(tags)))
        if int(book_id) in self.metadata:
            self.metadata[int(book_id)].tags = list(tags)

    def get_data_as_dict(self, ids=None, **kwargs):
        return [
            {"id": book_id, "title": self.metadata[book_id].title, "authors": list(self.metadata[book_id].authors)}
            for book_id in (ids or [])
            if book_id in self.metadata
        ]


class TestMetadataSnapshotService(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        user_syncdb(engine)
        self.sessions = sessionmaker(bind=engine)
        with self.sessions.begin() as session:
            session.add(Reader(id=1, username="editor"))
        self.library = FakeLibrary(
            {
                1: FakeMetadata(
                    title="Old title",
                    authors=["Old Author"],
                    tags=["old"],
                    comments="old comments",
                    publisher="Old Pub",
                    pubdate=datetime.datetime(2020, 1, 2),
                    rating=6,
                )
            }
        )

    def test_record_diff_and_restore_round_trip(self):
        with self.sessions() as session:
            before = current_fields(self.library, 1)
            self.library.metadata[1].title = "New title"
            self.library.metadata[1].tags = ["new"]
            after = current_fields(self.library, 1)
            snapshot = record_change(session, 1, 1, "manual_edit", before, after)
            assert snapshot.id is not None
            assert snapshot.source == "manual_edit"
            changes = {item["field"]: item for item in diff_fields(dict(snapshot.fields), after)}
            assert changes["title"]["before"] == "Old title"
            assert changes["title"]["after"] == "New title"
            assert set(changes) == {"title", "tags"}
            assert record_change(session, 1, 1, "manual_edit", after, after) is None
            restored = restore_snapshot(session, self.library, snapshot, 1)
            assert restored["title"] == "Old title"
            assert restored["tags"] == ["old"]
            assert restored["pubdate"].startswith("2020-01-02")
            snapshots = session.query(MetadataSnapshot).order_by(MetadataSnapshot.id).all()
            assert [row.source for row in snapshots] == ["manual_edit", "restore"]
            assert snapshots[0].restored_time is not None
            assert snapshots[1].fields["title"] == "New title"

    def test_record_change_swallows_snapshot_and_rollback_failures(self):
        class BrokenSession:
            def add(self, row):
                raise RuntimeError("add failed")

            def rollback(self):
                raise RuntimeError("rollback failed")

        with patch("webserver.services.metadata_snapshots.logging.exception"):
            self.assertIsNone(
                record_change(
                    BrokenSession(),
                    1,
                    1,
                    "manual_edit",
                    {"title": "Old"},
                    {"title": "New"},
                )
            )

    def test_snapshot_failure_never_breaks_metadata_write(self):
        with self.sessions() as session:
            before = current_fields(self.library, 1)
            after = dict(before, title="Changed")
            assert record_change(object(), 1, 1, "manual_edit", before, after) is None
            assert session.query(MetadataSnapshot).count() == 0

    def test_restore_to_empty_tags_clears_calibre_tags(self):
        with self.sessions() as session:
            before = snapshot_fields(self.library.metadata[1])
            before["tags"] = []
            self.library.metadata[1].tags = ["leftover"]
            from webserver.services.metadata_snapshots import apply_fields

            apply_fields(self.library, session, 1, before)
            assert self.library.metadata[1].tags == []
            assert (1, []) in self.library.set_tags_calls


class TestMetadataSnapshotHTTP(AsyncHTTPTestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        engine = create_engine(f"sqlite:///{Path(temp, 'users.db').as_posix()}")
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        user_syncdb(engine)
        with self.sessions.begin() as session:
            session.add_all(
                [
                    Reader(id=1, username="owner", email="owner@example.com"),
                    Reader(id=2, username="visitor", email="visitor@example.com"),
                ]
            )
            item = Item()
            item.book_id = 1
            item.scope = "public"
            item.collector_id = 1
            session.add(item)
        self.library = FakeLibrary({1: FakeMetadata(title="Current")})
        with self.sessions.begin() as session:
            session.add(
                MetadataSnapshot(
                    book_id=1,
                    reader_id=1,
                    source="manual_edit",
                    fields={"title": "Previous", "authors": ["Author"], "tags": []},
                )
            )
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

    def call(self, path, *, method="GET", data=None, reader=1):
        headers = {}
        if reader is not None:
            values = {"user_id": str(reader), "lt": str(int(time.time()))}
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

    def test_list_diff_restore_and_permissions(self):
        assert self.call("/api/book/1/metadata-snapshots", reader=None)["err"] == "user.need_login"
        listing = self.call("/api/book/1/metadata-snapshots")
        assert listing["err"] == "ok" and len(listing["snapshots"]) == 1
        assert listing["can_restore"] is True
        snapshot_id = listing["snapshots"][0]["id"]
        detail = self.call(f"/api/book/1/metadata-snapshots/{snapshot_id}")
        assert detail["err"] == "ok"
        changes = {item["field"]: item for item in detail["changes"]}
        assert changes["title"] == {"field": "title", "before": "Previous", "after": "Current"}
        assert self.call(f"/api/book/1/metadata-snapshots/{snapshot_id}/restore", method="POST", reader=2)["err"] == (
            "permission"
        )
        restored = self.call(f"/api/book/1/metadata-snapshots/{snapshot_id}/restore", method="POST")
        assert restored["err"] == "ok"
        assert restored["current"]["title"] == "Previous"
        assert self.call("/api/book/1/metadata-snapshots/999")["err"] == "metadata_snapshot.not_found"
