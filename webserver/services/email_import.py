"""Read-only IMAP ingestion into the administrator's import queue."""

import datetime
import hashlib
import imaplib
import logging
import os
import re
import ssl
import tempfile
import threading
from email import policy
from email.parser import BytesParser
from pathlib import Path

from sqlalchemy.exc import IntegrityError

from webserver import loader
from webserver.models import EmailImportMailbox, ScanFile
from webserver.services import AsyncService
from webserver.services.plugin_secrets import SecretCipher


CONF = loader.get_settings()
EMAIL_FORMATS = frozenset({"epub", "pdf", "mobi", "azw3", "txt"})
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_MESSAGE_BYTES = 40 * 1024 * 1024
PULL_INTERVAL_MS = 5 * 60 * 1000
PULL_BATCH = 20
MAILBOX_ID = 1


class EmailImportError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _ok(reply):
    status, data = reply
    if status != "OK":
        raise EmailImportError("mailbox")
    return data


def _header(value):
    return " ".join(str(value or "").split())[:300]


def _attachments(message):
    for part in message.walk():
        name = _header(part.get_filename()).replace("\\", "/").rsplit("/", 1)[-1]
        extension = Path(name).suffix.lower().lstrip(".")
        if part.is_multipart() or extension not in EMAIL_FORMATS:
            continue
        content = part.get_payload(decode=True)
        if content and len(content) <= MAX_ATTACHMENT_BYTES:
            yield name, extension, content


def _fetch_message(mailbox, uid):
    data = _ok(mailbox.uid("FETCH", str(uid), "(RFC822.SIZE)"))
    # A message can be expunged between SEARCH and FETCH.
    if data == [None]:
        return None
    headers = b" ".join(line for line in data if isinstance(line, bytes))
    match = re.search(rb"\bRFC822\.SIZE (\d+)", headers)
    if not match:
        raise EmailImportError("mailbox")
    size = int(match[1])
    if size > MAX_MESSAGE_BYTES or size == 0:
        return None
    data = _ok(mailbox.uid("FETCH", str(uid), "(BODY.PEEK[]<0.%d>)" % MAX_MESSAGE_BYTES))
    if data == [None]:
        return None
    bodies = [item[1] for item in data if isinstance(item, tuple)]
    if len(bodies) != 1 or len(bodies[0]) != size:
        raise EmailImportError("mailbox")
    return BytesParser(policy=policy.default).parsebytes(bodies[0])


def _safe_filename(name, extension):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).stem).strip(" .")
    stem = stem.encode("utf-8", errors="replace")[:160].decode("utf-8", errors="ignore").rstrip(" .")
    if stem.split(".")[0].upper() in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        stem = "_" + stem
    return f"{stem or 'attachment'}.{extension}"


def _stage(root, digest, name, extension, content):
    directory = root / digest
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / _safe_filename(name, extension)
    stream = tempfile.NamedTemporaryFile(dir=directory, prefix=".writing-", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _store_attachment(session, root, message, name, extension, content):
    digest = hashlib.sha256(content).hexdigest()
    identity = ScanFile.EMAIL_HASH_PREFIX + digest
    if session.query(ScanFile.id).filter_by(hash=identity).first():
        return False
    path = _stage(root, digest, name, extension, content)
    row = ScanFile(str(path), identity, 0)
    row.name = name
    row.title = Path(name).stem[:100]
    row.status = ScanFile.EMAIL_PENDING
    row.data = {
        "email": {
            "filename": name,
            "sender": _header(message.get("From")),
            "subject": _header(message.get("Subject")),
            "size": len(content),
        }
    }
    try:
        with session.begin_nested():
            session.add(row)
    except IntegrityError:
        if not session.query(ScanFile.id).filter_by(hash=identity).first():
            raise
        return False
    return True


class EmailImportService(AsyncService):
    _pull_lock = threading.Lock()

    @classmethod
    def settings(cls, session):
        row = session.get(EmailImportMailbox, MAILBOX_ID)
        data = row.data if row else {}
        return {
            "enabled": data.get("enabled", False),
            "host": data.get("host", ""),
            "port": data.get("port", 993),
            "username": data.get("username", ""),
            "has_password": bool(data.get("credential")),
            "last_pull_at": data.get("last_pull_at"),
            "queue_revision": data.get("queue_revision", 0),
            "error": data.get("error"),
            "pulling": cls._pull_lock.locked(),
        }

    @classmethod
    def configure(cls, session, values):
        if not cls._pull_lock.acquire(blocking=False):
            raise EmailImportError("busy")
        try:
            return cls._configure(session, values)
        finally:
            cls._pull_lock.release()

    @staticmethod
    def _configure(session, values):
        host = values.get("host", "")
        port = values.get("port", 993)
        username = values.get("username", "")
        password = values.get("password", "")
        enabled = values.get("enabled", False)
        if (
            not isinstance(host, str)
            or not re.fullmatch(r"[a-zA-Z0-9.:-]{1,253}", host)
            or type(port) is not int
            or not 1 <= port <= 65535
            or not isinstance(username, str)
            or not re.fullmatch(r"[ -~]{1,320}", username)
            or not username.strip()
            or not isinstance(password, str)
            or not re.fullmatch(r"[ -~]{0,1024}", password)
            or not isinstance(enabled, bool)
        ):
            raise EmailImportError("invalid_settings")
        mailbox = session.get(EmailImportMailbox, MAILBOX_ID)
        if mailbox is None:
            mailbox = EmailImportMailbox(id=MAILBOX_ID, data={})
            session.add(mailbox)
        account = {"host": host.lower(), "port": port, "username": username}
        same_account = all(mailbox.data.get(key) == value for key, value in account.items())
        data = dict(mailbox.data) if same_account else {"queue_revision": mailbox.data.get("queue_revision", 0)}
        if password:
            try:
                data["credential"] = SecretCipher(CONF).encrypt({"password": password})
            except Exception:
                raise EmailImportError("credential_store") from None
        if not data.get("credential"):
            raise EmailImportError("password_required")
        mailbox.data = {**data, **account, "enabled": enabled, "error": None}
        session.commit()

    def pull(self):
        if not self._pull_lock.acquire(blocking=False):
            return
        try:
            self.setup(AsyncService().db, AsyncService().session_maker)
            mailbox = self.session.get(EmailImportMailbox, MAILBOX_ID)
            if mailbox is None or not mailbox.data.get("enabled"):
                return
            try:
                self._pull(mailbox)
            except Exception as exc:
                self.session.rollback()
                mailbox = self.session.get(EmailImportMailbox, MAILBOX_ID)
                code = exc.code if isinstance(exc, EmailImportError) else "storage"
                mailbox.data = {**mailbox.data, "error": code}
                self.session.commit()
                logging.warning("Email import pull failed (%s)", code)
        finally:
            self.close_session()
            self._pull_lock.release()

    def _pull(self, mailbox):
        data = mailbox.data
        try:
            password = SecretCipher(CONF).decrypt(data["credential"])["password"]
        except Exception:
            raise EmailImportError("credential_store") from None
        # imaplib quotes the password. The username needs its own quoted string.
        username = '"' + data["username"].replace("\\", "\\\\").replace('"', '\\"') + '"'
        try:
            with imaplib.IMAP4_SSL(data["host"], data["port"], ssl_context=ssl.create_default_context(), timeout=15) as client:
                client.debug = 0
                _ok(client.login(username, password))
                _ok(client.select("INBOX", readonly=True))
                self._read_messages(mailbox, client)
        except (imaplib.IMAP4.error, OSError, UnicodeError) as exc:
            # Filesystem errors are handled at the staging call, before reaching this boundary.
            raise EmailImportError("mailbox") from exc
        mailbox.data = {
            **mailbox.data,
            "last_pull_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "error": None,
        }
        self.session.commit()

    def _read_messages(self, mailbox, client):
        _, validity = client.response("UIDVALIDITY")
        if not validity or not validity[0] or not validity[0].isdigit():
            raise EmailImportError("mailbox")
        epoch = int(validity[0])
        after = mailbox.data.get("uid", 0) if mailbox.data.get("uidvalidity") == epoch else 0
        data = _ok(client.uid("SEARCH", None, "UID", f"{after + 1}:*", "UNDELETED"))
        uids = sorted({int(uid) for uid in (data[0] or b"").split() if int(uid) > after})
        for uid in uids[:PULL_BATCH]:
            message = _fetch_message(client, uid)
            try:
                inserted = self._store_message(message) if message is not None else 0
            except OSError:
                raise EmailImportError("storage") from None
            mailbox.data = {
                **mailbox.data,
                "uidvalidity": epoch,
                "uid": uid,
                "queue_revision": mailbox.data.get("queue_revision", 0) + inserted,
            }
            self.session.commit()

    def _store_message(self, message):
        # Establish the outer SQLite transaction before per-row SAVEPOINTs.
        connection = self.session.connection()
        if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN")
        root = Path(CONF["settings_path"]).resolve() / ".mail-import"
        return sum(
            _store_attachment(self.session, root, message, name, extension, content)
            for name, extension, content in _attachments(message)
        )
