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

from webserver.handlers.book_lists import routes
from webserver.models import Item, PersonalBookListEntry, Reader, user_syncdb


LISTS = "/api/book-list"
MISSING = "book_list.not_found"
SECRET = "personal book list test key"


class Library:
    """Calibre metadata boundary for an HTTP test against the real permission and persistence code."""

    def __init__(self):
        self.new_api = self
        self.titles = {11: "Open book", 12: "Private book"}

    def get_data_as_dict(self, ids):
        return [
            {
                "id": bid,
                "title": self.titles[bid],
                "timestamp": datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
                "rating": None,
                "authors": ["Test Author"],
                "tags": [],
            }
            for bid in ids
            if bid in self.titles
        ]


class TestPersonalBookLists(AsyncHTTPTestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        engine = create_engine(f"sqlite:///{Path(temp, 'users.db').as_posix()}")
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        user_syncdb(engine)
        with self.sessions.begin() as session:
            session.add_all([Reader(id=1, username="owner"), Reader(id=2, username="visitor")])
            private_book = Item()
            private_book.book_id = 12
            private_book.scope = "private"
            private_book.collector_id = 1
            session.add(private_book)
        self.library = Library()
        self.enterContext(patch.dict("webserver.handlers.base.CONF", {"installed": True, "INVITE_MODE": False}))
        super().setUp()

    def get_app(self):
        return Application(
            routes(),
            SessionMaker=self.sessions,
            legacy=self.library,
            build_time=None,
            default_cover=None,
            cookie_secret=SECRET,
        )

    def request(self, path=LISTS, *, method="GET", data=None, reader=1):
        headers = {}
        if reader is not None:
            cookies = [
                f"{key}={create_signed_value(SECRET, key, str(value)).decode()}"
                for key, value in (("user_id", reader), ("lt", int(time.time())))
            ]
            headers["Cookie"] = "; ".join(cookies)
        body = b"" if method in ("PUT", "POST", "PATCH") else None
        if data is not None:
            body = json.dumps(data)
        response = self.fetch(path, method=method, headers=headers, body=body)
        assert response.code == 200
        assert response.headers["Cache-Control"] == "private, no-store"
        return json.loads(response.body)

    def create(self, name="Reading group", reader=1):
        result = self.request(method="POST", data={"name": name}, reader=reader)
        assert result["err"] == "ok", result
        return result["list"]

    def test_manage_independent_lists_and_membership(self):
        first = self.create("  First  ")
        second = self.create("Second")
        path = f"{LISTS}/{first['id']}"
        assert first["name"] == "First"
        assert first["share_token"] is None
        assert {item["id"] for item in self.request()["lists"]} == {first["id"], second["id"]}
        assert self.request(path)["books"] == []
        for _ in range(2):
            assert self.request(f"{path}/book/11", method="PUT")["err"] == "ok"
        assert self.request(f"{path}/book/999", method="PUT")["err"] == "params.book.invalid"
        assert [book["id"] for book in self.request(path)["books"]] == [11]
        assert self.request(f"{LISTS}/{second['id']}")["books"] == []
        assert self.request(path, method="PATCH", data={"name": "Renamed"})["err"] == "ok"
        assert self.request(path)["list"]["name"] == "Renamed"
        assert self.request(f"{path}/book/11", method="DELETE")["err"] == "ok"
        assert self.request(path)["books"] == []
        assert self.request(f"{path}/book/12", method="PUT")["err"] == "ok"
        token = self.request(f"{path}/share", method="PUT")["list"]["share_token"]
        assert self.request(path, method="DELETE")["err"] == "ok"
        assert self.request(f"/api/shared-book-list/{token}", reader=2)["err"] == MISSING
        assert self.request(path)["err"] == MISSING
        with self.sessions() as session:
            assert session.query(PersonalBookListEntry).count() == 0
        assert self.create("New list")["id"] > first["id"]
        assert self.library.titles == {11: "Open book", 12: "Private book"}

    def test_only_owner_can_manage_and_add_visible_books(self):
        owned = self.create()
        path = f"{LISTS}/{owned['id']}"
        visitor_list = self.create(reader=2)
        assert [item["id"] for item in self.request(reader=2)["lists"]] == [visitor_list["id"]]
        assert self.request(reader=None)["err"] == "user.need_login"
        for target, method, data in (
            (path, "GET", None),
            (path, "PATCH", {"name": "Somebody else's edit"}),
            (path, "DELETE", None),
            (f"{path}/share", "PUT", None),
            (f"{path}/share", "DELETE", None),
            (f"{path}/book/11", "PUT", None),
            (f"{path}/book/11", "DELETE", None),
        ):
            assert self.request(target, method=method, data=data, reader=2)["err"] == MISSING
        assert self.request(path)["list"] == owned
        visitor_book = f"{LISTS}/{visitor_list['id']}/book/12"
        assert self.request(visitor_book, method="PUT", reader=2)["err"] == "params.book.invalid"
        assert self.request(method="POST", data={"name": " "})["err"] == "params.name.invalid"
        assert self.request(method="POST", data={"name": "x" * 101})["err"] == "params.name.invalid"

    def test_same_link_filters_by_account_and_refreshes_permissions(self):
        path = f"{LISTS}/{self.create()['id']}"
        for book in (11, 12):
            assert self.request(f"{path}/book/{book}", method="PUT")["err"] == "ok"
        token = self.request(f"{path}/share", method="PUT")["list"]["share_token"]
        shared_path = f"/api/shared-book-list/{token}"
        assert self.request(f"{path}/share", method="PUT")["list"]["share_token"] == token
        assert self.request(shared_path, reader=None)["err"] == "user.need_login"

        owner_copy = self.request(shared_path, reader=1)
        visitor_copy = self.request(shared_path, reader=2)
        assert [book["id"] for book in owner_copy["books"]] == [11, 12]
        assert [book["id"] for book in visitor_copy["books"]] == [11]
        assert set(visitor_copy) == {"err", "name", "books", "msg"}
        assert "Private book" not in json.dumps(visitor_copy)
        assert self.fetch(shared_path, method="DELETE").code == 405

        with self.sessions.begin() as session:
            session.get(Item, 12).scope = "public"
        assert [book["id"] for book in self.request(shared_path, reader=2)["books"]] == [11, 12]
        self.library.titles.pop(11)
        assert [book["id"] for book in self.request(shared_path, reader=2)["books"]] == [12]
        assert self.request(f"{path}/share", method="DELETE")["err"] == "ok"
        assert self.request(shared_path, reader=1)["err"] == MISSING
        assert self.request(shared_path, reader=2)["err"] == MISSING
        new_token = self.request(f"{path}/share", method="PUT")["list"]["share_token"]
        assert new_token != token
        assert self.request(shared_path, reader=2)["err"] == MISSING
        assert self.request(f"/api/shared-book-list/{new_token}", reader=2)["err"] == "ok"
