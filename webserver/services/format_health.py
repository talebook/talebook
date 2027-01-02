#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Read-only format health inspection and per-reader preferred format pins."""

import datetime
import os
import zipfile

from webserver.i18n import _
from webserver.models import BookPreferredFormat


SCENARIOS = ("read", "transfer", "archive")
DEFAULT_SCENARIO = "read"
MAX_ISSUES = 5


def normalize_scenario(value):
    if value is None or value == "":
        return DEFAULT_SCENARIO
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if value in SCENARIOS else None


def normalize_format(value):
    if not isinstance(value, str):
        return None
    value = value.strip().upper()
    if not value or not value.isalnum() or len(value) > 16:
        return None
    return value


def book_formats(cache, book_id):
    formats = cache.field_for("formats", book_id) or ()
    return sorted({str(fmt).upper() for fmt in formats if str(fmt).strip()})


def _format_path(cache, book_id, fmt):
    try:
        path = cache.format_abspath(book_id, fmt)
    except Exception:
        return None
    return path or None


def _inspect_epub(path):
    from webserver.plugins.tool.epub_repair.repair_lib import inspect_epub

    report = inspect_epub(path)
    issues = [
        {"code": str(item.get("code") or ""), "message": str(item.get("message") or "")}
        for item in (report.get("issues") or [])[:MAX_ISSUES]
    ]
    if not report.get("ok") or report.get("rejected") or report.get("needs_reconvert"):
        status = "error"
    elif issues:
        status = "warning"
    else:
        status = "ok"
    return {
        "status": status,
        "message": report.get("message") or "",
        "issues": issues,
        "issue_count": int((report.get("counts") or {}).get("total_issues") or len(issues)),
    }


def inspect_format_file(fmt, path):
    fmt = str(fmt or "").upper()
    if not path or not os.path.isfile(path):
        return {
            "format": fmt,
            "exists": False,
            "size": 0,
            "status": "missing",
            "message": _("文件缺失"),
            "issues": [],
            "issue_count": 0,
        }
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    result = {
        "format": fmt,
        "exists": True,
        "size": size,
        "status": "ok",
        "message": "",
        "issues": [],
        "issue_count": 0,
    }
    if size <= 0:
        result.update(status="error", message=_("文件为空"), issues=[{"code": "empty_file", "message": _("文件为空")}])
        result["issue_count"] = 1
        return result
    if fmt == "EPUB":
        try:
            result.update(_inspect_epub(path))
        except Exception as exc:
            result.update(
                status="error",
                message=_("无法读取 EPUB：%(error)s") % {"error": exc},
                issues=[{"code": "inspect_failed", "message": _("无法读取 EPUB")}],
            )
            result["issue_count"] = 1
        return result
    if fmt == "PDF":
        try:
            with open(path, "rb") as stream:
                header = stream.read(5)
        except OSError:
            header = b""
        if header != b"%PDF-":
            result.update(
                status="error",
                message=_("PDF 文件头无效"),
                issues=[{"code": "invalid_header", "message": _("PDF 文件头无效")}],
            )
            result["issue_count"] = 1
        return result
    if fmt in ("CBZ", "ZIP"):
        if not zipfile.is_zipfile(path):
            result.update(
                status="error",
                message=_("ZIP 容器损坏"),
                issues=[{"code": "invalid_zip", "message": _("ZIP 容器损坏")}],
            )
            result["issue_count"] = 1
        return result
    return result


def inspect_book_formats(cache, book_id):
    formats = book_formats(cache, book_id)
    results = [inspect_format_file(fmt, _format_path(cache, book_id, fmt)) for fmt in formats]
    if not results:
        overall = "empty"
        message = _("书籍没有可用格式")
    elif any(item["status"] in ("error", "missing") for item in results):
        overall = "error"
        message = _("存在缺失或损坏的格式")
    elif any(item["status"] == "warning" for item in results):
        overall = "warning"
        message = _("存在需要注意的格式")
    else:
        overall = "ok"
        message = _("全部格式健康")
    return {
        "book_id": int(book_id),
        "status": overall,
        "healthy": overall == "ok",
        "message": message,
        "formats": results,
    }


def serialize_preference(row, available_formats):
    fmt = str(row.format or "").upper()
    return {
        "scenario": row.scenario,
        "format": fmt,
        "available": fmt in set(available_formats),
        "update_time": row.update_time.isoformat() if row.update_time else None,
    }


def list_preferences(session, reader_id, book_id, available_formats=None):
    rows = (
        session.query(BookPreferredFormat)
        .filter_by(reader_id=int(reader_id), book_id=int(book_id))
        .order_by(BookPreferredFormat.scenario)
        .all()
    )
    return [serialize_preference(row, available_formats or []) for row in rows]


def set_preference(session, reader_id, book_id, scenario, fmt):
    row = (
        session.query(BookPreferredFormat)
        .filter_by(reader_id=int(reader_id), book_id=int(book_id), scenario=scenario)
        .one_or_none()
    )
    if row is None:
        row = BookPreferredFormat(
            reader_id=int(reader_id),
            book_id=int(book_id),
            scenario=scenario,
            format=fmt,
        )
        session.add(row)
    else:
        row.format = fmt
    row.update_time = datetime.datetime.now()
    session.commit()
    return row


def clear_preference(session, reader_id, book_id, scenario):
    deleted = (
        session.query(BookPreferredFormat)
        .filter_by(reader_id=int(reader_id), book_id=int(book_id), scenario=scenario)
        .delete()
    )
    session.commit()
    return bool(deleted)
