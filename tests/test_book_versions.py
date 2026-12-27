import json
import time
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado import testing, web

from webserver import models
from webserver.handlers.base import CONF, BaseHandler
from webserver.handlers.book_versions import routes


COOKIE_SECRET = "book-versions-test"
BOOKS = {
    1: {"uuid": "original", "title": "A work", "authors": ("Author",), "publisher": "First publisher"},
    2: {"uuid": "translation", "title": "A work in translation", "authors": ("Author",)},
    3: {"uuid": "reprint", "title": "A work reprint", "publisher": "Second publisher"},
    4: {"uuid": "other", "title": "An unrelated book"},
}


def make_item(book_id, collector_id, scope):
    item = models.Item()
    item.book_id = book_id
    item.collector_id = collector_id
    item.scope = scope
    return item


class LibraryCache:
    def field_for(self, field, book_id):
        return BOOKS.get(book_id, {}).get(field)

    def search(self, query):
        return {book_id for book_id, book in BOOKS.items() if query in book["title"]}


class TestBookVersions(testing.AsyncHTTPTestCase):
    def get_app(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        models.Reader.__table__.create(engine)
        models.Item.__table__.create(engine)
        with self.sessions.begin() as session:
            session.add_all(
                [
                    models.Reader(id=1, username="editor", email="editor@example.com", permission="e"),
                    models.Reader(id=2, username="other", email="other@example.com", permission="e"),
                    make_item(1, 1, "public"),
                    make_item(2, 1, "private"),
                    make_item(3, 2, "public"),
                ]
            )
        # Old libraries gain the new table through the existing syncdb entry point.
        models.user_syncdb(engine)
        models.user_syncdb(engine)
        for setting in (patch.object(BaseHandler, "prepare"), patch.dict(CONF, {"auto_login": 0})):
            setting.start()
            self.addCleanup(setting.stop)
        return web.Application(
            routes(),
            SessionMaker=self.sessions,
            legacy=SimpleNamespace(new_api=LibraryCache()),
            build_time=0,
            default_cover="",
            cookie_secret=COOKIE_SECRET,
        )

    def call(self, url, method="GET", data=None, user=1):
        headers = {}
        if user is not None:
            values = {"user_id": str(user), "lt": str(int(time.time()))}
            cookies = [f"{key}={web.create_signed_value(COOKIE_SECRET, key, value).decode()}" for key, value in values.items()]
            headers["Cookie"] = "; ".join(cookies)
        kwargs = {"body": json.dumps(data)} if data is not None else {}
        response = self.fetch(f"/api/book/{url}", method=method, headers=headers, **kwargs)
        self.assertEqual(response.code, 200)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        return json.loads(response.body)

    def test_candidates_and_writes_follow_book_permissions(self):
        candidates = self.call("1/versions/candidates?name=work")
        self.assertEqual([book["id"] for book in candidates["books"]], [2])

        body = {"book_id": 2, "source_type": "original", "version_type": "translation"}
        self.assertEqual(self.call("1/versions", "POST", body, user=None)["err"], "user.need_login")
        self.assertEqual(self.call("1/versions", "POST", body, user=2)["err"], "book.not_found")
        self.assertEqual(self.call("1/versions", "POST", {**body, "book_id": 3})["err"], "permission")
        self.assertEqual(self.call("1/versions", "POST", {**body, "version_type": []})["err"], "params.invalid")
        self.assertEqual(self.call("1/versions", "POST", {**body, "book_id": 1})["err"], "params.invalid")
        self.assertEqual(self.call("1/versions", "POST", body)["err"], "ok")
        self.assertEqual(self.call("1/versions", "POST", body)["err"], "book.version.conflict")
        self.assertEqual(self.call("1/versions/candidates?name=work")["books"], [])

    def test_version_visibility_updates_and_unlink_preserve_book_state(self):
        with self.sessions.begin() as session:
            state = models.ReadingState(book_id=2, reader_id=1)
            state.set_read_state(1)
            session.add(state)
        body = {"book_id": 2, "source_type": "original", "version_type": "translation"}
        self.assertEqual(self.call("1/versions", "POST", body)["err"], "ok")
        self.assertEqual(self.call("2/versions")["versions"][0]["id"], 1)
        self.assertEqual(self.call("1/versions", user=2)["versions"], [])
        self.assertEqual(self.call("1/versions", user=None)["versions"], [])
        self.assertEqual(self.call("2/versions", user=2)["err"], "book.not_found")

        with self.sessions.begin() as session:
            session.get(models.Item, 2).scope = "public"
        visible = self.call("1/versions", user=2)["versions"][0]
        self.assertEqual((visible["id"], visible["version_type"], visible["can_edit"]), (2, "translation", False))
        self.assertEqual(self.call("1/versions/2", "DELETE", user=2)["err"], "permission")
        self.assertEqual(self.call("1/versions/2", "PUT", {"version_type": "reprint"})["err"], "ok")
        self.assertEqual(self.call("2/versions")["version_type"], "reprint")
        self.assertEqual(self.call("1/versions/2", "DELETE")["err"], "ok")
        self.assertEqual(self.call("1/versions")["versions"], [])
        self.assertIsNone(self.call("2/versions", user=2)["version_type"])
        with self.sessions() as session:
            self.assertEqual(session.query(models.ReadingState).filter_by(book_id=2).one().read_state, 1)
            self.assertEqual(session.get(models.Item, 2).scope, "public")
