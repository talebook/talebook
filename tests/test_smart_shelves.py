import datetime
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, create_signed_value

from webserver.handlers.smart_shelves import routes
from webserver.models import Reader, user_syncdb


SECRET = "smart-shelf-test-key"
ENDPOINT = "/api/smart-shelf"
FICTION_FILTERS = {
    "schema_version": 1,
    "match": "all",
    "clauses": [{"field": "tag", "op": "exact", "value": "fiction"}],
}


class Library:
    """Minimal Calibre boundary covering list rendering and search."""

    def __init__(self):
        self.new_api = self
        self.titles = {1: "Open book", 2: "Private book"}
        self.authors = {1: ["Author A"], 2: ["Author B"]}
        self.tags = {1: ["fiction"], 2: ["fiction"]}

    def all_book_ids(self, type=None):
        ids = sorted(self.titles)
        return len(ids) if type is len else ids

    def field_for(self, field, book_id):
        if field == "title":
            return self.titles.get(book_id)
        if field == "authors":
            return self.authors.get(book_id, [])
        if field == "tags":
            return self.tags.get(book_id, [])
        if field == "formats":
            return ["EPUB"] if book_id in self.titles else []
        if field == "timestamp":
            return datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        if field == "pubdate":
            return datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)
        if field == "series_index":
            return 1.0
        return None

    def search(self, query):
        if 'tags:"=fiction"' in query:
            return {1, 2}
        return set()

    def get_data_as_dict(self, ids, **kwargs):
        return [
            {
                "id": book_id,
                "title": self.titles[book_id],
                "authors": self.authors[book_id],
                "tags": self.tags[book_id],
                "publisher": "",
                "comments": "",
                "series": None,
                "series_index": 1.0,
                "rating": 0,
                "timestamp": self.field_for("timestamp", book_id),
                "pubdate": self.field_for("pubdate", book_id),
                "language": "zho",
                "isbn": "",
                "author_sort": self.authors[book_id][0],
                "available_formats": ["EPUB"],
            }
            for book_id in ids
            if book_id in self.titles
        ]

    def cover_last_modified(self, book_id, index_is_id=False):
        return None

    def sizeof_format(self, book_id, fmt, index_is_id=False):
        return 10


class TestSmartShelves(AsyncHTTPTestCase):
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
        self.library = Library()
        self.enterContext(
            patch.dict(
                "webserver.handlers.base.CONF",
                {"installed": True, "INVITE_MODE": False, "DEFAULT_PAGE_SIZE": 60},
            )
        )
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

    def request(self, path=ENDPOINT, *, method="GET", data=None, reader=1):
        headers = {}
        if reader is not None:
            values = {"user_id": str(reader), "lt": str(int(time.time()))}
            cookies = [f"{key}={create_signed_value(SECRET, key, value).decode()}" for key, value in values.items()]
            headers["Cookie"] = "; ".join(cookies)
        body = json.dumps(data).encode("utf-8") if data is not None else None
        response = self.fetch(path, method=method, headers=headers, body=body)
        assert response.code == 200
        assert response.headers["Cache-Control"] == "private, no-store"
        return json.loads(response.body)

    def create_shelf(self, name="Fiction", reader=1, **overrides):
        payload = {"name": name, "query": "", "filters": FICTION_FILTERS, "sort": "", "order": ""}
        payload.update(overrides)
        return self.request(method="POST", data=payload, reader=reader)

    def test_crud_validation_and_duplicate_name(self):
        created = self.create_shelf("  Fiction  ")
        assert created["err"] == "ok"
        shelf = created["shelf"]
        assert shelf["name"] == "Fiction"
        assert shelf["canonical_query"] == 'tags:"=fiction"'
        assert self.create_shelf("Fiction")["err"] == "smart_shelf.name.conflict"
        assert self.create_shelf("", reader=1)["err"] == "params.name.invalid"
        assert self.create_shelf("Empty", query="", filters={})["err"] == "params.search.invalid"
        assert self.create_shelf("Bad", filters={"schema_version": 1, "clauses": [{"field": "nope"}]})["err"] == (
            "params.search.invalid"
        )
        path = f"{ENDPOINT}/{shelf['id']}"
        updated = self.request(path, method="PATCH", data={"name": "Stories"})
        assert updated["err"] == "ok"
        assert updated["shelf"]["name"] == "Stories"
        assert updated["shelf"]["filters"] == FICTION_FILTERS
        assert [item["name"] for item in self.request()["shelves"]] == ["Stories"]
        assert self.request(path, method="DELETE")["err"] == "ok"
        assert self.request(path)["err"] == "smart_shelf.not_found"

    def test_books_follow_visibility_and_owner_isolation(self):
        created = self.create_shelf()
        shelf_id = created["shelf"]["id"]
        with self.sessions.begin() as session:
            item = __import__("webserver.models", fromlist=["Item"]).Item()
            item.book_id = 2
            item.scope = "private"
            item.collector_id = 2
            session.add(item)
        result = self.request(f"{ENDPOINT}/{shelf_id}/books")
        assert result["err"] == "ok"
        assert result["total"] == 1
        assert [book["id"] for book in result["books"]] == [1]
        assert result["shelf"]["name"] == "Fiction"
        assert self.request(f"{ENDPOINT}/{shelf_id}/books", reader=2)["err"] == "smart_shelf.not_found"
        assert self.request(f"{ENDPOINT}/{shelf_id}", reader=2)["err"] == "smart_shelf.not_found"
        assert self.request(ENDPOINT, reader=None)["err"] == "user.need_login"
