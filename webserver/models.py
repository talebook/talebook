#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import hashlib
import json
import logging
import os
import secrets
import time

import bcrypt
from social_sqlalchemy.storage import JSONType, SQLAlchemyMixin
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.mutable import Mutable
from sqlalchemy.orm import declarative_base, object_session, relationship

from webserver.constants import BOOK_TYPE_EBOOK, MEDIA_TYPE_UNKNOWN
from webserver.i18n import _


BOOK_LIST_NAME_MAX_LENGTH = 100
READ_STATE_UNREAD = 0
READ_STATE_READING = 1
READ_STATE_FINISHED = 2
READER_IDENTITY_FIELDS = ("username", "email")


def is_duplicate_key_error(error):
    if not isinstance(error, IntegrityError):
        return False
    details = error.orig.args
    # PyMySQL reports ER_DUP_ENTRY. SQLite reports the failed UNIQUE columns.
    return bool(details) and (details[0] == 1062 or str(details[0]).startswith("UNIQUE constraint failed: "))


def mksalt():
    import random
    import string

    # for python3, just use: crypt.mksalt(crypt.METHOD_SHA512)
    saltchars = string.ascii_letters + string.digits + "./"
    salt = []
    for c in range(32):
        idx = int(random.random() * 10000) % len(saltchars)
        salt.append(saltchars[idx])
    return "".join(salt)


Base = declarative_base()


def bind_session(session):
    def _session(self):
        return session

    def _save_instance(cls, instance):
        # Tornado 同一线程内多个并发请求共享 scoped session：请求 A 结束时 on_finish
        # 调用 remove()，会把请求 B 在 initialize 中已捕获的 session 从注册表摘除。
        # 此后 B 查询出的对象仍属于旧 session，若再用注册表里的新 session add，
        # 会抛 "Object is already attached to session"（issue #782）。
        # 因此优先用对象自身所属的 session 保存。
        db = object_session(instance) or session
        db.add(instance)
        try:
            db.commit()
        except Exception:
            # 回滚以免 session（可能是长生命周期的注册表 session）滞留在失败事务中
            db.rollback()
            raise
        return instance

    Base._session = classmethod(_session)
    SQLAlchemyMixin._session = classmethod(_session)
    SQLAlchemyMixin._save_instance = classmethod(_save_instance)
    logging.info("Bind modles._session()")


def to_dict(self):
    return {c.name: getattr(self, c.name, None) for c in self.__table__.columns}


Base.to_dict = to_dict


class MutableDict(Mutable, dict):
    @classmethod
    def coerce(cls, key, value):
        "Convert plain dictionaries to MutableDict."
        if isinstance(value, MutableDict):
            return value
        if isinstance(value, dict):
            return MutableDict(value)
        return Mutable.coerce(key, value)

    def __setitem__(self, key, value):
        "Detect dictionary set events and emit change events."
        dict.__setitem__(self, key, value)
        self.changed()

    def __delitem__(self, key):
        "Detect dictionary del events and emit change events."
        dict.__delitem__(self, key)
        self.changed()

    def __getitem__(self, key):
        if not dict.__contains__(self, key):
            return ""
        return dict.__getitem__(self, key)


class PersonalBookList(Base):
    __tablename__ = "personal_book_lists"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(BOOK_LIST_NAME_MAX_LENGTH), nullable=False)
    share_token = Column(String(64), unique=True)


class PersonalBookListEntry(Base):
    __tablename__ = "personal_book_list_entries"

    list_id = Column(Integer, ForeignKey("personal_book_lists.id", ondelete="CASCADE"), primary_key=True)
    book_id = Column(Integer, primary_key=True)


class Reader(Base, SQLAlchemyMixin):
    # 权限位
    SPECIAL = 0b00000001  # 未开启说明是默认权限
    LOGIN = 0b00000010  # 登录
    VIEW = 0b00000100  # 浏览
    READ = 0b00001000  # 阅读
    UPLOAD = 0b00010000  # 上传
    DOWNLOAD = 0b00100000  # 下载

    OVERSIZE_SHRINK_RATE = 0.8
    SQLITE_MAX_LENGTH = 32 * 1024.0

    RE_USERNAME = r"[a-z][a-z0-9_]*"
    RE_PASSWORD = r'[-a-zA-Z0-9!@#$%^&*()_+=[\]{};\':",./<>?\|]*'

    __tablename__ = "readers"
    __table_args__ = tuple(Index(f"uq_readers_{field}", field, unique=True) for field in READER_IDENTITY_FIELDS)

    id = Column(Integer, primary_key=True)
    username = Column(String(200))
    password = Column(String(200), default="")
    salt = Column(String(200))
    name = Column(String(100))
    email = Column(String(200))
    avatar = Column(String(200))
    admin = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
    permission = Column(String(100), default="")
    allow_review = Column(Boolean, default=True, nullable=False)
    create_time = Column(DateTime)
    update_time = Column(DateTime)
    access_time = Column(DateTime)
    session_version = Column(Integer, default=0, nullable=False)
    extra = Column(MutableDict.as_mutable(JSONType), default={})

    @staticmethod
    def is_valid_email(email):
        local, separator, domain = email.partition("@")
        if not local or not separator or not domain or "@" in domain or any(char.isspace() for char in email):
            return False
        labels = domain.split(".")
        return len(labels) >= 2 and all(labels)

    @classmethod
    def identity_conflict(cls, session, *, username=None, email=None, exclude_id=None):
        query = session.query(cls.id)
        if exclude_id is not None:
            query = query.filter(cls.id != exclude_id)
        for field, value in (("username", username), ("email", email)):
            if value is not None and query.filter(getattr(cls, field) == value).first() is not None:
                return field
        return None

    def __str__(self):
        return "<id=%d, username=%s, email=%s>" % (self.id, self.username, self.email)

    def shrink_column_extra(self):
        # check whether the length of `extra` column is out of limit 32KB
        text = json.dumps(self.extra)
        if not text or len(text) == 0:
            return
        shrink = min(self.OVERSIZE_SHRINK_RATE, self.SQLITE_MAX_LENGTH / len(text))
        if len(text) > self.SQLITE_MAX_LENGTH:
            for k, v in self.extra.items():
                if k.endswith("_history") and isinstance(v, list):
                    new_length = int(len(v) * shrink)
                    self.extra[k] = v[:new_length]

    def save(self):
        self.shrink_column_extra()
        return super().save()

    def init_default_user(self):
        class DefaultUserInfo:
            extra_data = {"username": _("默认用户")}
            provider = "qq"
            uid = 123456789

        self.init(DefaultUserInfo())

    def init(self, social_user, *, set_username=True):
        if set_username:
            self.username = self.get_social_username(social_user)
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()
        self.access_time = datetime.datetime.now()
        self.extra = {"kindle_email": ""}
        self.init_avatar(social_user)

    def reset_password(self):
        # 96 bits of entropy; preserve the existing 16-character password length.
        p = secrets.token_urlsafe(12)
        self.set_secure_password(p)
        self.invalidate_sessions()
        return p

    def get_secure_password(self, raw_password):
        if self.salt == "__bcrypt__":
            # 使用bcrypt验证
            if bcrypt.checkpw(raw_password.encode("UTF-8"), self.password.encode("UTF-8")):
                # 验证成功，返回self.password以保持向后兼容性
                return self.password
            else:
                # 验证失败，返回一个不会匹配的值
                return ""
        else:
            # 使用原有的SHA256+salt方法
            p1 = hashlib.sha256(raw_password.encode("UTF-8")).hexdigest()
            p2 = hashlib.sha256((self.salt + p1).encode("UTF-8")).hexdigest()
            return p2

    def set_secure_password(self, raw_password):
        # 使用bcrypt哈希密码
        self.salt = "__bcrypt__"
        hashed = bcrypt.hashpw(raw_password.encode("UTF-8"), bcrypt.gensalt())
        self.password = hashed.decode("UTF-8")

    def invalidate_sessions(self):
        self.session_version = int(self.session_version or 0) + 1

    def migrate_password(self, raw_password):
        """
        检查并迁移密码从 SHA256 到 bcrypt
        如果密码使用的是旧的 SHA256 哈希，则迁移到 bcrypt
        :param raw_password: 原始密码
        :return: bool - 是否进行了迁移
        """
        if self.salt == "__bcrypt__":
            return False

        # 验证旧密码是否正确
        if self.get_secure_password(raw_password) != self.password:
            return False

        # 迁移到 bcrypt
        self.set_secure_password(raw_password)
        return True

    def init_avatar(self, social_user):
        anyone = "http://tva1.sinaimg.cn/default/images/default_avatar_male_50.gif"
        url = social_user.extra_data.get("profile_image_url", anyone)
        self.avatar = url.replace("http://q.qlogo.cn", "//q.qlogo.cn")

        if social_user.provider == "github":
            self.avatar = "https://avatars.githubusercontent.com/u/%s" % social_user.extra_data["id"]

    def public_extra(self):
        return {k: v for k, v in (self.extra or {}).items() if k != "email_activation"}

    def editable_extra(self):
        # Serialize pending account edits so a stale profile cannot restore a superseded code.
        if not self.active:
            session = object_session(self)
            if session.get_bind().dialect.name == "sqlite":
                session.query(Reader).filter_by(id=self.id).update({"active": Reader.active}, synchronize_session=False)
            session.refresh(self, ["extra", "active", "email"], with_for_update=True)
        if self.extra is None:
            self.extra = {}
        return self.extra

    def activation_digest(self, code):
        return hashlib.sha256(f"{self.id}\0{self.email}\0{code}".encode()).hexdigest()

    def issue_activation_code(self):
        extra = self.editable_extra()
        if self.active:
            return None
        code = secrets.token_hex(32)
        extra["email_activation"] = {"digest": self.activation_digest(code), "expires_at": int(time.time()) + 86400}
        self.shrink_column_extra()
        return code

    @classmethod
    def activate(cls, session, username, code):
        user = session.query(cls).filter_by(username=username, active=False).first()
        if not user or not user.email:
            return False
        token = (user.extra or {}).get("email_activation")
        if not isinstance(token, dict) or not isinstance(token.get("expires_at"), int) or token["expires_at"] <= time.time():
            return False
        digest = token.get("digest")
        if not isinstance(digest, str) or not secrets.compare_digest(digest.encode(), user.activation_digest(code).encode()):
            return False
        # Invalid guesses never acquire a write lock. Recheck after any concurrent resend.
        email = user.email
        extra = user.editable_extra()
        if user.active or user.email != email or extra.get("email_activation") != token or token["expires_at"] <= time.time():
            return False
        del extra["email_activation"]
        user.active = True
        return True

    def get_social_username(self, si):
        for k in ["username", "login"]:
            if k in si.extra_data:
                return si.extra_data[k]
        return "%s_%s" % (si.provider, si.uid)

    def check_and_update(self, social_user):
        name = self.get_social_username(social_user)
        session = object_session(self)
        if self.username != name and not self.identity_conflict(session, username=name, exclude_id=self.id):
            self.username = name
            try:
                session.flush()
            except IntegrityError as error:
                if not is_duplicate_key_error(error):
                    raise
                session.rollback()

    def set_permission(self, operations):
        ALL = "delprsuv"
        if not isinstance(operations, str):
            raise "bug"
        # 确保permission不是None，初始化为空字符串
        v = list(self.permission or "")
        for p in operations:
            if p.lower() not in ALL:
                continue
            r = p.upper() if p.islower() else p.lower()
            try:
                v.remove(r)
            except:
                pass
            v.append(p)
        self.permission = "".join(sorted(v))

    def has_permission(self, operation, default=True):
        if operation.lower() in self.permission:
            return True
        if operation.upper() in self.permission:
            return False
        return default

    def can_delete(self):
        return self.has_permission("d")

    def can_edit(self):
        return self.has_permission("e")

    def can_login(self):
        return self.has_permission("l")

    def can_push(self):
        return self.has_permission("p")

    def can_read(self):
        return self.has_permission("r")

    def can_save(self):
        return self.has_permission("s")

    def can_upload(self):
        return self.has_permission("u")

    def can_view(self):
        return self.has_permission("v")

    def is_active(self):
        return self.active

    def is_admin(self):
        return self.admin


class Message(Base, SQLAlchemyMixin):
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True)
    title = Column(String(200))
    status = Column(String(100))
    unread = Column(Boolean, default=True)
    create_time = Column(DateTime)
    update_time = Column(DateTime)
    data = Column(MutableDict.as_mutable(JSONType), default={})

    reader_id = Column(Integer, ForeignKey("readers.id"))
    reader = relationship(Reader, backref="messages")

    def __init__(self, user_id, status, msg):
        super(Message, self).__init__()
        self.reader_id = user_id
        self.status = status
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()
        self.data = {"message": msg}


class Item(Base, SQLAlchemyMixin):
    __tablename__ = "items"

    book_id = Column(Integer, default=0, primary_key=True)
    count_guest = Column(Integer, default=0, nullable=False)
    count_visit = Column(Integer, default=0, nullable=False)
    count_download = Column(Integer, default=0, nullable=False)
    website = Column(String(255), default="", nullable=False)

    collector_id = Column(Integer, ForeignKey("readers.id"))
    collector = relationship(Reader, backref="items")
    scope = Column(String(50), default="public", nullable=False)
    book_type = Column(String(20), default="ebook", nullable=False)
    media_type = Column(String(20), default="unknown", nullable=False)
    media_type_locked = Column(Boolean, default=False, nullable=False)
    create_time = Column(DateTime)
    src_path = Column(String(4096), default="", nullable=False)

    def __init__(self):
        super(Item, self).__init__()
        self.count_guest = 0
        self.count_visit = 0
        self.count_download = 0
        self.collector_id = 1
        self.scope = "public"
        self.book_type = BOOK_TYPE_EBOOK
        self.media_type = MEDIA_TYPE_UNKNOWN
        self.media_type_locked = False
        self.src_path = ""


class BookVersionMember(Base):
    __tablename__ = "book_version_members"

    # Calibre owns book IDs and may restore or switch libraries independently.
    book_uuid = Column(String(36), primary_key=True)
    book_id = Column(Integer, nullable=False)
    work_id = Column(String(32), nullable=False, index=True)
    version_type = Column(String(16), nullable=False)


class BookAlias(Base, SQLAlchemyMixin):
    """Talebook-owned alternate titles for a Calibre book."""

    __tablename__ = "book_aliases"
    __table_args__ = (UniqueConstraint("book_id", "normalized_name", name="uq_book_alias_name"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, index=True)
    name = Column(String(500), nullable=False)
    normalized_name = Column(String(500), nullable=False, index=True)


class AuthorAlias(Base, SQLAlchemyMixin):
    """One alternate author spelling mapped to a canonical display name."""

    __tablename__ = "author_aliases"

    normalized_name = Column(String(500), primary_key=True)
    name = Column(String(500), nullable=False)
    canonical_name = Column(String(500), nullable=False)
    canonical_normalized_name = Column(String(500), nullable=False, index=True)


class EmailImportMailbox(Base, SQLAlchemyMixin):
    __tablename__ = "email_import_mailbox"

    id = Column(Integer, primary_key=True)
    data = Column(MutableDict.as_mutable(JSONType), nullable=False)


class ScanFile(Base, SQLAlchemyMixin):
    __tablename__ = "scanfiles"
    __table_args__ = (
        Index("ix_scanfiles_path", "path", mysql_length=191),
        Index("ix_scanfiles_book_id", "book_id"),
        Index("ix_scanfiles_scan_id_status", "scan_id", "status"),
        Index("ix_scanfiles_import_id_status", "import_id", "status"),
        Index("ix_scanfiles_status_id", "status", "id"),
    )
    id = Column(Integer, primary_key=True)
    scan_id = Column(Integer, default=0)
    import_id = Column(Integer, default=0)

    name = Column(String(512))
    path = Column(String(1024))
    hash = Column(String(512), unique=True)
    status = Column(String(24))

    title = Column(String(100))
    author = Column(String(100))
    publisher = Column(String(100))
    tags = Column(String(100))

    create_time = Column(DateTime)
    update_time = Column(DateTime)
    book_id = Column(Integer, default=0)
    data = Column(MutableDict.as_mutable(JSONType), default={})

    # STATUS
    NEW = "new"
    DROP = "drop"
    READY = "ready"
    QUEUED = "queued"
    IMPORTING = "importing"
    EXIST = "exist"
    IMPORTED = "imported"
    INDEXED = "indexed"
    DELETE_FAILED = "delete_failed"
    DOWNLOADING = "downloading"
    FAILED = "failed"
    EMAIL_PENDING = "email_pending"
    EMAIL_REJECTED = "email_rejected"
    EMAIL_HASH_PREFIX = "email:sha256:"

    def __init__(self, path, hash_value, scan_id):
        super(ScanFile, self).__init__()
        self.name = os.path.basename(path)
        self.path = path
        self.hash = hash_value
        self.scan_id = scan_id
        self.status = self.NEW
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()


class OpdsSource(Base, SQLAlchemyMixin):
    """OPDS 源配置表 - 用于保存用户配置的 OPDS 服务器信息"""

    __tablename__ = "opds_sources"
    id = Column(Integer, primary_key=True)

    # 源名称，用户自定义
    name = Column(String(200), nullable=False)

    # OPDS 目录 URL (完整的 URL，如 http://example.com:8080/opds)
    url = Column(String(1000), nullable=False)

    # 描述信息
    description = Column(String(500), nullable=True)

    # 是否启用
    active = Column(Boolean, default=True)

    # 创建和更新时间
    create_time = Column(DateTime)
    update_time = Column(DateTime)

    # 额外数据（如认证信息等）
    data = Column(MutableDict.as_mutable(JSONType), default={})

    def __init__(self, name, url, description=""):
        super(OpdsSource, self).__init__()
        self.name = name
        self.url = url
        self.description = description
        self.active = True
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()
        self.data = {}


class Device(Base, SQLAlchemyMixin):
    """用户阅读设备"""

    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    name = Column(String(64), nullable=False, default="")
    device_type = Column(String(32), nullable=False, default="duokan")
    ip = Column(String(128), default="")
    port = Column(Integer, default=12121)
    schema = Column(String(8), default="http")
    mailbox = Column(String(256), default="")
    create_time = Column(DateTime, default=datetime.datetime.now)
    update_time = Column(DateTime, default=datetime.datetime.now)

    reader = relationship(Reader, backref="devices")

    def __init__(
        self,
        reader_id,
        name,
        device_type="duokan",
        ip="",
        port=12121,
        schema="http",
        mailbox="",
    ):
        super(Device, self).__init__()
        self.reader_id = reader_id
        self.name = name
        self.device_type = device_type
        self.ip = ip
        self.port = port
        self.schema = schema
        self.mailbox = mailbox
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()

    def to_dict(self):
        return {
            "name": self.name,
            "type": self.device_type,
            "ip": self.ip,
            "port": self.port,
            "schema": self.schema,
            "mailbox": self.mailbox,
        }


class ReadingState(Base, SQLAlchemyMixin):
    __tablename__ = "reading_state"

    book_id = Column(Integer, primary_key=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), primary_key=True)
    favorite = Column(Integer, default=0)
    favorite_date = Column(DateTime)
    wants = Column(Integer, default=0)
    wants_date = Column(DateTime)
    read_state = Column(Integer, default=0, nullable=False)
    read_date = Column(DateTime)
    online_read = Column(Integer, default=0)
    download = Column(Integer, default=0)
    progress = Column(MutableDict.as_mutable(JSONType), default={})
    progress_update_time = Column(DateTime)

    reader = relationship(Reader, backref="reading_states")

    def __init__(self, book_id, reader_id):
        super(ReadingState, self).__init__()
        self.book_id = book_id
        self.reader_id = reader_id
        self.favorite = 0
        self.wants = 0
        self.read_state = 0

    def set_favorite(self, favorite_status):
        self.favorite = 1 if favorite_status else 0
        self.favorite_date = datetime.datetime.now()

    def is_favorite(self):
        return self.favorite == 1

    def set_wants(self, wants_status):
        self.wants = 1 if wants_status else 0
        self.wants_date = datetime.datetime.now()

    def is_wants(self):
        return self.wants == 1

    def set_read_state(self, read_state):
        if read_state in [0, 1, 2]:
            self.read_state = read_state
            self.read_date = datetime.datetime.now()

    def get_read_state(self):
        return self.read_state

    def set_online_read(self, online_read_status):
        self.online_read = 1 if online_read_status else 0

    def set_download(self, download_status):
        self.download = 1 if download_status else 0

    def set_progress(self, progress):
        self.progress = progress or {}
        now = datetime.datetime.now()
        # The version includes this timestamp, so identical writes still advance it.
        if self.progress_update_time is not None and now <= self.progress_update_time:
            now = self.progress_update_time + datetime.timedelta(microseconds=1)
        self.progress_update_time = now

    def get_progress(self):
        return self.progress or {}


class ProgressIdentity(Base):
    __tablename__ = "reading_progress_identity"

    id = Column(Integer, primary_key=True)
    value = Column(String(32), nullable=False)


class ProgressReceipt(Base):
    __tablename__ = "reading_progress_receipts"
    __table_args__ = (Index("ix_progress_receipt_position", "instance_id", "account_id", "book_id", "progress_version"),)

    instance_id = Column(String(64), primary_key=True)
    account_id = Column(String(64), primary_key=True)
    write_id = Column(String(36), primary_key=True)
    book_id = Column(Integer, nullable=False)
    payload_hash = Column(String(64), nullable=False)
    progress_version = Column(String(64))
    # Only position-changing receipts establish the provenance of a CFI.
    file_version = Column(String(71))


class Annotation(Base, SQLAlchemyMixin):
    """Talebook's authoritative annotation content."""

    __tablename__ = "annotations"
    __table_args__ = (UniqueConstraint("reader_id", "book_id", "client_id", name="uq_annotation_client_id"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    book_id = Column(Integer, nullable=False, index=True)
    client_id = Column(String(64), nullable=True)
    annotation_type = Column(String(32), nullable=False, index=True)
    is_private = Column(Boolean, default=True, nullable=False, index=True)
    cfi = Column(Text, nullable=True)
    # 真实选区；cfi 表示评论归属的位置（文字评论为所在段落，跨段时为最后一段）。
    range_cfi = Column(Text, nullable=True)
    chapter = Column(String(500), default="")
    quote_text = Column(Text, default="")
    content = Column(Text, default="")
    color = Column(String(32), default="")
    author_name = Column(String(255), default="")
    # 回复：root_id 为所属主评论，reply_to_id 为回复对象（空表示直接回复主评论），
    # thread_id 为所属第一层回复（由服务端根据 reply_to_id 推出）。顶层记录三者都为空。
    root_id = Column(Integer, nullable=True, index=True)
    reply_to_id = Column(Integer, nullable=True)
    thread_id = Column(Integer, nullable=True, index=True)
    # 书评扩展字段：rating 非空即表示该行是书评，仅书评接口读写。
    rating = Column(Integer, nullable=True)
    review_status = Column(String(16), nullable=True)
    review_prev_status = Column(String(16), nullable=True)
    deleted_at = Column(DateTime, nullable=True)
    user_modified_at = Column(DateTime, nullable=True)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    reader = relationship(Reader, backref="annotations")
    sources = relationship(
        "AnnotationSource",
        back_populates="annotation",
        cascade="all, delete-orphan",
        order_by="AnnotationSource.id",
    )

    def to_api_dict(self):
        return {
            "id": self.id,
            "book_id": self.book_id,
            "client_id": self.client_id,
            "annotation_type": self.annotation_type,
            "is_private": self.is_private,
            "cfi": self.cfi,
            "range_cfi": self.range_cfi,
            "chapter": self.chapter or "",
            "quote_text": self.quote_text or "",
            "content": self.content or "",
            "color": self.color or "",
            "author_name": self.author_name or "",
            "root_id": self.root_id,
            "reply_to_id": self.reply_to_id,
            "thread_id": self.thread_id,
            "user_modified_at": self.user_modified_at.isoformat() if self.user_modified_at else None,
            "created_at": self.create_time.isoformat() if self.create_time else None,
            "updated_at": self.update_time.isoformat() if self.update_time else None,
            "sources": [source.to_api_dict() for source in self.sources],
        }


class AnnotationVote(Base, SQLAlchemyMixin):
    """读者对一条公开评论或回复的赞（1）或踩（-1），每人每条一票。"""

    __tablename__ = "annotation_votes"
    __table_args__ = (UniqueConstraint("annotation_id", "reader_id", name="uq_annotation_vote_reader"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    annotation_id = Column(Integer, ForeignKey("annotations.id", ondelete="CASCADE"), nullable=False, index=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    value = Column(Integer, nullable=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class AnnotationSource(Base, SQLAlchemyMixin):
    """An external replica and sync state for an authoritative annotation."""

    __tablename__ = "annotation_sources"
    __table_args__ = (
        UniqueConstraint(
            "annotation_id",
            "source_name",
            "source_connection_id",
            name="uq_annotation_source_connection",
        ),
        UniqueConstraint(
            "source_name",
            "source_connection_id",
            "source_annotation_id",
            name="uq_annotation_source_identity",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    annotation_id = Column(Integer, ForeignKey("annotations.id", ondelete="CASCADE"), nullable=False, index=True)
    source_name = Column(String(64), nullable=False, index=True)
    source_connection_id = Column(String(128), default="", nullable=False, index=True)
    source_annotation_id = Column(String(255), nullable=True)
    source_run_id = Column(String(128), nullable=True, index=True)
    source_position = Column(Text, nullable=True)
    source_raw_hash = Column(String(128), nullable=True)
    source_updated_at = Column(DateTime, nullable=True)
    source_sync_status = Column(String(16), default="synced", nullable=False, index=True)
    source_synced_at = Column(DateTime, nullable=True)
    source_sync_error = Column(Text, nullable=True)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    annotation = relationship(Annotation, back_populates="sources")

    def to_api_dict(self):
        return {
            "id": self.id,
            "source_name": self.source_name,
            "source_connection_id": self.source_connection_id,
            "source_annotation_id": self.source_annotation_id,
            "source_run_id": self.source_run_id,
            "source_position": self.source_position,
            "source_raw_hash": self.source_raw_hash,
            "source_updated_at": self.source_updated_at.isoformat() if self.source_updated_at else None,
            "source_sync_status": self.source_sync_status,
            "source_synced_at": self.source_synced_at.isoformat() if self.source_synced_at else None,
            "source_sync_error": self.source_sync_error,
        }


class KoboToken(Base, SQLAlchemyMixin):
    """每个读者唯一的 Kobo 同步凭证，用于设备 URL 认证。"""

    __tablename__ = "kobo_tokens"

    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), primary_key=True)
    token = Column(String(64), unique=True, nullable=False, index=True)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class KoboDevice(Base, SQLAlchemyMixin):
    """Kobo 设备记录：设备通过带同步凭证的请求登记；device_id 只作为数据分区键，不单独用于认证。"""

    __tablename__ = "kobo_devices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id = Column(String(128), unique=True, nullable=False, index=True)
    model = Column(String(128), default="", nullable=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    last_seen_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class KoboSyncedBook(Base, SQLAlchemyMixin):
    """按读者与设备记录已经推送给某台 Kobo 的书籍快照，用于增量同步与移除。"""

    __tablename__ = "kobo_synced_books"
    __table_args__ = (UniqueConstraint("reader_id", "device_key", "book_id", name="uq_kobo_synced_book"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    device_key = Column(String(128), default="", nullable=False, index=True)
    book_id = Column(Integer, nullable=False, index=True)
    book_uuid = Column(String(64), default="", nullable=False)
    title = Column(String(500), default="", nullable=False)
    last_modified = Column(DateTime)
    state_sent_time = Column(DateTime)
    sent_time = Column(DateTime)
    removed_at = Column(DateTime)
    dismissed = Column(Boolean, default=False, nullable=False)


class KoboReadingState(Base, SQLAlchemyMixin):
    """设备上报或同步给设备的 Kobo ReadingState 原始结构，与本站阅读状态互补。"""

    __tablename__ = "kobo_reading_state"

    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), primary_key=True)
    book_id = Column(Integer, primary_key=True)
    state = Column(MutableDict.as_mutable(JSONType), default={})
    update_time = Column(DateTime)


class BookSourceModel(Base, SQLAlchemyMixin):
    """网络书源（Legado 书源 JSON）。"""

    __tablename__ = "book_sources"

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False, index=True)
    url = Column(
        String(767), nullable=False, index=True
    )  # bookSourceUrl，导入时按此 upsert；767×4=3068 ≤ MySQL utf8mb4 索引上限 3072 字节
    group = Column(String(200), default="", index=True)
    source_type = Column(Integer, default=0)
    enabled = Column(Boolean, default=True, index=True)
    weight = Column(Integer, default=0)
    comment = Column(String(500), default="")
    last_check_time = Column(DateTime)
    last_check_ok = Column(Boolean, default=True)
    check_status = Column(String(20), default="")  # 体检状态：ok/failed/pending/unknown，空=未体检
    check_message = Column(String(500), default="")  # 体检说明
    check_tags = Column(JSONType, default=list)  # 体检标签列表
    create_time = Column(DateTime)
    update_time = Column(DateTime)
    raw = Column(MutableDict.as_mutable(JSONType), default={})  # 完整 Legado JSON

    def __init__(self, raw=None):
        super(BookSourceModel, self).__init__()
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()
        self.enabled = True
        self.weight = 0
        self.raw = raw or {}
        if raw:
            self.apply_raw(raw)

    def apply_raw(self, raw):
        """从 Legado JSON 同步索引字段。"""
        self.raw = raw
        self.name = (raw.get("bookSourceName") or "").strip() or self.name or ""
        self.url = (raw.get("bookSourceUrl") or "").strip() or self.url or ""
        self.group = (raw.get("bookSourceGroup") or "").strip()
        try:
            self.source_type = int(raw.get("bookSourceType") or 0)
        except (ValueError, TypeError):
            self.source_type = 0
        try:
            self.weight = int(raw.get("weight") or 0)
        except (ValueError, TypeError):
            self.weight = 0
        comment = raw.get("bookSourceComment") or ""
        self.comment = comment[:500] if comment else ""
        self.update_time = datetime.datetime.now()

    def to_summary_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "group": self.group or "",
            "source_type": self.source_type,
            "enabled": bool(self.enabled),
            "weight": self.weight,
            "comment": self.comment or "",
            "last_check_ok": bool(self.last_check_ok),
            "check_status": self.check_status or ("ok" if self.last_check_ok else "failed"),
            "check_message": self.check_message or "",
            "check_tags": self.check_tags if isinstance(self.check_tags, list) else [],
            "create_time": self.create_time.strftime("%Y-%m-%d %H:%M:%S") if self.create_time else None,
            "update_time": self.update_time.strftime("%Y-%m-%d %H:%M:%S") if self.update_time else None,
        }


class OnlineBookMeta(Base, SQLAlchemyMixin):
    """保存到本地的网络书的来源与连载状态。"""

    __tablename__ = "online_book_meta"

    # STATUS
    SERIAL = "serial"
    FINISHED = "finished"
    UNKNOWN = "unknown"

    book_id = Column(Integer, primary_key=True)  # calibre book id
    source_url = Column(String(1000), default="")
    origin_book_url = Column(String(1000), default="")
    serialize_status = Column(String(20), default="unknown", nullable=False)
    status_manual = Column(Boolean, default=False)
    last_chapter = Column(String(300), default="")
    create_time = Column(DateTime)
    update_time = Column(DateTime)
    data = Column(MutableDict.as_mutable(JSONType), default={})

    def __init__(self, book_id, source_url="", origin_book_url=""):
        super(OnlineBookMeta, self).__init__()
        self.book_id = book_id
        self.source_url = source_url
        self.origin_book_url = origin_book_url
        self.serialize_status = self.UNKNOWN
        self.status_manual = False
        self.last_chapter = ""
        self.create_time = datetime.datetime.now()
        self.update_time = datetime.datetime.now()
        self.data = {}

    def to_dict(self):
        return {
            "book_id": self.book_id,
            "source_url": self.source_url or "",
            "origin_book_url": self.origin_book_url or "",
            "serialize_status": self.serialize_status or self.UNKNOWN,
            "status_manual": bool(self.status_manual),
            "last_chapter": self.last_chapter or "",
        }


class StudioDraftFields:
    revision = Column(Integer, nullable=False, default=0)
    draft = Column(JSONType(impl=Text().with_variant(LONGTEXT(), "mysql", "mariadb")))
    latest_job_id = Column(Integer, nullable=False)
    title = Column(String(512), nullable=False)


class AudiobookStudio(StudioDraftFields, Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_studios"
    book_id = Column(Integer, primary_key=True, autoincrement=False)


class AudiobookStudioProject(StudioDraftFields, Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_studio_projects"
    project_key = Column(String(32), primary_key=True)
    book_id = Column(Integer, nullable=False, index=True)


def studio_project_query(session, book_id, project_key=None):
    if project_key:
        return session.query(AudiobookStudioProject).filter_by(book_id=int(book_id), project_key=project_key)
    return session.query(AudiobookStudio).filter_by(book_id=int(book_id))


class AudiobookEdition(Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_editions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, index=True)
    status = Column(String(32), default="draft", nullable=False, index=True)
    engine = Column(String(32), default="edgetts", nullable=False)
    config = Column(MutableDict.as_mutable(JSONType), default={})
    source_fingerprint = Column(String(64), default="")
    script_path = Column(String(1024), default="")
    manifest_path = Column(String(1024), default="")
    chapter_count = Column(Integer, default=0)
    completed_count = Column(Integer, default=0)
    duration_ms = Column(BigInteger, default=0)
    size_bytes = Column(BigInteger, default=0)
    created_by = Column(Integer, ForeignKey("readers.id"), nullable=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    published_at = Column(DateTime)


class AudiobookChapter(Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_chapters"
    __table_args__ = (UniqueConstraint("edition_id", "number", name="uq_audiobook_chapter_number"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    edition_id = Column(Integer, ForeignKey("audiobook_editions.id"), nullable=False, index=True)
    source_key = Column(String(1024), default="")
    number = Column(Integer, nullable=False)
    title = Column(String(512), default="")
    audio_path = Column(String(1024), default="")
    timeline_path = Column(String(1024), default="")
    duration_ms = Column(BigInteger, default=0)
    size_bytes = Column(BigInteger, default=0)
    content_hash = Column(String(64), default="")
    episode_guid = Column(String(128), default="")
    first_published_at = Column(DateTime)


class AudiobookJob(Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, index=True)
    edition_id = Column(Integer, ForeignKey("audiobook_editions.id"), nullable=False, index=True)
    creator_id = Column(Integer, ForeignKey("readers.id"), nullable=False, index=True)
    mode = Column(String(24), default="quick", nullable=False)
    status = Column(String(32), default="queued", nullable=False, index=True)
    phase = Column(String(32), default="QUEUED")
    priority = Column(Integer, default=0, nullable=False)
    config = Column(MutableDict.as_mutable(JSONType), default={})
    chapter_selection = Column(String(1024), default="")
    config_hash = Column(String(64), default="", index=True)
    progress = Column(Float, default=0.0)
    lease_owner = Column(String(128), default="")
    lease_until = Column(DateTime)
    last_event_seq = Column(BigInteger, default=-1, nullable=False)
    cancel_requested = Column(Boolean, default=False)
    cancel_requested_at = Column(DateTime)
    attempts = Column(Integer, default=0)
    error_code = Column(String(128), default="")
    error_message = Column(Text, default="")
    log_path = Column(String(1024), default="")
    data = Column(MutableDict.as_mutable(JSONType), default={})
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)


class AudiobookProgress(Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_progress"
    __table_args__ = (UniqueConstraint("reader_id", "edition_id", name="uq_audiobook_progress_reader_edition"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False, index=True)
    edition_id = Column(Integer, ForeignKey("audiobook_editions.id"), nullable=False, index=True)
    chapter_id = Column(Integer, ForeignKey("audiobook_chapters.id"))
    position_ms = Column(BigInteger, default=0)
    segment_id = Column(String(64), default="")
    listened_ms = Column(BigInteger, default=0)
    is_finished = Column(Boolean, default=False)
    version = Column(Integer, default=1)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class AudiobookBookmark(Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_bookmarks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False, index=True)
    edition_id = Column(Integer, ForeignKey("audiobook_editions.id"), nullable=False, index=True)
    chapter_id = Column(Integer, ForeignKey("audiobook_chapters.id"), nullable=False)
    position_ms = Column(BigInteger, default=0)
    segment_id = Column(String(64), default="")
    note = Column(String(1000), default="")
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "reader_id": self.reader_id,
            "edition_id": self.edition_id,
            "chapter_id": self.chapter_id,
            "position_ms": self.position_ms,
            "segment_id": self.segment_id or "",
            "note": self.note or "",
            "create_time": self.create_time.isoformat() if self.create_time else None,
        }


class AudiobookPlaybackSession(Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_playback_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    uuid = Column(String(64), unique=True, nullable=False, index=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False, index=True)
    edition_id = Column(Integer, ForeignKey("audiobook_editions.id"), nullable=False, index=True)
    source = Column(String(32), default="web")
    device_id = Column(String(128), default="")
    ip = Column(String(128), default="")
    user_agent = Column(String(1000), default="")
    started_at = Column(DateTime, default=datetime.datetime.now, nullable=False)
    ended_at = Column(DateTime)
    current_ms = Column(BigInteger, default=0)
    listened_ms = Column(BigInteger, default=0)
    completed = Column(Boolean, default=False)


class PodcastSubscription(Base, SQLAlchemyMixin):
    __tablename__ = "podcast_subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    token_hint = Column(String(16), default="")
    active = Column(Boolean, default=True, nullable=False)
    hidden_books = Column(MutableDict.as_mutable(JSONType), default={})
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    last_access_at = Column(DateTime)
    revoked_at = Column(DateTime)
    frozen_at = Column(DateTime)
    frozen_reason = Column(String(500), default="")


class PodcastAccessLog(Base, SQLAlchemyMixin):
    __tablename__ = "podcast_access_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    subscription_id = Column(Integer, ForeignKey("podcast_subscriptions.id"), nullable=False, index=True)
    book_id = Column(Integer, index=True)
    edition_id = Column(Integer)
    chapter_id = Column(Integer)
    kind = Column(String(32), nullable=False)
    method = Column(String(12), default="GET")
    status = Column(Integer, default=200)
    range_start = Column(BigInteger)
    range_end = Column(BigInteger)
    bytes_sent = Column(BigInteger, default=0)
    ip = Column(String(128), default="")
    user_agent = Column(String(1000), default="")
    protected = Column(Boolean, default=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False, index=True)


class AudiobookDailyStat(Base, SQLAlchemyMixin):
    __tablename__ = "audiobook_daily_stats"

    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(Date, nullable=False, index=True)
    scope = Column(String(32), nullable=False)
    reader_id = Column(Integer)
    book_id = Column(Integer)
    chapter_id = Column(Integer)
    source = Column(String(32), nullable=False)
    listened_ms = Column(BigInteger, default=0)
    sessions = Column(Integer, default=0)
    starts = Column(Integer, default=0)
    completes = Column(Integer, default=0)
    requests = Column(Integer, default=0)
    bytes_sent = Column(BigInteger, default=0)


class InstalledTheme(Base, SQLAlchemyMixin):
    """已安装的主题。"""

    __tablename__ = "installed_themes"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False, index=True)
    version = Column(String(20), default="")
    author = Column(String(100), default="")
    description = Column(String(500), default="")
    active = Column(Boolean, default=False)
    installed_at = Column(DateTime)
    data = Column(MutableDict.as_mutable(JSONType), default={})

    def __init__(self, name, version="", author="", description=""):
        super(InstalledTheme, self).__init__()
        self.name = name
        self.version = version
        self.author = author
        self.description = description
        self.active = False
        self.installed_at = datetime.datetime.now()
        self.data = {}

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "author": self.author,
            "description": self.description,
            "active": bool(self.active),
            "installed_at": self.installed_at.strftime("%Y-%m-%d %H:%M:%S") if self.installed_at else None,
            "components": self.data.get("components", {}),
        }


class PluginDefinition(Base, SQLAlchemyMixin):
    """Versioned, validated plugin manifest stored independently from installation state."""

    __tablename__ = "plugin_definitions"
    __table_args__ = (UniqueConstraint("plugin_key", "version", name="uq_plugin_definition_key_version"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    plugin_key = Column(String(200), nullable=False, index=True)
    version = Column(String(64), nullable=False)
    protocol_version = Column(String(64), nullable=False)
    name = Column(String(200), nullable=False)
    runtime_kind = Column(String(32), nullable=False)
    categories = Column(JSONType, default=list, nullable=False)
    capabilities = Column(JSONType, default=list, nullable=False)
    actions = Column(JSONType, default=list, nullable=False)
    auth_schema = Column(MutableDict.as_mutable(JSONType), default={})
    config_schema = Column(MutableDict.as_mutable(JSONType), default={})
    permissions = Column(JSONType, default=list, nullable=False)
    data_policy = Column(MutableDict.as_mutable(JSONType), default={})
    compatibility = Column(MutableDict.as_mutable(JSONType), default={})
    homepage = Column(String(1000), default="")
    license = Column(String(100), default="")
    manifest = Column(MutableDict.as_mutable(JSONType), default={})
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def to_public_dict(self):
        value = {
            "id": self.id,
            "plugin_key": self.plugin_key,
            "version": self.version,
            "protocol_version": self.protocol_version,
            "name": self.name,
            "runtime_kind": self.runtime_kind,
            "categories": list(self.categories or []),
            "capabilities": list(self.capabilities or []),
            "actions": list(self.actions or []),
            "auth_schema": dict(self.auth_schema or {}),
            "config_schema": dict(self.config_schema or {}),
            "permissions": list(self.permissions or []),
            "data_policy": dict(self.data_policy or {}),
            "compatibility": dict(self.compatibility or {}),
            "homepage": self.homepage or "",
            "license": self.license or "",
        }
        manifest = dict(self.manifest or {})
        value["description"] = manifest.get("description", "")
        value["ui"] = dict(manifest.get("ui") or {})
        value["connection_owners"] = list(manifest.get("connection_owners") or [])
        return value


class PluginInstallation(Base, SQLAlchemyMixin):
    """The single instance-wide installation reused by every capability tab."""

    __tablename__ = "plugin_installations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    plugin_key = Column(String(200), unique=True, nullable=False, index=True)
    definition_id = Column(Integer, ForeignKey("plugin_definitions.id"), nullable=False, index=True)
    version = Column(String(64), nullable=False)
    enabled = Column(Boolean, default=True, nullable=False, index=True)
    scope = Column(String(32), default="instance", nullable=False)
    config = Column(MutableDict.as_mutable(JSONType), default={})
    installed_from = Column(String(1000), default="builtin")
    checksum = Column(String(128), default="")
    status = Column(String(32), default="active", nullable=False, index=True)
    installed_by = Column(Integer, ForeignKey("readers.id"), nullable=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def to_public_dict(self, definition=None):
        data = {
            "id": self.id,
            "plugin_key": self.plugin_key,
            "version": self.version,
            "enabled": bool(self.enabled),
            "scope": self.scope,
            "config": dict(self.config or {}),
            "installed_from": self.installed_from,
            "checksum": self.checksum,
            "status": self.status,
        }
        if definition is not None:
            data["definition"] = definition.to_public_dict()
        return data


class PluginSecret(Base, SQLAlchemyMixin):
    """Encrypted connection credential. Public serialization deliberately omits ciphertext."""

    __tablename__ = "plugin_secrets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_type = Column(String(32), nullable=False, index=True)
    owner_id = Column(Integer, nullable=False, index=True)
    kind = Column(String(64), default="credentials", nullable=False)
    ciphertext = Column(Text, nullable=False)
    key_id = Column(String(64), nullable=False)
    version = Column(Integer, default=1, nullable=False)
    mask_hint = Column(String(32), default="")
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    last_rotated_at = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def to_public_dict(self):
        return {
            "configured": bool(self.ciphertext),
            "kind": self.kind,
            "mask": "••••" + (self.mask_hint or ""),
            "version": self.version,
            "last_rotated_at": self.last_rotated_at.isoformat() if self.last_rotated_at else None,
        }


class PluginConnection(Base, SQLAlchemyMixin):
    """Instance- or user-owned plugin connection, cursor and persistent execution lease."""

    __tablename__ = "plugin_connections"
    __table_args__ = (
        UniqueConstraint("installation_id", "owner_type", "owner_id", "role", name="uq_plugin_connection_owner_role"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    installation_id = Column(Integer, ForeignKey("plugin_installations.id"), nullable=False, index=True)
    owner_type = Column(String(32), nullable=False, index=True)
    owner_id = Column(Integer, nullable=False, index=True)
    # 查询键。name 是展示文案，可随时改、可 i18n，绝不能拿来定位连接。
    role = Column(String(64), default="default", nullable=False, index=True)
    name = Column(String(200), default="default", nullable=False)
    secret_id = Column(Integer, ForeignKey("plugin_secrets.id"), index=True)
    config = Column(MutableDict.as_mutable(JSONType), default={})
    scopes = Column(JSONType, default=list, nullable=False)
    schedule = Column(String(128), default="")
    cursor = Column(MutableDict.as_mutable(JSONType), default={})
    health = Column(String(32), default="unknown", nullable=False, index=True)
    health_message = Column(String(500), default="")
    enabled = Column(Boolean, default=True, nullable=False, index=True)
    lease_token = Column(String(64), default="", index=True)
    lease_until = Column(DateTime)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def to_public_dict(self, secret=None):
        return {
            "id": self.id,
            "installation_id": self.installation_id,
            "owner_type": self.owner_type,
            "owner_id": self.owner_id,
            "role": self.role or "default",
            "name": self.name,
            "config": dict(self.config or {}),
            "scopes": list(self.scopes or []),
            "schedule": self.schedule or "",
            "cursor": dict(self.cursor or {}),
            "health": self.health,
            "health_message": self.health_message or "",
            "enabled": bool(self.enabled),
            "secret": secret.to_public_dict() if secret else {"configured": False, "mask": ""},
        }


class PluginRun(Base, SQLAlchemyMixin):
    """Durable state machine record for every test, preview, run, retry and rollback."""

    __tablename__ = "plugin_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    connection_id = Column(Integer, ForeignKey("plugin_connections.id"), nullable=False, index=True)
    parent_run_id = Column(Integer, ForeignKey("plugin_runs.id"), index=True)
    action = Column(String(32), nullable=False, index=True)
    trigger = Column(String(32), default="manual", nullable=False)
    status = Column(String(32), default="queued", nullable=False, index=True)
    requested_by = Column(Integer, ForeignKey("readers.id"), nullable=False)
    counts = Column(MutableDict.as_mutable(JSONType), default={})
    cursor_before = Column(MutableDict.as_mutable(JSONType), default={})
    cursor_after = Column(MutableDict.as_mutable(JSONType), default={})
    # Private, retryable input (for example an uploaded export). Deliberately
    # omitted from to_public_dict so personal data cannot leak via run APIs.
    input_data = Column(MutableDict.as_mutable(JSONType), default={})
    error_code = Column(String(128), default="")
    error_message = Column(String(1000), default="")
    attempt = Column(Integer, default=0, nullable=False)
    duration_ms = Column(BigInteger, default=0, nullable=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False, index=True)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)

    def to_public_dict(self):
        cursor_after = dict(self.cursor_after or {})
        if self.trigger == "capability" and self.action == "write":
            cursor_after.pop("backup_path", None)
        return {
            "id": self.id,
            "connection_id": self.connection_id,
            "parent_run_id": self.parent_run_id,
            "action": self.action,
            "trigger": self.trigger,
            "status": self.status,
            "requested_by": self.requested_by,
            "counts": dict(self.counts or {}),
            "cursor_before": dict(self.cursor_before or {}),
            "cursor_after": cursor_after,
            "error_code": self.error_code or "",
            "error_message": self.error_message or "",
            "attempt": self.attempt,
            "duration_ms": self.duration_ms,
            "created_at": self.create_time.isoformat() if self.create_time else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }


class PluginRunItem(Base, SQLAlchemyMixin):
    __tablename__ = "plugin_run_items"
    __table_args__ = (UniqueConstraint("run_id", "external_id", name="uq_plugin_run_item_external"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Integer, ForeignKey("plugin_runs.id"), nullable=False, index=True)
    external_id = Column(String(500), nullable=False)
    entity_type = Column(String(64), nullable=False, index=True)
    status = Column(String(32), nullable=False, index=True)
    operation = Column(String(32), default="")
    error_code = Column(String(128), default="")
    error_message = Column(String(1000), default="")
    payload_hash = Column(String(64), default="")
    data = Column(MutableDict.as_mutable(JSONType), default={})
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def to_public_dict(self, include_data=False):
        value = {
            "id": self.id,
            "run_id": self.run_id,
            "external_id": self.external_id,
            "entity_type": self.entity_type,
            "status": self.status,
            "operation": self.operation or "",
            "error_code": self.error_code or "",
            "error_message": self.error_message or "",
            "payload_hash": self.payload_hash or "",
        }
        if include_data:
            value["data"] = dict(self.data or {})
        return value


class PluginEntityMatch(Base, SQLAlchemyMixin):
    __tablename__ = "plugin_entity_matches"
    __table_args__ = (UniqueConstraint("connection_id", "source_type", "external_id", name="uq_plugin_entity_match_source"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    connection_id = Column(Integer, ForeignKey("plugin_connections.id"), nullable=False, index=True)
    source_type = Column(String(64), nullable=False)
    external_id = Column(String(500), nullable=False)
    book_id = Column(Integer, nullable=False, index=True)
    method = Column(String(32), nullable=False)
    confidence = Column(Float, default=0.0, nullable=False)
    status = Column(String(32), default="candidate", nullable=False)
    confirmed_by = Column(Integer, ForeignKey("readers.id"))
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class PluginSourceRecord(Base, SQLAlchemyMixin):
    __tablename__ = "plugin_source_records"
    __table_args__ = (
        UniqueConstraint("connection_id", "entity_type", "external_id", name="uq_plugin_source_record_identity"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    connection_id = Column(Integer, ForeignKey("plugin_connections.id"), nullable=False, index=True)
    source = Column(String(200), nullable=False, index=True)
    external_id = Column(String(500), nullable=False)
    entity_type = Column(String(64), nullable=False, index=True)
    entity_id = Column(String(500), default="")
    run_id = Column(Integer, ForeignKey("plugin_runs.id"), nullable=False, index=True)
    raw_hash = Column(String(64), nullable=False)
    remote_updated_at = Column(DateTime)
    local_modified = Column(Boolean, default=False, nullable=False)
    status = Column(String(32), default="active", nullable=False, index=True)
    data = Column(MutableDict.as_mutable(JSONType), default={})
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    rolled_back_at = Column(DateTime)


class PluginPermission(Base, SQLAlchemyMixin):
    __tablename__ = "plugin_permissions"
    __table_args__ = (UniqueConstraint("installation_id", "permission", "scope", name="uq_plugin_permission_install_scope"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    installation_id = Column(Integer, ForeignKey("plugin_installations.id"), nullable=False, index=True)
    permission = Column(String(200), nullable=False)
    scope = Column(String(200), default="instance", nullable=False)
    approved_by = Column(Integer, ForeignKey("readers.id"), nullable=False)
    approved_at = Column(DateTime, default=datetime.datetime.now, nullable=False)
    revoked_at = Column(DateTime)


class BookShare(Base, SQLAlchemyMixin):
    """管理员创建的匿名分享链接，每本书至多一条。取消为 status=0，删除为物理删除。"""

    __tablename__ = "book_shares"

    STATUS_ACTIVE = 1
    STATUS_CANCELLED = 0

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, unique=True)
    token = Column(String(64), nullable=False, unique=True)
    password = Column(String(32), nullable=False, default="")
    grant_nonce = Column(String(32), nullable=False, default="")
    allow_read = Column(Boolean, nullable=False, default=True)
    allow_download = Column(Boolean, nullable=False, default=False)
    expire_time = Column(DateTime, nullable=True)
    max_views = Column(Integer, nullable=False, default=0)
    view_count = Column(Integer, nullable=False, default=0)
    status = Column(Integer, nullable=False, default=STATUS_ACTIVE)
    creator_id = Column(Integer, ForeignKey("readers.id"), nullable=False)
    create_time = Column(DateTime, nullable=False)
    update_time = Column(DateTime, nullable=False)

    __table_args__ = (Index("ix_book_shares_status", "status", "update_time"),)

    def __init__(
        self,
        book_id,
        token,
        creator_id,
        password="",
        allow_read=True,
        allow_download=False,
        expire_time=None,
        max_views=0,
    ):
        super(BookShare, self).__init__()
        self.book_id = book_id
        self.token = token
        self.creator_id = creator_id
        self.password = password or ""
        self.grant_nonce = secrets.token_hex(16)
        self.allow_read = allow_read
        self.allow_download = allow_download
        self.expire_time = expire_time
        self.max_views = max_views or 0
        self.view_count = 0
        self.status = self.STATUS_ACTIVE
        now = datetime.datetime.now()
        self.create_time = now
        self.update_time = now

    def is_expired(self, now=None):
        return self.expire_time is not None and self.expire_time <= (now or datetime.datetime.now())

    def is_exhausted(self):
        return self.max_views > 0 and self.view_count >= self.max_views

    def is_valid(self, now=None):
        return self.status == self.STATUS_ACTIVE and not self.is_expired(now) and not self.is_exhausted()

    def allows_grants(self, now=None):
        return self.status == self.STATUS_ACTIVE and not self.is_expired(now)


class BookBottle(Base, SQLAlchemyMixin):
    """管理员为某本书维护的短留言，可被选中写入 EPUB 读者附页。"""

    __tablename__ = "book_bottles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, index=True)
    message = Column(Text, nullable=False, default="")
    nickname = Column(String(100), nullable=False, default="")
    address = Column(String(200), nullable=False, default="")
    created_by = Column(Integer, ForeignKey("readers.id"), nullable=True)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def to_api_dict(self):
        return {
            "id": self.id,
            "book_id": self.book_id,
            "message": self.message or "",
            "nickname": self.nickname or "",
            "address": self.address or "",
            "created_by": self.created_by,
            "created_at": self.create_time.isoformat() if self.create_time else None,
            "updated_at": self.update_time.isoformat() if self.update_time else None,
        }


class AnnotationMergeRun(Base, SQLAlchemyMixin):
    """一次把批注/短留言合并进 EPUB 派生书的任务记录与审计主表。"""

    __tablename__ = "annotation_merge_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, index=True)
    output_book_id = Column(Integer, nullable=True, index=True)
    requested_by = Column(Integer, ForeignKey("readers.id"), nullable=True)
    status = Column(String(32), default="queued", nullable=False, index=True)
    scope = Column(String(16), default="self", nullable=False)
    mode = Column(String(16), default="overwrite", nullable=False)
    write_profiles = Column(Boolean, default=True, nullable=False)
    bottle_mode = Column(String(16), default="keep", nullable=False)
    params = Column(MutableDict.as_mutable(JSONType), default={})
    stats = Column(MutableDict.as_mutable(JSONType), default={})
    report = Column(MutableDict.as_mutable(JSONType), default={})
    progress_stage = Column(String(32), default="queued", nullable=False)
    progress_percent = Column(Integer, default=0, nullable=False)
    error_code = Column(String(128), default="")
    error_message = Column(Text, default="")
    source_sha256 = Column(String(64), default="")
    output_sha256 = Column(String(64), default="")
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False, index=True)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)
    cancelled_at = Column(DateTime)
    rolled_back_at = Column(DateTime)

    def to_api_dict(self, include_report=True, include_params=False):
        value = {
            "id": self.id,
            "book_id": self.book_id,
            "output_book_id": self.output_book_id,
            "requested_by": self.requested_by,
            "status": self.status,
            "scope": self.scope,
            "mode": self.mode,
            "write_profiles": bool(self.write_profiles),
            "bottle_mode": self.bottle_mode,
            "stats": dict(self.stats or {}),
            "progress": {
                "stage": self.progress_stage or self.status,
                "percent": int(self.progress_percent or 0),
            },
            "error_code": self.error_code or "",
            "error_message": self.error_message or "",
            "source_sha256": self.source_sha256 or "",
            "output_sha256": self.output_sha256 or "",
            "created_at": self.create_time.isoformat() if self.create_time else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "cancelled_at": self.cancelled_at.isoformat() if self.cancelled_at else None,
            "rolled_back_at": self.rolled_back_at.isoformat() if self.rolled_back_at else None,
            "can_cancel": self.status in ("queued", "running"),
            "can_rollback": self.status in ("succeeded", "failed") and bool(self.output_book_id),
        }
        if include_report:
            value["report"] = dict(self.report or {})
        if include_params:
            value["params"] = dict(self.params or {})
        return value


class AnnotationMergeEvent(Base, SQLAlchemyMixin):
    """合并任务审计日志：创建、进度、成功、失败、取消、回滚。"""

    __tablename__ = "annotation_merge_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Integer, ForeignKey("annotation_merge_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    book_id = Column(Integer, nullable=False, index=True)
    event = Column(String(32), nullable=False)
    actor_id = Column(Integer, ForeignKey("readers.id"), nullable=True)
    message = Column(String(500), default="")
    data = Column(MutableDict.as_mutable(JSONType), default={})
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def to_api_dict(self):
        return {
            "id": self.id,
            "run_id": self.run_id,
            "book_id": self.book_id,
            "event": self.event,
            "actor_id": self.actor_id,
            "message": self.message or "",
            "data": dict(self.data or {}),
            "created_at": self.create_time.isoformat() if self.create_time else None,
        }


class ReadingDurationEntry(Base, SQLAlchemyMixin):
    """按站点自然日记录读者在书籍上的有效阅读时长，用于幂等上报与统计。"""

    __tablename__ = "reading_duration_entries"
    __table_args__ = (
        Index("ix_reading_duration_reader_day", "reader_id", "day"),
        Index("ix_reading_duration_reader_book", "reader_id", "book_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    book_id = Column(Integer, nullable=False, index=True)
    format = Column(String(16), default="epub", nullable=False)
    day = Column(Date, nullable=False, index=True)
    seconds = Column(Integer, default=0, nullable=False)
    fingerprint = Column(String(64), nullable=False, unique=True, index=True)
    source = Column(String(32), default="koreader", nullable=False)
    seq = Column(String(128), nullable=True)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class KoreaderNoteTombstone(Base, SQLAlchemyMixin):
    """KOReader 批注删除墓碑，保证删除在重启与多端之间可同步。"""

    __tablename__ = "koreader_note_tombstones"
    __table_args__ = (UniqueConstraint("reader_id", "book_id", "format", "note_id", name="uq_koreader_tombstone_note"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    book_id = Column(Integer, nullable=False, index=True)
    format = Column(String(16), default="epub", nullable=False)
    note_id = Column(String(128), nullable=False)
    deleted_at = Column(BigInteger, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class KoreaderPosition(Base, SQLAlchemyMixin):
    """KOReader 按书与格式保存的最新阅读位置，保留 xpointer 供设备恢复。"""

    __tablename__ = "koreader_positions"

    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), primary_key=True)
    book_id = Column(Integer, primary_key=True)
    format = Column(String(16), primary_key=True)
    xpointer = Column(Text, nullable=True)
    percent = Column(Float, nullable=True)
    client_updated_at = Column(BigInteger, nullable=True)
    device_id = Column(String(128), default="")
    device_name = Column(String(128), default="")
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)

    def format_dict(self):
        return {
            "xpointer": self.xpointer,
            "percent": self.percent,
            "client_updated_at": self.client_updated_at,
            "device_id": self.device_id or "",
            "device_name": self.device_name or "",
        }


class McpToken(Base, SQLAlchemyMixin):
    """Account-bound bearer credential for the MCP tool interface."""

    __tablename__ = "mcp_tokens"

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), default="", nullable=False)
    kind = Column(String(16), default="session", nullable=False)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    token_prefix = Column(String(16), default="", nullable=False)
    expires_at = Column(DateTime)
    revoked_at = Column(DateTime)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    last_used_at = Column(DateTime)


class DownloadQuotaUsage(Base, SQLAlchemyMixin):
    """Per-reader successful download count for one site natural day."""

    __tablename__ = "download_quota_usage"
    __table_args__ = (UniqueConstraint("reader_id", "day", name="uq_download_quota_usage_reader_day"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False, index=True)
    day = Column(Date, nullable=False, index=True)
    used = Column(Integer, default=0, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class DownloadQuotaCharge(Base, SQLAlchemyMixin):
    """Window record that makes resume/segment/retry downloads count only once."""

    __tablename__ = "download_quota_charges"
    __table_args__ = (UniqueConstraint("reader_id", "book_id", "book_format", name="uq_download_quota_charge_key"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id"), nullable=False, index=True)
    book_id = Column(Integer, nullable=False, index=True)
    book_format = Column(String(32), nullable=False)
    charged_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    pending = Column(Integer, default=1, nullable=False)
    committed = Column(Boolean, default=False, nullable=False)


class GuestDownloadQuotaUsage(Base, SQLAlchemyMixin):
    """Per-IP successful guest download count for one site natural day."""

    __tablename__ = "guest_download_quota_usage"
    __table_args__ = (UniqueConstraint("ip", "day", name="uq_guest_download_quota_usage_ip_day"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ip = Column(String(64), nullable=False, index=True)
    day = Column(Date, nullable=False, index=True)
    used = Column(Integer, default=0, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class GuestDownloadDaily(Base, SQLAlchemyMixin):
    """One guest-downloaded book for an IP (IPv6 grouped by /64) and site day."""

    __tablename__ = "guest_download_daily"
    __table_args__ = (UniqueConstraint("ip", "day", "book_id", name="uq_guest_download_daily_ip_day_book"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ip = Column(String(64), nullable=False, index=True)
    day = Column(Date, nullable=False, index=True)
    book_id = Column(Integer, nullable=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    pending = Column(Integer, default=1, nullable=False)
    committed = Column(Boolean, default=False, nullable=False)


class SmartShelf(Base, SQLAlchemyMixin):
    """Per-reader saved search criteria rendered as a dynamic bookshelf."""

    __tablename__ = "smart_shelves"
    __table_args__ = (UniqueConstraint("reader_id", "name", name="uq_smart_shelf_reader_name"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(BOOK_LIST_NAME_MAX_LENGTH), nullable=False)
    query = Column(String(500), default="", nullable=False)
    filters = Column(MutableDict.as_mutable(JSONType), default={})
    sort = Column(String(32), default="", nullable=False)
    order = Column(String(8), default="", nullable=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class BookPreferredFormat(Base, SQLAlchemyMixin):
    """Reader-chosen default format for one book and reading scenario."""

    __tablename__ = "book_preferred_formats"
    __table_args__ = (UniqueConstraint("reader_id", "book_id", "scenario", name="uq_book_preferred_format"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="CASCADE"), nullable=False, index=True)
    book_id = Column(Integer, nullable=False, index=True)
    scenario = Column(String(32), default="read", nullable=False)
    format = Column(String(16), nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


class MetadataSnapshot(Base, SQLAlchemyMixin):
    """Field snapshot saved before manual edits or metadata updates for single-book rollback."""

    __tablename__ = "metadata_snapshots"
    __table_args__ = (Index("ix_metadata_snapshots_book_created", "book_id", "create_time"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, index=True)
    reader_id = Column(Integer, ForeignKey("readers.id", ondelete="SET NULL"), nullable=True)
    source = Column(String(32), default="manual_edit", nullable=False)
    fields = Column(MutableDict.as_mutable(JSONType), default={})
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    restored_time = Column(DateTime, nullable=True)
    restored_by = Column(Integer, nullable=True)


class TagRenameSnapshot(Base, SQLAlchemyMixin):
    """Reversible record of a global tag rename or merge."""

    __tablename__ = "tag_rename_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    admin_id = Column(Integer, ForeignKey("readers.id", ondelete="SET NULL"), nullable=True)
    old_name = Column(String(255), nullable=False)
    new_name = Column(String(255), nullable=False)
    affected = Column(MutableDict.as_mutable(JSONType), default={})
    affected_count = Column(Integer, default=0, nullable=False)
    create_time = Column(DateTime, default=datetime.datetime.now, nullable=False)
    undone_time = Column(DateTime, nullable=True)
    undone_by = Column(Integer, nullable=True)


class LibraryFileBaseline(Base, SQLAlchemyMixin):
    """Stored SHA-256 baseline for read-only library integrity drift checks."""

    __tablename__ = "library_file_baselines"
    __table_args__ = (UniqueConstraint("book_id", "format", name="uq_library_file_baseline_book_format"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    book_id = Column(Integer, nullable=False, index=True)
    format = Column(String(16), nullable=False)
    sha256 = Column(String(64), nullable=False)
    size = Column(BigInteger, default=0, nullable=False)
    update_time = Column(DateTime, default=datetime.datetime.now, nullable=False)


def user_syncdb(engine):
    from webserver.migrate_db import (
        ensure_book_review_columns,
        ensure_reader_session_version,
        ensure_studio_draft_capacity,
    )

    Base.metadata.create_all(engine)
    ensure_reader_session_version(engine)
    ensure_book_review_columns(engine)
    ensure_studio_draft_capacity(engine)
