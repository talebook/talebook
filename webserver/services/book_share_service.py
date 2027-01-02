#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
# Contains code adapted from PoxenStudio/MyBooks (https://github.com/PoxenStudio/mybooks).
# Copyright (c) 2025, PoxenStudio. Licensed under the BSD 2-Clause License; see LICENSE.
"""单本书匿名分享链接的服务层。

访客验证通过后获得授权 cookie（share_grants），后续阅读/下载请求按 cookie
实时校验分享状态。分享状态（取消、过期、次数用尽）变化后旧授权立即失效。
"""

import datetime
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Dict, List, Optional, Set, Tuple

from sqlalchemy import case, func, or_
from sqlalchemy.orm import object_session

from webserver.models import BookShare, Item


GRANT_COOKIE = "share_grants"
GRANT_TTL_SECONDS = 24 * 3600
MAX_PASSWORD_LEN = 32
MAX_EXPIRE_DAYS = 3650
MAX_FAILURES = 5
LOCK_SECONDS = 600
SHARED_IDS_TTL_SECONDS = 60

RESULT_OK = "ok"
RESULT_INVALID = "invalid"
RESULT_BAD_PASSWORD = "bad_password"
RESULT_LOCKED = "locked"


class ShareParamError(ValueError):
    pass


class SharePrivateBookError(ShareParamError):
    pass


class BookShareService:
    _failures: Dict[Tuple[str, str], List[float]] = {}
    _failures_lock = threading.Lock()
    _shared_ids: Set[int] = set()
    _shared_ids_time = 0.0

    @staticmethod
    def _db(db=None):
        return db if db is not None else BookShare._session()

    @staticmethod
    def fingerprint(share: BookShare) -> str:
        # This is a short revocation marker, not a password verifier.  The
        # nonce rotates when the password changes, so no password material is
        # passed to a fast digest and existing grants are revoked immediately.
        return hmac.new(
            str(share.token or "").encode("utf-8"),
            str(share.grant_nonce or "").encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:16]

    @classmethod
    def invalidate_cache(cls) -> None:
        cls._shared_ids_time = 0.0

    @classmethod
    def get_by_book(cls, book_id: int, db=None) -> Optional[BookShare]:
        return cls._db(db).query(BookShare).filter_by(book_id=book_id).one_or_none()

    @classmethod
    def get_by_token(cls, token: str, db=None) -> Optional[BookShare]:
        if not token or len(token) > 64:
            return None
        return cls._db(db).query(BookShare).filter_by(token=token).one_or_none()

    @classmethod
    def get_by_id(cls, share_id: int, db=None) -> Optional[BookShare]:
        return cls._db(db).query(BookShare).filter_by(id=share_id).one_or_none()

    @classmethod
    def is_private_book(cls, book_id: int, db=None) -> bool:
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return False
        row = cls._db(db).query(Item.book_id).filter(Item.book_id == book_id, Item.scope == "private").first()
        return row is not None

    @classmethod
    def create_or_update(
        cls,
        book_id: int,
        creator_id: int,
        allow_read: bool,
        allow_download: bool,
        expire_days: int,
        max_views: int,
        password: Optional[str] = None,
        db=None,
    ) -> BookShare:
        """expire_days: 0 永久，-1 保持原有效期（仅生效中分享更新时有效），>0 从现在起的天数。password 为 None 表示不修改。"""
        if not (allow_read or allow_download):
            raise ShareParamError("at least one permission is required")
        if max_views < 0 or expire_days < -1 or expire_days > MAX_EXPIRE_DAYS:
            raise ShareParamError("invalid limits")
        if password is not None:
            password = str(password).strip()
            if len(password) > MAX_PASSWORD_LEN:
                raise ShareParamError("password too long")
        db = cls._db(db)
        if cls.is_private_book(book_id, db=db):
            raise SharePrivateBookError("private books cannot be shared")
        row = cls.get_by_book(book_id, db=db)
        now = datetime.datetime.now()
        reset = False
        if row is None and expire_days == -1:
            raise ShareParamError("cannot keep expiry when creating a share")
        if row is not None and (row.status != BookShare.STATUS_ACTIVE or row.is_expired(now) or row.is_exhausted()):
            reset = True
            if expire_days == -1:
                raise ShareParamError("cannot keep expiry when recreating a share")
        try:
            expire_time = now + datetime.timedelta(days=expire_days) if expire_days > 0 else None
        except (OverflowError, ValueError) as e:
            raise ShareParamError("invalid expiry") from e
        if row is None:
            row = BookShare(
                book_id,
                secrets.token_urlsafe(16),
                creator_id,
                password or "",
                allow_read,
                allow_download,
                expire_time,
                max_views,
            )
            db.add(row)
        else:
            if reset:
                row.token = secrets.token_urlsafe(16)
                row.view_count = 0
                row.status = BookShare.STATUS_ACTIVE
                row.creator_id = creator_id
                row.create_time = now
                if password is None:
                    row.password = ""
            if password is not None and password != row.password:
                row.password = password
                row.grant_nonce = secrets.token_hex(16)
            row.allow_read = allow_read
            row.allow_download = allow_download
            row.max_views = max_views
            if expire_days != -1:
                row.expire_time = expire_time
            row.update_time = now
        db.commit()
        cls.invalidate_cache()
        return row

    @classmethod
    def cancel(cls, share_id: int, db=None) -> bool:
        db = cls._db(db)
        row = cls.get_by_id(share_id, db=db)
        if row is None:
            return False
        row.status = BookShare.STATUS_CANCELLED
        row.update_time = datetime.datetime.now()
        db.commit()
        cls.invalidate_cache()
        return True

    @classmethod
    def delete(cls, share_id: int, db=None) -> bool:
        db = cls._db(db)
        count = db.query(BookShare).filter_by(id=share_id).delete(synchronize_session=False)
        db.commit()
        cls.invalidate_cache()
        return count > 0

    @classmethod
    def delete_for_book(cls, book_id: int, db=None) -> None:
        db = cls._db(db)
        db.query(BookShare).filter_by(book_id=book_id).delete(synchronize_session=False)
        db.commit()
        cls.invalidate_cache()

    # 管理页支持的服务端排序字段；未列出的字段一律回落到「更新时间倒序」。
    SORTABLE_FIELDS = ("permissions", "state", "expire_time", "update_time")
    # 永久有效（expire_time 为 NULL）按最晚到期参与排序，避免 NULL 在部分数据库里排在最前。
    _PERMANENT_EXPIRE = datetime.datetime(9999, 12, 31, 23, 59, 59)

    @classmethod
    def _state_order(cls):
        """状态是派生的，用 CASE 把状态映射为可排序的优先级（与 state_of 判断顺序一致）。"""
        now = datetime.datetime.now()
        return case(
            (BookShare.status != BookShare.STATUS_ACTIVE, 3),  # cancelled
            (BookShare.expire_time.isnot(None) & (BookShare.expire_time <= now), 1),  # expired
            ((BookShare.max_views > 0) & (BookShare.view_count >= BookShare.max_views), 2),  # exhausted
            else_=0,  # active
        )

    @classmethod
    def _sort_columns(cls, sort: str) -> List:
        if sort == "permissions":
            return [BookShare.allow_download, BookShare.allow_read]
        if sort == "state":
            return [cls._state_order()]
        if sort == "expire_time":
            return [func.coalesce(BookShare.expire_time, cls._PERMANENT_EXPIRE)]
        return [BookShare.update_time]

    @classmethod
    def list_page(
        cls,
        start: int,
        limit: int,
        sort: Optional[str] = None,
        descending: bool = True,
        db=None,
    ) -> Tuple[List[BookShare], int]:
        query = cls._db(db).query(BookShare)
        total = query.count()
        if sort in cls.SORTABLE_FIELDS:
            order = [column.desc() if descending else column.asc() for column in cls._sort_columns(sort)]
        else:  # 未知字段回落到默认的「更新时间倒序」
            order = [BookShare.update_time.desc()]
        rows = query.order_by(*order, BookShare.id.desc()).offset(start).limit(limit).all()
        return rows, total

    @classmethod
    def state_of(cls, share: BookShare) -> str:
        if share.status != BookShare.STATUS_ACTIVE:
            return "cancelled"
        if share.is_expired():
            return "expired"
        if share.is_exhausted():
            return "exhausted"
        return "active"

    @classmethod
    def shared_book_ids(cls, db=None) -> Set[int]:
        now = time.time()
        if now - cls._shared_ids_time > SHARED_IDS_TTL_SECONDS:
            rows = cls._db(db).query(BookShare).filter_by(status=BookShare.STATUS_ACTIVE).all()
            cls._shared_ids = {row.book_id for row in rows if row.is_valid()}
            cls._shared_ids_time = now
        return cls._shared_ids

    @classmethod
    def verify(cls, share: BookShare, password: str, ip: str, db=None) -> str:
        key = (ip, share.token)
        now = time.time()
        with cls._failures_lock:
            record = cls._failures.get(key)
            if record and record[1] > now:
                return RESULT_LOCKED
        if not share.is_valid():
            return RESULT_INVALID
        if share.password and not hmac.compare_digest((password or "").encode("utf-8"), share.password.encode("utf-8")):
            with cls._failures_lock:
                record = cls._failures.get(key)
                if record is None or (record[1] and record[1] <= now):
                    record = [0, 0.0]
                record[0] += 1
                if record[0] >= MAX_FAILURES:
                    record[1] = now + LOCK_SECONDS
                    record[0] = 0
                cls._failures[key] = record
            return RESULT_BAD_PASSWORD
        with cls._failures_lock:
            cls._failures.pop(key, None)
        db = db or object_session(share) or BookShare._session()
        now = datetime.datetime.now()
        updated = (
            db.query(BookShare)
            .filter(
                BookShare.id == share.id,
                BookShare.status == BookShare.STATUS_ACTIVE,
                or_(BookShare.expire_time.is_(None), BookShare.expire_time > now),
                or_(BookShare.max_views == 0, BookShare.view_count < BookShare.max_views),
            )
            .update(
                {BookShare.view_count: BookShare.view_count + 1, BookShare.update_time: now},
                synchronize_session=False,
            )
        )
        if not updated:
            db.rollback()
            return RESULT_INVALID
        db.commit()
        db.refresh(share)
        cls.invalidate_cache()
        return RESULT_OK

    @classmethod
    def _read_grants(cls, handler) -> Dict[str, list]:
        raw = handler.get_secure_cookie(GRANT_COOKIE)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        except (ValueError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}

    @classmethod
    def _grant_matches(cls, grants: Dict[str, list], share: BookShare) -> bool:
        entry = grants.get(str(share.id))
        if not isinstance(entry, list) or len(entry) != 2:
            return False
        fingerprint, issued = entry
        if not isinstance(issued, (int, float)) or time.time() - issued > GRANT_TTL_SECONDS:
            return False
        return hmac.compare_digest(str(fingerprint), cls.fingerprint(share))

    @classmethod
    def has_grant(cls, handler, share: BookShare) -> bool:
        if not share.allows_grants():
            return False
        return cls._grant_matches(cls._read_grants(handler), share)

    @classmethod
    def issue_grant(cls, handler, share: BookShare) -> None:
        grants = {}
        for share_id, entry in cls._read_grants(handler).items():
            if (
                isinstance(entry, list)
                and len(entry) == 2
                and isinstance(entry[1], (int, float))
                and time.time() - entry[1] <= GRANT_TTL_SECONDS
            ):
                grants[share_id] = entry
        grants[str(share.id)] = [cls.fingerprint(share), int(time.time())]
        expires = datetime.datetime.now() + datetime.timedelta(seconds=GRANT_TTL_SECONDS)
        secure = getattr(getattr(handler, "request", None), "protocol", "") == "https"
        handler.set_secure_cookie(
            GRANT_COOKIE,
            json.dumps(grants),
            expires=expires,
            httponly=True,
            samesite="Lax",
            secure=secure,
        )

    @classmethod
    def granted_share(cls, handler, book_id) -> Optional[BookShare]:
        grants = cls._read_grants(handler)
        if not grants:
            return None
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return None
        share = cls.get_by_book(book_id, db=getattr(handler, "session", None))
        if share is None or not share.allows_grants():
            return None
        return share if cls._grant_matches(grants, share) else None

    @classmethod
    def any_grant(cls, handler, permission: Optional[str] = None) -> bool:
        grants = cls._read_grants(handler)
        ids = [int(key) for key in grants if str(key).isdigit()]
        if not ids:
            return False
        rows = cls._db(getattr(handler, "session", None)).query(BookShare).filter(BookShare.id.in_(ids)).all()
        for row in rows:
            if not row.allows_grants():
                continue
            if permission and not bool(getattr(row, permission)):
                continue
            if cls._grant_matches(grants, row):
                return True
        return False
