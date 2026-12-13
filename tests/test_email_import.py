import hashlib
import imaplib
import json
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application

from webserver.models import EmailImportMailbox, ScanFile
from webserver.services import AsyncService
from webserver.services import email_import as mail
from webserver.services.scan_runtime import file_signature, full_hash


PASSWORD = "test-app-password"
SETTINGS = {"enabled": True, "host": "imap.example.org", "port": 993, "username": "books", "password": PASSWORD}


def message(*attachments):
    email = EmailMessage()
    email["From"] = "Reader <reader@example.org>"
    email["Subject"] = "Books for review"
    email.set_content("See attachments.")
    for name, content in attachments:
        email.add_attachment(content, maintype="application", subtype="octet-stream", filename=name)
    return email.as_bytes()


class FakeIMAP:
    def __init__(self):
        self.messages = {}
        self.validity = b"1"
        self.fail_uid = None
        self.fetched = []

    def connect(self, host, port, *, ssl_context, timeout):
        assert (host, port) == ("imap.example.org", 993)
        assert ssl_context.check_hostname
        assert timeout > 0
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def login(self, username, password):
        assert username == '"books"'
        assert password == PASSWORD
        return "OK", [b"Logged in"]

    def select(self, name, *, readonly):
        assert name == "INBOX"
        assert readonly
        return "OK", [str(len(self.messages)).encode()]

    def response(self, name):
        assert name == "UIDVALIDITY"
        return name, [self.validity]

    def uid(self, command, *args):
        if command == "SEARCH":
            charset, field, uid_range, flags = args
            assert (charset, field, flags) == (None, "UID", "UNDELETED")
            start = int(uid_range.split(":")[0])
            # Some servers return '*' even when the start is greater than the last UID.
            found = [uid for uid in self.messages if uid >= start] or list(self.messages)[-1:]
            return "OK", [" ".join(map(str, found)).encode()]
        assert command == "FETCH"
        uid, query = int(args[0]), args[1]
        content = self.messages[uid]
        if query == "(RFC822.SIZE)":
            size = content if isinstance(content, int) else len(content)
            return "OK", [f"1 (UID {uid} RFC822.SIZE {size})".encode()]
        assert query == f"(BODY.PEEK[]<0.{mail.MAX_MESSAGE_BYTES}>)"
        self.fetched.append(uid)
        if uid == self.fail_uid:
            raise imaplib.IMAP4.abort(f"Connection closed while using {PASSWORD}")
        return "OK", [(b"1 (BODY[]<0>", content), b")"]


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'mail.sqlite'}")
    EmailImportMailbox.__table__.create(engine)
    ScanFile.__table__.create(engine)
    sessions = sessionmaker(bind=engine)
    outer = AsyncService()
    monkeypatch.setattr(outer, "session_maker", sessions)
    monkeypatch.setitem(mail.CONF, "PLUGIN_SECRET_KEY", "test-encryption-key")
    monkeypatch.setitem(mail.CONF, "settings_path", str(tmp_path))
    fake = FakeIMAP()
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", fake.connect)
    with sessions() as session:
        mail.EmailImportService.configure(session, SETTINGS)
    yield fake, sessions
    engine.dispose()


def test_pull_recovers_after_disconnect_and_deduplicates_forwarded_attachments(inbox, caplog):
    fake, sessions = inbox
    fake.messages = {
        1: message(("original.epub", b"first book"), ("cover.jpg", b"image")),
        2: message(("forwarded.epub", b"first book"), ("second.txt", b"second book")),
        3: mail.MAX_MESSAGE_BYTES + 1,
    }
    fake.fail_uid = 2
    mail.EmailImportService().pull()

    with sessions() as session:
        state = mail.EmailImportService.settings(session)
        assert state["error"] == "mailbox"
        assert state["last_pull_at"] is None
        assert PASSWORD not in str(state)
        assert PASSWORD not in str(session.get(EmailImportMailbox, mail.MAILBOX_ID).data)
        assert session.get(EmailImportMailbox, mail.MAILBOX_ID).data["uid"] == 1
        assert session.query(ScanFile).count() == 1
    assert PASSWORD not in caplog.text

    fake.fail_uid = None
    mail.EmailImportService().pull()
    mail.EmailImportService().pull()
    assert fake.fetched == [1, 2, 2]

    fake.validity = b"2"
    fake.messages = {1: message(("another-name.epub", b"first book"))}
    mail.EmailImportService().pull()
    assert fake.fetched == [1, 2, 2, 1]
    with sessions() as session:
        files = session.query(ScanFile).order_by(ScanFile.id).all()
        assert [row.status for row in files] == [ScanFile.EMAIL_PENDING, ScanFile.EMAIL_PENDING]
        assert [row.name for row in files] == ["original.epub", "second.txt"]
        assert files[0].data["email"]["sender"] == "Reader <reader@example.org>"
        assert files[0].data["email"]["size"] == len(b"first book")
        assert "credential" not in mail.EmailImportService.settings(session)
        assert mail.EmailImportService.settings(session)["error"] is None
        assert mail.EmailImportService.settings(session)["last_pull_at"]


def test_pull_limits_decoded_attachment_and_uses_safe_staging_path(inbox, monkeypatch, tmp_path):
    fake, sessions = inbox
    monkeypatch.setattr(mail, "MAX_ATTACHMENT_BYTES", 4)
    fake.messages = {1: message(("../escape.txt", b"book"), ("large.txt", b"12345"), ("fake.exe", b"1234"))}
    mail.EmailImportService().pull()
    with sessions() as session:
        row = session.query(ScanFile).one()
        assert row.path.startswith(str(tmp_path / ".mail-import"))
        assert "\\" not in row.name and "/" not in row.name
        assert row.hash == ScanFile.EMAIL_HASH_PREFIX + hashlib.sha256(b"book").hexdigest()


def test_pull_rolls_back_all_candidates_for_a_message_when_staging_fails(inbox, monkeypatch):
    fake, sessions = inbox
    fake.messages = {1: message(("first.txt", b"one"), ("second.txt", b"two"))}
    stage = mail._stage

    def fail_second(root, digest, name, extension, content):
        if name == "second.txt":
            raise OSError("simulated staging failure")
        return stage(root, digest, name, extension, content)

    with monkeypatch.context() as patcher:
        patcher.setattr(mail, "_stage", fail_second)
        mail.EmailImportService().pull()
    with sessions() as session:
        assert session.query(ScanFile).count() == 0
        assert mail.EmailImportService.settings(session)["error"] == "storage"
    mail.EmailImportService().pull()
    with sessions() as session:
        assert session.query(ScanFile).count() == 2
        assert mail.EmailImportService.settings(session)["error"] is None


def test_review_retries_existing_import_path_and_keeps_rejected_digest(inbox, monkeypatch):
    from webserver.services import scan

    fake, sessions = inbox
    fake.messages = {1: message(("approved.txt", b"book A"), ("declined.txt", b"book B"))}
    mail.EmailImportService().pull()
    with sessions() as session:
        approved, declined = [row.hash for row in session.query(ScanFile).order_by(ScanFile.id)]

    class Library:
        def __init__(self):
            self.books = {}

        def books_with_same_title(self, metadata):
            return [book_id for book_id, title in self.books.items() if title == metadata.title]

        def get_data_as_dict(self, ids):
            return [{"id": book_id, "authors": ["Reader"], "available_formats": ["TXT"]} for book_id in ids]

    library = Library()
    monkeypatch.setattr(AsyncService(), "db", library)
    service = scan.ScanService()
    monkeypatch.setattr(service, "_set_item_media_type", lambda *args: None)
    monkeypatch.setattr(scan.AutoFillService(), "auto_fill_all", lambda *args: None)
    monkeypatch.setattr(
        service,
        "_prepare_file",
        lambda path: {
            "hash": full_hash(path),
            "signature": file_signature(path),
            "metadata": SimpleNamespace(title="Approved", authors=["Reader"]),
            "analysis": SimpleNamespace(to_dict=dict, media_type="ebook"),
        },
    )

    def import_book_file(db, metadata, path, fmt):
        assert fmt == "txt"
        db.books[1] = metadata.title
        # The reader DB write survives a failed transaction in the separate queue DB.
        raise OSError("simulated post-write interruption")

    monkeypatch.setattr(scan, "import_book_file", import_book_file)
    assert service.review_email_attachment(approved, 1, True) == ScanFile.FAILED
    assert service.review_email_attachment(approved, 1, False) is None
    assert service.review_email_attachment(approved, 1, True) == ScanFile.EXIST
    assert service.review_email_attachment(approved, 1, True) is None
    assert service.review_email_attachment(declined, 1, False) == ScanFile.EMAIL_REJECTED

    fake.messages[2] = message(("resend-approved.txt", b"book A"), ("resend-declined.txt", b"book B"))
    mail.EmailImportService().pull()
    assert library.books == {1: "Approved"}
    with sessions() as session:
        files = session.query(ScanFile).order_by(ScanFile.id).all()
        assert [(row.status, row.book_id) for row in files] == [(ScanFile.EXIST, 1), (ScanFile.EMAIL_REJECTED, 0)]
        assert all(not Path(row.path).exists() for row in files)


def test_changing_server_requires_new_password(inbox):
    _, sessions = inbox
    with sessions() as session:
        changed = {**SETTINGS, "host": "different.example.org", "password": ""}
        with pytest.raises(mail.EmailImportError, match="password_required"):
            mail.EmailImportService.configure(session, changed)
        assert mail.EmailImportService.settings(session)["host"] == "imap.example.org"


class TestEmailImportAdminAccess(AsyncHTTPTestCase):
    def get_app(self):
        from webserver.handlers import scan as scan_handlers
        from webserver.handlers.base import BaseHandler

        def prepare(handler):
            handler.current_user = (
                SimpleNamespace(id=1, username="reader") if handler.request.headers.get("X-Test-Reader") else None
            )

        patcher = patch.object(BaseHandler, "prepare", prepare)
        patcher.start()
        self.addCleanup(patcher.stop)
        return Application(
            scan_handlers.routes(),
            SessionMaker=lambda: SimpleNamespace(close=lambda: None),
            legacy=SimpleNamespace(new_api=None),
            build_time=None,
            default_cover=None,
        )

    def test_guest_and_reader_cannot_configure_pull_or_review(self):
        operations = [("GET", "settings"), ("POST", "settings"), ("POST", "pull"), ("POST", "review")]
        for headers, expected in [({}, "user.need_login"), ({"X-Test-Reader": "1"}, "permission.not_admin")]:
            for method, endpoint in operations:
                response = self.fetch(
                    f"/api/admin/import/email/{endpoint}",
                    method=method,
                    headers=headers,
                    body="{}" if method == "POST" else None,
                )
                assert response.code == 200
                assert json.loads(response.body)["err"] == expected
