#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""管理员数据导出的表定义、数据采集与导出文件生成。

导出的六个数据表与字段口径见 spec/数据导出.md：
- 书籍元数据（Calibre 书目 + Talebook Item 关联）
- 用户基础资料（不导出密码哈希、盐、会话令牌、API key、插件凭据、分享提取码等秘密）
- 阅读状态与阅读进度
- 批注与书评
- 书单
- 书单条目

导出在线程池执行：collect_export_data 与 render_* 只做数据读取与文件生成，
不应在事件循环线程中执行。
"""

import csv
import io
import json
import zipfile
from datetime import date, datetime

from webserver.models import Annotation, Item, PersonalBookList, PersonalBookListEntry, Reader, ReadingState


# 表名 -> 列名。列顺序即表头；工作簿/CSV 表的表头使用中文（即表名）。
EXPORT_COLUMNS = [
    ("书籍元数据", ["id", "title", "authors", "tags", "series", "rating", "format", "language"]),
    (
        "用户",
        ["id", "username", "name", "email", "admin", "active", "permission", "create_time", "update_time"],
    ),
    (
        "阅读状态",
        [
            "book_id",
            "reader_id",
            "favorite",
            "wants",
            "read_state",
            "online_read",
            "download",
            "progress",
            "progress_update_time",
        ],
    ),
    (
        "批注与书评",
        [
            "id",
            "reader_id",
            "book_id",
            "annotation_type",
            "is_private",
            "cfi",
            "range_cfi",
            "chapter",
            "quote_text",
            "content",
            "color",
            "author_name",
            "rating",
            "review_status",
            "deleted_at",
            "create_time",
            "update_time",
        ],
    ),
    ("书单", ["id", "name", "reader_id"]),
    ("书单条目", ["list_id", "book_id"]),
]

# 超长单元格的截断长度；超出部分在导出文件中明确截断，避免单元格撑爆。
MAX_CELL_LENGTH = 32768

# CSV 公式注入防护：以这些字符开头的文本先加单引号，Excel 不会把它解释为公式。
CSV_INJECTION_PREFIXES = ("=", "+", "-", "@")


def collect_export_data(handler):
    """读取全部导出数据表，返回 {表名: [行字典]}。

    由 handler 的 session（Talebook 应用数据库）与 db（Calibre 书库）读取，
    调用方应在线程池中执行。
    """
    session = getattr(handler, "session", None)
    data = {}
    data["书籍元数据"] = _collect_books(handler)
    data["用户"] = _collect_users(session)
    data["阅读状态"] = _collect_reading_states(session)
    data["批注与书评"] = _collect_annotations(session)
    data["书单"] = _collect_book_lists(session)
    data["书单条目"] = _collect_book_list_entries(session)
    _truncate_long_cells(data)
    return data


def _collect_books(handler):
    """书籍元数据：取 Calibre 书目，关联 Item 过滤出 Talebook 登记的书。"""
    db = getattr(handler, "db", None)
    session = getattr(handler, "session", None)
    if db is None:
        return []
    book_ids = []
    if session is not None:
        book_ids = [row[0] for row in session.query(Item.book_id).all()]
    if not book_ids:
        return []
    try:
        books = db.get_data_as_dict(book_ids)
    except TypeError:
        books = db.get_data_as_dict()
    rows = []
    for book in books or []:
        if not isinstance(book, dict):
            continue
        rows.append({column: _book_value(book, column) for column in EXPORT_COLUMNS[0][1]})
    return rows


def _book_value(book, column):
    if column == "format":
        formats = book.get("available_formats") or []
        if isinstance(formats, (list, tuple, set)):
            return ", ".join(_text_value(fmt) for fmt in formats)
        return _text_value(formats)
    return _text_value(book.get(column))


def _collect_users(session):
    """用户基础资料；绝不包含 password、salt、session token、API key、插件凭据、分享提取码。"""
    if session is None:
        return []
    rows = []
    for user in session.query(Reader).all():
        rows.append(
            {
                "id": user.id,
                "username": user.username or "",
                "name": user.name or "",
                "email": user.email or "",
                "admin": "true" if user.admin else "false",
                "active": "true" if user.active else "false",
                "permission": user.permission or "",
                "create_time": _format_datetime(user.create_time),
                "update_time": _format_datetime(user.update_time),
            }
        )
    return rows


def _collect_reading_states(session):
    if session is None:
        return []
    rows = []
    for state in session.query(ReadingState).all():
        rows.append(
            {
                "book_id": state.book_id,
                "reader_id": state.reader_id,
                "favorite": state.favorite,
                "wants": state.wants,
                "read_state": state.read_state,
                "online_read": state.online_read,
                "download": state.download,
                "progress": json.dumps(state.progress or {}, ensure_ascii=False, sort_keys=True),
                "progress_update_time": _format_datetime(state.progress_update_time),
            }
        )
    return rows


def _collect_annotations(session):
    if session is None:
        return []
    rows = []
    for annotation in session.query(Annotation).all():
        rows.append(
            {
                "id": annotation.id,
                "reader_id": annotation.reader_id,
                "book_id": annotation.book_id,
                "annotation_type": annotation.annotation_type or "",
                "is_private": "true" if annotation.is_private else "false",
                "cfi": annotation.cfi or "",
                "range_cfi": annotation.range_cfi or "",
                "chapter": annotation.chapter or "",
                "quote_text": annotation.quote_text or "",
                "content": annotation.content or "",
                "color": annotation.color or "",
                "author_name": annotation.author_name or "",
                "rating": "" if annotation.rating is None else annotation.rating,
                "review_status": annotation.review_status or "",
                "deleted_at": _format_datetime(annotation.deleted_at),
                "create_time": _format_datetime(annotation.create_time),
                "update_time": _format_datetime(annotation.update_time),
            }
        )
    return rows


def _collect_book_lists(session):
    if session is None:
        return []
    rows = []
    for book_list in session.query(PersonalBookList).all():
        rows.append({"id": book_list.id, "name": book_list.name or "", "reader_id": book_list.reader_id})
    return rows


def _collect_book_list_entries(session):
    if session is None:
        return []
    rows = []
    for entry in session.query(PersonalBookListEntry).all():
        rows.append({"list_id": entry.list_id, "book_id": entry.book_id})
    return rows


def _truncate_long_cells(data):
    """超长单元格截断；超大结果集不在本次 MVP 中分页，由调用方限制查询规模。"""
    for table_name, columns in EXPORT_COLUMNS:
        for row in data.setdefault(table_name, []):
            for column in columns:
                value = row.get(column, "")
                if isinstance(value, str) and len(value) > MAX_CELL_LENGTH:
                    row[column] = value[:MAX_CELL_LENGTH] + "..."


def render_export(fmt, data):
    """按 format 生成导出文件字节；format 为 xlsx 或 csv。"""
    if fmt == "xlsx":
        return render_xlsx(data)
    if fmt == "csv":
        return render_csv_zip(data)
    raise ValueError("unsupported export format: %s" % fmt)


def render_xlsx(data):
    """多工作表工作簿；工作表名为表名，表头为中文列名。"""
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)
    for table_name, columns in EXPORT_COLUMNS:
        worksheet = workbook.create_sheet(title=table_name[:31])
        worksheet.append(columns)
        rows = data.get(table_name) or []
        for row in rows:
            worksheet.append([_xlsx_cell(row.get(column, "")) for column in columns])
        # 列宽：按表头与第一行数据，上下限，保证中文表头可见。
        for index, column in enumerate(columns, start=1):
            width = len(str(column)) + 4
            for row in rows:
                width = max(width, len(str(row.get(column, ""))) + 4)
            worksheet.column_dimensions[get_column_letter(index)].width = min(max(width, 8), 60)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def render_csv_zip(data):
    """每个数据表一个 CSV 文件，打包为 zip；UTF-8 编码，CSV 输出防公式注入。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for table_name, columns in EXPORT_COLUMNS:
            lines = io.StringIO()
            writer = csv.writer(lines, lineterminator="\n")
            writer.writerow(columns)
            for row in data.get(table_name) or []:
                writer.writerow([_csv_safe(row.get(column, "")) for column in columns])
            archive.writestr("%s.csv" % table_name, lines.getvalue().encode("utf-8"))
    return buffer.getvalue()


def _xlsx_cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return value
    return value


def _csv_safe(value):
    text = _text_value(value)
    if text[:1] in CSV_INJECTION_PREFIXES:
        return "'" + text
    return text


def _text_value(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime, date)):
        return _format_datetime(value)
    if isinstance(value, (list, tuple, set)):
        return ", ".join(_text_value(item) for item in value)
    return str(value)


def _format_datetime(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.strftime("%Y-%m-%d %H:%M:%S")
        return value.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return _text_value(value)
