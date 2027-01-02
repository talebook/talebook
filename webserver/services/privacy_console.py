#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Reader-facing personal data inventory, export and selective cleanup."""

from sqlalchemy import or_

from webserver.i18n import _
from webserver.models import (
    Annotation,
    AnnotationSource,
    AnnotationVote,
    BookPreferredFormat,
    KoreaderPosition,
    PersonalBookList,
    PersonalBookListEntry,
    Reader,
    ReadingDurationEntry,
    ReadingState,
    SmartShelf,
)


DOMAINS = (
    "annotations",
    "reviews",
    "book_lists",
    "reading_state",
    "reading_duration",
    "koreader_positions",
    "smart_shelves",
    "format_preferences",
)
DOMAIN_LABELS = {
    "annotations": _("批注与笔记"),
    "reviews": _("书评与评分"),
    "book_lists": _("个人书单"),
    "reading_state": _("收藏、书架与阅读状态"),
    "reading_duration": _("阅读时长记录"),
    "koreader_positions": _("KOReader 阅读位置"),
    "smart_shelves": _("智能书架"),
    "format_preferences": _("首选格式设置"),
}


class PrivacyError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _iso(value):
    return value.isoformat() if value else None


def _annotation_query(session, reader_id, reviews=False):
    query = session.query(Annotation).filter(Annotation.reader_id == int(reader_id))
    if reviews:
        return query.filter(Annotation.annotation_type == "book_comment", Annotation.rating.isnot(None))
    return query.filter(or_(Annotation.annotation_type != "book_comment", Annotation.rating.is_(None)))


def _counts(session, reader_id):
    uid = int(reader_id)
    list_ids = [row.id for row in session.query(PersonalBookList.id).filter_by(reader_id=uid).all()]
    entry_count = 0
    if list_ids:
        entry_count = session.query(PersonalBookListEntry).filter(PersonalBookListEntry.list_id.in_(list_ids)).count()
    return {
        "annotations": _annotation_query(session, uid, reviews=False).count(),
        "reviews": _annotation_query(session, uid, reviews=True).count(),
        "book_lists": len(list_ids),
        "book_list_entries": entry_count,
        "reading_state": session.query(ReadingState).filter_by(reader_id=uid).count(),
        "reading_duration": session.query(ReadingDurationEntry).filter_by(reader_id=uid).count(),
        "koreader_positions": session.query(KoreaderPosition).filter_by(reader_id=uid).count(),
        "smart_shelves": session.query(SmartShelf).filter_by(reader_id=uid).count(),
        "format_preferences": session.query(BookPreferredFormat).filter_by(reader_id=uid).count(),
    }


def inventory(session, reader_id):
    counts = _counts(session, reader_id)
    return {
        "err": "ok",
        "domains": [{"domain": domain, "label": DOMAIN_LABELS[domain], "count": counts.get(domain, 0)} for domain in DOMAINS],
        "counts": counts,
    }


def _serialize_annotation(row, review=False):
    if review:
        return {
            "id": row.id,
            "book_id": row.book_id,
            "rating": row.rating,
            "comment": row.content or "",
            "status": row.review_status or "approved",
            "create_time": _iso(row.create_time),
            "update_time": _iso(row.update_time),
            "deleted_at": _iso(row.deleted_at),
        }
    return {
        "id": row.id,
        "book_id": row.book_id,
        "annotation_type": row.annotation_type,
        "client_id": row.client_id,
        "is_private": bool(row.is_private),
        "cfi": row.cfi,
        "range_cfi": row.range_cfi,
        "chapter": row.chapter or "",
        "quote_text": row.quote_text or "",
        "content": row.content or "",
        "color": row.color or "",
        "author_name": row.author_name or "",
        "root_id": row.root_id,
        "reply_to_id": row.reply_to_id,
        "thread_id": row.thread_id,
        "create_time": _iso(row.create_time),
        "update_time": _iso(row.update_time),
    }


def _export_domain(session, reader_id, domain):
    uid = int(reader_id)
    if domain == "annotations":
        rows = _annotation_query(session, uid, reviews=False).order_by(Annotation.id).all()
        return [_serialize_annotation(row) for row in rows]
    if domain == "reviews":
        rows = _annotation_query(session, uid, reviews=True).order_by(Annotation.id).all()
        return [_serialize_annotation(row, review=True) for row in rows]
    if domain == "book_lists":
        lists = session.query(PersonalBookList).filter_by(reader_id=uid).order_by(PersonalBookList.id).all()
        result = []
        for book_list in lists:
            entries = (
                session.query(PersonalBookListEntry.book_id)
                .filter_by(list_id=book_list.id)
                .order_by(PersonalBookListEntry.book_id)
                .all()
            )
            result.append(
                {
                    "id": book_list.id,
                    "name": book_list.name,
                    "share_token": book_list.share_token,
                    "book_ids": [row.book_id for row in entries],
                }
            )
        return result
    if domain == "reading_state":
        rows = session.query(ReadingState).filter_by(reader_id=uid).order_by(ReadingState.book_id).all()
        return [
            {
                "book_id": row.book_id,
                "favorite": row.favorite,
                "favorite_date": _iso(row.favorite_date),
                "wants": row.wants,
                "wants_date": _iso(row.wants_date),
                "read_state": row.read_state,
                "read_date": _iso(row.read_date),
                "online_read": row.online_read,
                "download": row.download,
                "progress": dict(row.progress or {}),
                "progress_update_time": _iso(row.progress_update_time),
            }
            for row in rows
        ]
    if domain == "reading_duration":
        rows = session.query(ReadingDurationEntry).filter_by(reader_id=uid).order_by(ReadingDurationEntry.id).all()
        return [
            {
                "id": row.id,
                "book_id": row.book_id,
                "format": row.format,
                "day": row.day.isoformat() if row.day else None,
                "seconds": row.seconds,
                "source": row.source,
                "create_time": _iso(row.create_time),
            }
            for row in rows
        ]
    if domain == "koreader_positions":
        rows = (
            session.query(KoreaderPosition)
            .filter_by(reader_id=uid)
            .order_by(KoreaderPosition.book_id, KoreaderPosition.format)
            .all()
        )
        return [
            {
                "book_id": row.book_id,
                "format": row.format,
                "xpointer": row.xpointer,
                "percent": row.percent,
                "client_updated_at": row.client_updated_at,
                "device_id": row.device_id or "",
                "device_name": row.device_name or "",
                "update_time": _iso(row.update_time),
            }
            for row in rows
        ]
    if domain == "smart_shelves":
        rows = session.query(SmartShelf).filter_by(reader_id=uid).order_by(SmartShelf.id).all()
        return [
            {
                "id": row.id,
                "name": row.name,
                "query": row.query or "",
                "filters": dict(row.filters or {}),
                "sort": row.sort or "",
                "order": row.order or "",
                "create_time": _iso(row.create_time),
                "update_time": _iso(row.update_time),
            }
            for row in rows
        ]
    if domain == "format_preferences":
        rows = (
            session.query(BookPreferredFormat)
            .filter_by(reader_id=uid)
            .order_by(BookPreferredFormat.book_id, BookPreferredFormat.scenario)
            .all()
        )
        return [
            {
                "book_id": row.book_id,
                "scenario": row.scenario,
                "format": row.format,
                "update_time": _iso(row.update_time),
            }
            for row in rows
        ]
    return []


def normalize_domains(domains, *, allow_empty=False):
    if domains is None:
        return list(DOMAINS)
    if not isinstance(domains, (list, tuple)):
        raise PrivacyError("params.domains.invalid", _("数据域参数无效"))
    normalized = []
    for domain in domains:
        if not isinstance(domain, str) or domain not in DOMAINS:
            raise PrivacyError("params.domains.invalid", _("数据域参数无效"))
        if domain not in normalized:
            normalized.append(domain)
    if not normalized and not allow_empty:
        raise PrivacyError("params.domains.empty", _("请至少选择一个数据域"))
    return normalized


def export_data(session, reader_id, domains=None):
    selected = normalize_domains(domains)
    reader = session.get(Reader, int(reader_id))
    data = {}
    for domain in selected:
        data[domain] = _export_domain(session, reader_id, domain)
    return {
        "err": "ok",
        "schema_version": 1,
        "account": {
            "id": int(reader_id),
            "username": reader.username if reader else "",
            "name": reader.name if reader else "",
            "email": reader.email if reader else "",
        },
        "domains": selected,
        "data": data,
    }


def _delete_annotations(session, query):
    rows = query.all()
    ids = [row.id for row in rows]
    if ids:
        session.query(AnnotationSource).filter(AnnotationSource.annotation_id.in_(ids)).delete(synchronize_session=False)
        session.query(AnnotationVote).filter(AnnotationVote.annotation_id.in_(ids)).delete(synchronize_session=False)
        session.query(Annotation).filter(Annotation.id.in_(ids)).delete(synchronize_session=False)
    return len(ids)


def delete_domains(session, reader_id, domains):
    selected = normalize_domains(domains)
    uid = int(reader_id)
    deleted = {}
    for domain in selected:
        if domain == "annotations":
            count = _delete_annotations(session, _annotation_query(session, uid, reviews=False))
            count += session.query(AnnotationVote).filter_by(reader_id=uid).delete(synchronize_session=False)
            deleted[domain] = count
        elif domain == "reviews":
            deleted[domain] = _delete_annotations(session, _annotation_query(session, uid, reviews=True))
        elif domain == "book_lists":
            list_ids = [row.id for row in session.query(PersonalBookList.id).filter_by(reader_id=uid).all()]
            count = 0
            if list_ids:
                count = (
                    session.query(PersonalBookListEntry)
                    .filter(PersonalBookListEntry.list_id.in_(list_ids))
                    .delete(synchronize_session=False)
                )
            count += session.query(PersonalBookList).filter_by(reader_id=uid).delete(synchronize_session=False)
            deleted[domain] = count
        elif domain == "reading_state":
            deleted[domain] = session.query(ReadingState).filter_by(reader_id=uid).delete(synchronize_session=False)
        elif domain == "reading_duration":
            deleted[domain] = session.query(ReadingDurationEntry).filter_by(reader_id=uid).delete(synchronize_session=False)
        elif domain == "koreader_positions":
            deleted[domain] = session.query(KoreaderPosition).filter_by(reader_id=uid).delete(synchronize_session=False)
        elif domain == "smart_shelves":
            deleted[domain] = session.query(SmartShelf).filter_by(reader_id=uid).delete(synchronize_session=False)
        elif domain == "format_preferences":
            deleted[domain] = session.query(BookPreferredFormat).filter_by(reader_id=uid).delete(synchronize_session=False)
    session.commit()
    return {"err": "ok", "deleted": deleted, "domains": selected}
