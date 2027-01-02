import datetime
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

from webserver.handlers.privacy import routes
from webserver.models import (
    Annotation,
    AnnotationVote,
    BookPreferredFormat,
    KoreaderPosition,
    PersonalBookList,
    PersonalBookListEntry,
    Reader,
    ReadingDurationEntry,
    ReadingState,
    SmartShelf,
    user_syncdb,
)
from webserver.services.privacy_console import PrivacyError, delete_domains, export_data, inventory, normalize_domains


SECRET = "privacy-console-test-key"


def seed(session):
    session.add_all(
        [
            Reader(id=1, username="alice", name="Alice", email="alice@example.com"),
            Reader(id=2, username="bob", name="Bob", email="bob@example.com"),
        ]
    )
    session.flush()
    note = Annotation(
        reader_id=1,
        book_id=10,
        client_id="note-1",
        annotation_type="note",
        is_private=True,
        content="Alice note",
        create_time=datetime.datetime.now(),
        update_time=datetime.datetime.now(),
    )
    review = Annotation(
        reader_id=1,
        book_id=11,
        client_id="review:1",
        annotation_type="book_comment",
        rating=8,
        content="Alice review",
        review_status="approved",
        create_time=datetime.datetime.now(),
        update_time=datetime.datetime.now(),
    )
    bob_note = Annotation(
        reader_id=2,
        book_id=10,
        client_id="note-2",
        annotation_type="note",
        is_private=True,
        content="Bob note",
        create_time=datetime.datetime.now(),
        update_time=datetime.datetime.now(),
    )
    session.add_all([note, review, bob_note])
    session.flush()
    session.add(AnnotationVote(annotation_id=note.id, reader_id=1, value=1))
    alice_list = PersonalBookList(reader_id=1, name="Alice list")
    bob_list = PersonalBookList(reader_id=2, name="Bob list")
    session.add_all([alice_list, bob_list])
    session.flush()
    session.add_all(
        [
            PersonalBookListEntry(list_id=alice_list.id, book_id=10),
            PersonalBookListEntry(list_id=bob_list.id, book_id=11),
            ReadingState(book_id=10, reader_id=1),
            ReadingState(book_id=10, reader_id=2),
            ReadingDurationEntry(reader_id=1, book_id=10, day=datetime.date(2026, 1, 1), seconds=60, fingerprint="fp1"),
            ReadingDurationEntry(reader_id=2, book_id=10, day=datetime.date(2026, 1, 1), seconds=30, fingerprint="fp2"),
            KoreaderPosition(reader_id=1, book_id=10, format="epub", percent=0.5),
            SmartShelf(reader_id=1, name="Alice shelf", query="alice"),
            SmartShelf(reader_id=2, name="Bob shelf", query="bob"),
            BookPreferredFormat(reader_id=1, book_id=10, scenario="read", format="EPUB"),
        ]
    )
    session.commit()


class TestPrivacyConsoleService:
    def setup_method(self):
        engine = create_engine("sqlite://")
        user_syncdb(engine)
        self.sessions = sessionmaker(bind=engine)
        with self.sessions.begin() as session:
            seed(session)

    def test_inventory_and_export_are_scoped_to_current_reader(self):
        with self.sessions() as session:
            inv = inventory(session, 1)
            counts = inv["counts"]
            assert counts["annotations"] == 1
            assert counts["reviews"] == 1
            assert counts["book_lists"] == 1
            assert counts["book_list_entries"] == 1
            assert counts["reading_state"] == 1
            assert counts["reading_duration"] == 1
            assert counts["koreader_positions"] == 1
            assert counts["smart_shelves"] == 1
            assert counts["format_preferences"] == 1
            exported = export_data(session, 1)
            assert exported["account"]["username"] == "alice"
            payload = json.dumps(exported, ensure_ascii=False)
            assert "Alice note" in payload and "Alice review" in payload
            assert "Bob note" not in payload and "Bob list" not in payload
            assert exported["data"]["annotations"][0]["content"] == "Alice note"
            assert exported["data"]["reviews"][0]["rating"] == 8
            assert exported["data"]["book_lists"][0]["book_ids"] == [10]
            subset = export_data(session, 1, ["reviews"])
            assert list(subset["data"]) == ["reviews"]

    def test_selective_delete_only_removes_selected_reader_domains(self):
        with self.sessions() as session:
            result = delete_domains(session, 1, ["annotations", "reviews", "book_lists"])
            assert result["err"] == "ok"
            assert result["deleted"]["annotations"] == 1  # note (related vote also removed)
            assert result["deleted"]["reviews"] == 1
            assert result["deleted"]["book_lists"] == 2  # entry + list
            assert session.query(Annotation).filter_by(reader_id=1).count() == 0
            assert session.query(AnnotationVote).filter_by(reader_id=1).count() == 0
            assert session.query(PersonalBookList).filter_by(reader_id=1).count() == 0
            assert session.query(Annotation).filter_by(reader_id=2).count() == 1
            assert session.query(PersonalBookList).filter_by(reader_id=2).count() == 1
            assert session.query(ReadingState).filter_by(reader_id=1).count() == 1

    def test_domain_validation(self):
        assert normalize_domains(None) == normalize_domains(list(normalize_domains(None)))
        try:
            normalize_domains(["unknown"])
        except PrivacyError as error:
            assert error.code == "params.domains.invalid"
        else:
            raise AssertionError("expected PrivacyError")
        try:
            normalize_domains([])
        except PrivacyError as error:
            assert error.code == "params.domains.empty"
        else:
            raise AssertionError("expected PrivacyError")


class TestPrivacyHTTP(AsyncHTTPTestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        engine = create_engine(f"sqlite:///{Path(temp, 'users.db').as_posix()}")
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        user_syncdb(engine)
        with self.sessions.begin() as session:
            seed(session)
        self.enterContext(patch.dict("webserver.handlers.base.CONF", {"installed": True, "INVITE_MODE": False}))
        super().setUp()

    def get_app(self):
        return Application(
            routes(),
            SessionMaker=self.sessions,
            legacy=SimpleNamespace(new_api=SimpleNamespace()),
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

    def test_privacy_endpoints_require_login_and_confirm_delete(self):
        assert self.call("/api/user/privacy", reader=None)["err"] == "user.need_login"
        inventory = self.call("/api/user/privacy")
        assert inventory["err"] == "ok"
        assert inventory["counts"]["smart_shelves"] == 1
        exported = self.call("/api/user/privacy/export?domains=reviews")
        assert exported["err"] == "ok"
        assert exported["data"]["reviews"][0]["comment"] == "Alice review"
        assert self.call("/api/user/privacy/delete", method="POST", data={"domains": ["reviews"]})["err"] == (
            "params.confirm"
        )
        deleted = self.call(
            "/api/user/privacy/delete",
            method="POST",
            data={"confirm": True, "domains": ["smart_shelves"]},
        )
        assert deleted["err"] == "ok"
        assert deleted["deleted"]["smart_shelves"] == 1
        assert self.call("/api/user/privacy")["counts"]["smart_shelves"] == 0
        assert self.call("/api/user/privacy", reader=2)["counts"]["smart_shelves"] == 1
