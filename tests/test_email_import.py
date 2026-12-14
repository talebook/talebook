import hashlib
import imaplib
import json
import threading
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
from webserver.services.async_service import SingletonType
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
    monkeypatch.setattr(AsyncService, "_local", threading.local())
    monkeypatch.setattr(outer, "session_maker", sessions)
    monkeypatch.setitem(mail.CONF, "PLUGIN_SECRET_KEY", "test-encryption-key")
    monkeypatch.setitem(mail.CONF, "settings_path", str(tmp_path))
    fake = FakeIMAP()
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", fake.connect)
    with sessions() as session:
        mail.EmailImportService.configure(session, SETTINGS)
    try:
        yield fake, sessions
    finally:
        outer.close_session()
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
        assert state["queue_revision"] == 1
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
        assert mail.EmailImportService.settings(session)["queue_revision"] == 2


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
        assert mail.EmailImportService.settings(session)["queue_revision"] == 0
    mail.EmailImportService().pull()
    with sessions() as session:
        assert session.query(ScanFile).count() == 2
        assert mail.EmailImportService.settings(session)["error"] is None
        assert mail.EmailImportService.settings(session)["queue_revision"] == 2


@pytest.mark.parametrize(
    ("first_writer", "attachment"),
    [
        ("batch", b"Mail version\n"),
        ("email", b"Mail version\n"),
        ("batch", b"Folder version\n"),
    ],
    ids=["batch-first-conflict", "mail-first-conflict", "matching-content"],
)
def test_batch_and_email_same_title_verify_stored_and_pending_bytes(
    inbox, tmp_path, tmp_path_factory, monkeypatch, first_writer, attachment
):
    from calibre.db.legacy import LibraryDatabase

    from webserver.models import Item
    from webserver.services import scan

    fake, sessions = inbox
    library_path = tmp_path_factory.mktemp("mb")
    library = LibraryDatabase(str(library_path))
    Item.__table__.create(sessions.kw["bind"])
    monkeypatch.setattr(AsyncService(), "db", library)
    monkeypatch.setattr(scan.AutoFillService, "auto_fill_all", lambda *args: None)
    service = scan.ScanService()
    service.setup(library, sessions)

    folder = tmp_path / "batch"
    folder.mkdir()
    source = folder / "Collision.txt"
    folder_bytes = b"Folder version\n"
    source.write_bytes(folder_bytes)
    fake.messages = {1: message((source.name, attachment))}
    mail.EmailImportService().pull()

    try:
        service._do_scan(str(folder))
        with sessions() as session:
            batch_row = session.query(ScanFile).filter_by(path=str(source)).one()
            email_row = session.query(ScanFile).filter_by(status=ScanFile.EMAIL_PENDING).one()
            assert batch_row.status == ScanFile.READY
            batch_hash, mail_hash = batch_row.hash, email_row.hash
            staging_file = Path(email_row.path)
        assert staging_file.read_bytes() == attachment

        if first_writer == "email":
            assert service.review_email_attachment(mail_hash, 1, True) == ScanFile.IMPORTED
            service._do_import([batch_hash], 1, import_mode=scan.IMPORT_MODE_MOVE)
        else:
            service._do_import([batch_hash], 1, import_mode=scan.IMPORT_MODE_MOVE)
            if attachment == folder_bytes:
                assert service.review_email_attachment(mail_hash, 1, True) == ScanFile.EXIST
            else:
                with pytest.raises(mail.EmailImportError, match="content_conflict"):
                    service.review_email_attachment(mail_hash, 1, True)

        (book_id,) = library.new_api.all_book_ids()
        assert library.new_api.format(book_id, "TXT") == (attachment if first_writer == "email" else folder_bytes)
        with sessions() as session:
            batch_row = session.query(ScanFile).filter_by(hash=batch_hash).one()
            email_row = session.query(ScanFile).filter_by(hash=mail_hash).one()
            if first_writer == "email":
                assert batch_row.status == ScanFile.EXIST
                assert source.read_bytes() == folder_bytes
                assert not staging_file.exists()
            elif attachment == folder_bytes:
                assert email_row.status == ScanFile.EXIST
                assert not staging_file.exists()
            else:
                assert email_row.status == ScanFile.FAILED
                assert email_row.data["email_error"] == "content_conflict"
                assert staging_file.read_bytes() == attachment
    finally:
        service.close_session()
        library.close()


@pytest.mark.parametrize("case", ["new_book", "missing_format", "existing_book"])
def test_review_recovers_renamed_book_after_service_restart(inbox, monkeypatch, tmp_path, case):
    from webserver.services import scan

    fake, sessions = inbox
    fake.messages = {1: message(("approved.txt", b"book A"), ("declined.txt", b"book B"))}
    mail.EmailImportService().pull()
    with sessions() as session:
        approved, declined = [row.hash for row in session.query(ScanFile).order_by(ScanFile.id)]

    class Library:
        def __init__(self, path):
            self.path = path
            self.new_api = self
            self.write_lock = threading.RLock()
            self.interrupt_before_format = False

        @property
        def books(self):
            return json.loads(self.path.read_text(encoding="utf-8"))

        def save(self, books):
            self.path.write_text(json.dumps(books), encoding="utf-8")

        def books_with_same_title(self, metadata):
            return [int(book_id) for book_id, book in self.books.items() if book["title"] == metadata.title]

        def get_data_as_dict(self, ids):
            return [
                {"id": book_id, "authors": ["Reader"], "available_formats": self.books[str(book_id)]["formats"]}
                for book_id in ids
            ]

        def search(self, query):
            location, key, present = query.split(":")
            assert (location, present) == ("identifiers", "true")
            return {int(book_id) for book_id, book in self.books.items() if key in book["identifiers"]}

        def field_for(self, field, book_id):
            return self.books[str(book_id)][field]

        def set_field(self, field, values):
            books = self.books
            for book_id, value in values.items():
                books[str(book_id)][field] = value
            self.save(books)

        def has_format(self, book_id, fmt):
            return fmt in self.field_for("formats", book_id)

        def format_hash(self, book_id, fmt):
            assert self.has_format(book_id, fmt)
            return hashlib.sha256(b"book A").hexdigest()

        def import_book(self, metadata, paths):
            books = self.books
            book_id = len(books) + 1
            books[str(book_id)] = {"title": metadata.title, "identifiers": metadata.identifiers, "formats": []}
            self.save(books)
            if self.interrupt_before_format:
                raise SystemExit("simulated service exit after creating the book but before writing the format")
            self.add_format(book_id, "TXT", paths[0], True)
            return book_id

        def add_format(self, book_id, fmt, path, index_is_id, replace=True):
            assert Path(path).read_bytes() == b"book A"
            formats = self.field_for("formats", book_id)
            assert fmt not in formats
            self.set_field("formats", {book_id: [*formats, fmt]})
            return True

    library = Library(tmp_path / "library.json")
    previous_identifiers = {"isbn": "9780140328721"} if case == "existing_book" else {}
    existing = {"1": {"title": "Approved", "identifiers": previous_identifiers, "formats": ["EPUB"]}}
    library.save(existing if case == "existing_book" else {})
    library.interrupt_before_format = case == "missing_format"
    monkeypatch.setattr(AsyncService(), "db", library)
    service = scan.ScanService()
    monkeypatch.setattr(scan.AutoFillService, "auto_fill_all", lambda *args: None)

    def prepare(self, path):
        identifiers = {}
        return {
            "hash": full_hash(path),
            "signature": file_signature(path),
            "metadata": SimpleNamespace(
                title="Approved", authors=["Reader"], identifiers=identifiers, set_identifier=identifiers.__setitem__
            ),
            "analysis": SimpleNamespace(to_dict=dict, media_type="ebook"),
        }

    def interrupt_after_format(*args):
        assert library.has_format(1, "TXT")
        raise OSError("simulated post-write interruption")

    monkeypatch.setattr(scan.ScanService, "_prepare_file", prepare)
    with monkeypatch.context() as fault:
        fault.setattr(scan.ScanService, "_set_item_media_type", interrupt_after_format)
        if case == "missing_format":
            with pytest.raises(SystemExit, match="simulated service exit"):
                service.review_email_attachment(approved, 1, True)
        else:
            assert service.review_email_attachment(approved, 1, True) == ScanFile.FAILED
            assert service.review_email_attachment(approved, 1, False) is None
    assert service.review_email_attachment(declined, 1, False) == ScanFile.EMAIL_REJECTED
    with sessions() as session:
        row = session.query(ScanFile).filter_by(hash=approved).one()
        assert row.status == (ScanFile.EMAIL_PENDING if case == "missing_format" else ScanFile.FAILED)
        assert row.book_id == 0 and Path(row.path).exists()
    assert library.has_format(1, "TXT") == (case != "missing_format")
    library.set_field("title", {1: "Renamed after interruption"})

    # Restart with fresh service singletons and connections to the same on-disk books and queue.
    queue_engine = sessions.kw["bind"]
    queue_engine.dispose()
    restarted_engine = create_engine(queue_engine.url)
    restarted_sessions = sessionmaker(bind=restarted_engine)
    try:
        with monkeypatch.context() as restart:
            restart.setattr(SingletonType, "_instances", {})
            restart.setattr(AsyncService, "_local", threading.local())
            restarted_library = Library(library.path)
            AsyncService().setup(restarted_library, restarted_sessions)
            restarted = scan.ScanService()
            restart.setattr(scan.AutoFillService, "auto_fill_all", lambda *args: None)
            restart.setattr(scan.ScanService, "_set_item_media_type", lambda *args: None)
            assert restarted is not service
            assert restarted.review_email_attachment(approved, 1, True) == ScanFile.IMPORTED
            assert restarted.review_email_attachment(approved, 1, True) is None
            assert list(restarted_library.books) == ["1"]
            assert restarted_library.field_for("title", 1) == "Renamed after interruption"
            assert restarted_library.has_format(1, "TXT")
            assert previous_identifiers.items() <= restarted_library.field_for("identifiers", 1).items()
    finally:
        restarted_engine.dispose()

    fake.messages[2] = message(("resend-approved.txt", b"book A"), ("resend-declined.txt", b"book B"))
    mail.EmailImportService().pull()
    with sessions() as session:
        files = session.query(ScanFile).order_by(ScanFile.id).all()
        assert [(row.status, row.book_id) for row in files] == [(ScanFile.IMPORTED, 1), (ScanFile.EMAIL_REJECTED, 0)]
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
