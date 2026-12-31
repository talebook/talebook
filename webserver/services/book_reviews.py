#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""读者书评、审核与社交统计。

书评复用 ``annotations`` 表：``annotation_type='book_comment'``、``rating`` 非空即
表示一条书评。所有书评读写只经过本服务，通用批注接口通过 ``rating IS NULL``
过滤与书评隔离，避免待审/隐藏记录泄漏或绕过审核。
"""

import datetime
import json
import threading

from sqlalchemy import func, select

from webserver import loader
from webserver.models import Annotation, AnnotationVote, Reader, ReadingState


CONF = loader.get_settings()

REVIEW_CLIENT_PREFIX = "review:"
MAX_COMMENT_LENGTH = 5000
REVIEW_STATUS_PENDING = "pending"
REVIEW_STATUS_APPROVED = "approved"
REVIEW_STATUS_HIDDEN = "hidden"
REVIEW_STATUSES = (REVIEW_STATUS_PENDING, REVIEW_STATUS_APPROVED, REVIEW_STATUS_HIDDEN)
LIST_LIMIT = 50
STATS_TTL_SECONDS = 60
RECENT_DAYS = 7
RECENT_LIMIT = 10

_stats_lock = threading.Lock()
_stats_cache = {}


def _stats_key(book_id):
    return int(book_id)


def invalidate_stats(book_id):
    """使指定书籍的社交统计缓存立即失效。"""
    with _stats_lock:
        _stats_cache.pop(_stats_key(book_id), None)


def clear_stats_cache():
    """测试辅助：清空全部统计缓存。"""
    with _stats_lock:
        _stats_cache.clear()


def _review_client_id(reader_id):
    return "%s%d" % (REVIEW_CLIENT_PREFIX, int(reader_id))


def reader_can_review(reader):
    if reader is None:
        return False
    value = getattr(reader, "allow_review", True)
    return True if value is None else bool(value)


class ReviewBannedError(Exception):
    """当前读者被管理员禁止发表书评。"""


def _reader_name(reader):
    if reader is None:
        return ""
    return str(getattr(reader, "name", "") or getattr(reader, "username", "") or "")


def _reader_avatar_url(site_url, reader):
    avatar = str(getattr(reader, "avatar", "") or "") if reader is not None else ""
    if not avatar:
        return ""
    if avatar.startswith("http"):
        gravatar_url = "https://www.gravatar.com"
        return avatar.replace("http://", "https://").replace(gravatar_url, CONF.get("avatar_service", ""))
    return str(site_url or "") + "/avatar/%s" % avatar


def serialize_review(site_url, row, reader, viewer_id=None, admin=False):
    """只输出书评展示所需字段，不暴露邮箱、权限、extra 等读者隐私。"""
    data = {
        "id": row.id,
        "book_id": row.book_id,
        "reader_id": row.reader_id,
        "nickname": _reader_name(reader),
        "avatar": _reader_avatar_url(site_url, reader),
        "rating": row.rating,
        "comment": row.content or "",
        "status": row.review_status or REVIEW_STATUS_APPROVED,
        "update_time": row.update_time.isoformat() if row.update_time else None,
        "is_own": viewer_id is not None and row.reader_id == viewer_id,
    }
    if admin:
        data.update(
            {
                "prev_status": row.review_prev_status,
                "create_time": row.create_time.isoformat() if row.create_time else None,
                "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None,
            }
        )
    return data


class BookReviewService:
    invalidate_stats = staticmethod(invalidate_stats)

    @staticmethod
    def requires_approval():
        return CONF.get("REVIEW_REQUIRES_APPROVAL", False) is True

    @staticmethod
    def review_query(session):
        return session.query(Annotation).filter(
            Annotation.annotation_type == "book_comment",
            Annotation.rating.isnot(None),
            Annotation.root_id.is_(None),
        )

    @classmethod
    def _lookup_own(cls, session, book_id, reader_id):
        return (
            cls.review_query(session)
            .filter(
                Annotation.book_id == int(book_id),
                Annotation.reader_id == int(reader_id),
                Annotation.client_id == _review_client_id(reader_id),
            )
            .first()
        )

    @classmethod
    def get_own(cls, session, book_id, reader_id, include_deleted=False):
        row = cls._lookup_own(session, book_id, reader_id)
        if row is None or (not include_deleted and row.deleted_at is not None):
            return None
        return row

    @classmethod
    def upsert(cls, session, book_id, reader, rating, comment):
        if not reader_can_review(reader):
            raise ReviewBannedError()
        now = datetime.datetime.now()
        row = cls._lookup_own(session, book_id, reader.id)
        was_hidden = row is not None and row.review_status == REVIEW_STATUS_HIDDEN
        if row is None:
            row = Annotation(
                reader_id=reader.id,
                book_id=int(book_id),
                client_id=_review_client_id(reader.id),
                annotation_type="book_comment",
                is_private=False,
                create_time=now,
            )
            session.add(row)
        row.rating = int(rating)
        row.content = comment or ""
        row.author_name = _reader_name(reader)[:255]
        row.is_private = False
        row.root_id = None
        row.reply_to_id = None
        row.thread_id = None
        row.cfi = None
        row.range_cfi = None
        row.chapter = ""
        row.quote_text = ""
        row.color = ""
        row.deleted_at = None
        if was_hidden:
            # 管理员隐藏处置不因作者编辑或删除后重新提交而解除：
            # 保持 hidden 与隐藏前状态，只有管理员通过或恢复才能重新公开。
            row.review_status = REVIEW_STATUS_HIDDEN
        else:
            row.review_prev_status = None
            row.review_status = REVIEW_STATUS_PENDING if cls.requires_approval() else REVIEW_STATUS_APPROVED
        row.update_time = now
        row.user_modified_at = now
        session.commit()
        invalidate_stats(book_id)
        return row

    @classmethod
    def soft_delete(cls, session, book_id, reader_id):
        row = cls.get_own(session, book_id, reader_id)
        if row is None:
            return False
        row.deleted_at = datetime.datetime.now()
        row.update_time = row.deleted_at
        session.commit()
        invalidate_stats(book_id)
        return True

    @classmethod
    def list_for_book(cls, session, book_id, viewer_reader_id=None):
        """返回 (记录列表, 可见总数)；当前读者自己的待审/隐藏记录始终置顶。"""
        active = cls.review_query(session).filter(
            Annotation.book_id == int(book_id),
            Annotation.deleted_at.is_(None),
        )
        own = []
        if viewer_reader_id is not None:
            own = active.filter(Annotation.reader_id == int(viewer_reader_id)).order_by(Annotation.id.desc()).all()
        own_ids = {row.id for row in own}
        others = active.filter(Annotation.review_status == REVIEW_STATUS_APPROVED)
        if own_ids:
            others = others.filter(~Annotation.id.in_(own_ids))
        total = others.count() + len(own)
        remaining = max(0, LIST_LIMIT - len(own))
        rows = own + (
            others.order_by(Annotation.update_time.desc(), Annotation.id.desc()).limit(remaining).all() if remaining else []
        )
        return rows, total

    @classmethod
    def list_for_admin(cls, session, status=None, page=1, page_size=20):
        query = cls.review_query(session).filter(Annotation.deleted_at.is_(None))
        if status:
            query = query.filter(Annotation.review_status == status)
        total = query.count()
        rows = (
            query.order_by(Annotation.update_time.desc(), Annotation.id.desc())
            .offset((max(1, page) - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return rows, total

    @classmethod
    def moderate(cls, session, row, action):
        previous = row.review_status
        if action == "approve":
            row.review_status = REVIEW_STATUS_APPROVED
            row.review_prev_status = None
        elif action == "hide":
            if row.review_status != REVIEW_STATUS_HIDDEN:
                row.review_prev_status = row.review_status or REVIEW_STATUS_APPROVED
                row.review_status = REVIEW_STATUS_HIDDEN
        elif action == "restore":
            if row.review_status != REVIEW_STATUS_HIDDEN:
                return None
            row.review_status = row.review_prev_status or REVIEW_STATUS_APPROVED
            row.review_prev_status = None
        else:
            return None
        if row.review_status != previous:
            row.update_time = datetime.datetime.now()
        session.commit()
        invalidate_stats(row.book_id)
        return row

    @classmethod
    def hard_delete(cls, session, row):
        book_id = row.book_id
        session.query(AnnotationVote).filter(AnnotationVote.annotation_id == row.id).delete(synchronize_session=False)
        session.delete(row)
        session.commit()
        invalidate_stats(book_id)
        return True

    @classmethod
    def get_stats(cls, session, book_id):
        key = _stats_key(book_id)
        now = datetime.datetime.now().timestamp()
        with _stats_lock:
            entry = _stats_cache.get(key)
            if entry is not None and entry[0] > now:
                return dict(entry[1])

        def _load():
            reading_count = (
                session.query(ReadingState).filter(ReadingState.book_id == int(book_id), ReadingState.read_state == 1).count()
            )
            finished_count = (
                session.query(ReadingState).filter(ReadingState.book_id == int(book_id), ReadingState.read_state == 2).count()
            )
            favorite_count = (
                session.query(ReadingState).filter(ReadingState.book_id == int(book_id), ReadingState.favorite == 1).count()
            )
            approved = cls.review_query(session).filter(
                Annotation.book_id == int(book_id),
                Annotation.deleted_at.is_(None),
                Annotation.review_status == REVIEW_STATUS_APPROVED,
            )
            recommend_count = approved.count()
            rating_count = approved.filter(Annotation.rating.isnot(None)).count()
            rating_sum = approved.with_entities(Annotation.rating).all()
            total_rating = sum(int(value) for (value,) in rating_sum if value is not None)
            return {
                "reading_count": reading_count,
                "finished_count": finished_count,
                "favorite_count": favorite_count,
                "recommend_count": recommend_count,
                "rating_count": rating_count,
                "rating_average": round(total_rating / rating_count, 2) if rating_count else None,
            }

        stats = _load()
        with _stats_lock:
            _stats_cache[key] = (now + STATS_TTL_SECONDS, dict(stats))
        return stats

    @classmethod
    def recent_recommendations(cls, session, book_ids=None, days=RECENT_DAYS, limit=RECENT_LIMIT):
        """近 days 天已通过书评，每本书只取最新一条；book_ids 给出当前可见书集合。"""
        since = datetime.datetime.now() - datetime.timedelta(days=days)
        query = cls.review_query(session).filter(
            Annotation.deleted_at.is_(None),
            Annotation.review_status == REVIEW_STATUS_APPROVED,
            Annotation.update_time >= since,
        )
        if book_ids is not None:
            visible = {int(value) for value in book_ids}
            if not visible:
                return []
            # 以单个 JSON 参数传递可见书籍，避免大书库超过 SQLite 绑定变量上限。
            ids = func.json_each(json.dumps(list(visible))).table_valued("value")
            query = query.filter(Annotation.book_id.in_(select(ids.c.value)))
        order = (Annotation.update_time.desc(), Annotation.id.desc())
        ranked = query.with_entities(
            Annotation.id, func.row_number().over(partition_by=Annotation.book_id, order_by=order).label("position")
        ).subquery()
        return (
            session.query(Annotation)
            .join(ranked, ranked.c.id == Annotation.id)
            .filter(ranked.c.position == 1)
            .order_by(*order)
            .limit(limit)
            .all()
        )

    @staticmethod
    def readers_by_id(session, rows):
        reader_ids = {row.reader_id for row in rows}
        if not reader_ids:
            return {}
        return {reader.id: reader for reader in session.query(Reader).filter(Reader.id.in_(reader_ids)).all()}
