#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""管理员数据导出的表定义、数据采集与导出文件生成。

导出的数据表与字段口径见 spec/数据导出.md：
- 书籍元数据（Calibre 书目、自定义列 + Talebook Item 馆藏字段）
- 用户基础资料（不导出密码哈希、盐、会话令牌、API key、插件凭据、分享提取码等秘密）
- 阅读状态与阅读进度
- 批注与书评
- 书单
- 书单条目
- 导出说明（导出时间、时区、上限与截断说明）

导出在线程池执行：collect_export_data 与 render_* 只做数据读取与文件生成，
不应在事件循环线程中执行。collect_export_data 使用调用方传入的独立 session，
Calibre 书库读取通过 lock（BaseHandler._db_lock）串行化。
"""

import contextlib
import csv
import io
import json
import logging
import threading
import zipfile
from datetime import date, datetime

from webserver.models import Annotation, Item, PersonalBookList, PersonalBookListEntry, Reader, ReadingState
from webserver.services.reading_stats import site_now, site_timezone_name


EXPORT_FORMATS = ("xlsx", "csv")

BOOK_TABLE = "书籍元数据"
NOTES_TABLE = "导出说明"
NOTES_COLUMNS = ["项目", "内容"]

# 数据表 -> 列名。列顺序即表头；工作簿/CSV 表的表头使用中文（即表名）。
# 书籍元数据的自定义列（Calibre `#label`）在采集时动态追加。
EXPORT_COLUMNS = [
    (
        BOOK_TABLE,
        [
            "id",
            "title",
            "authors",
            "tags",
            "series",
            "series_index",
            "rating",
            "format",
            "publisher",
            "pubdate",
            "isbn",
            "language",
            "comments",
            "collector_id",
            "scope",
            "book_type",
            "media_type",
            "create_time",
        ],
    ),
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
            "root_id",
            "reply_to_id",
            "thread_id",
            "deleted_at",
            "create_time",
            "update_time",
        ],
    ),
    ("书单", ["id", "name", "reader_id"]),
    ("书单条目", ["list_id", "book_id"]),
]

# 单个单元格的长度上限（Excel 单元格上限为 32767 字符），超长按上限截断并以省略号结尾。
MAX_CELL_LENGTH = 32767
TRUNCATION_SUFFIX = "..."

# 每张导出表的行数上限；超出部分截断并在「导出说明」表中注明。
MAX_EXPORT_ROWS = 50000

# CSV / xlsx 公式注入防护：以这些字符开头的文本；CSV 加单引号转义，xlsx 保持原值并强制以文本类型写入。
CSV_INJECTION_PREFIXES = ("=", "+", "-", "@")

# 敏感字段名片段：导出产物中任何表的列名都不应包含这些片段。
SENSITIVE_COLUMN_MARKERS = (
    "password",
    "salt",
    "session",
    "token",
    "api_key",
    "secret",
    "share_token",
    "passwd",
    "credential",
)

# 同一时间只允许一个导出任务，避免并发导出互相污染或耗尽内存。
_EXPORT_LOCK = threading.Lock()


def try_acquire_export():
    """尝试占用导出名额；已有导出进行中时返回 False。"""
    return _EXPORT_LOCK.acquire(blocking=False)


def release_export():
    if _EXPORT_LOCK.locked():
        try:
            _EXPORT_LOCK.release()
        except RuntimeError:
            pass


def collect_export_data(session, db, lock=None):
    """读取全部导出数据表，返回 (data, columns)。

    session 为调用方自建的 SQLAlchemy session（不要跨线程共享请求 session）；
    db 为 Calibre 的 LibraryDatabase，仅做只读访问；lock 为 Calibre 访问锁。
    调用方应在线程池中执行本函数。
    """
    data = {}
    data[BOOK_TABLE], custom_columns = _collect_books(session, db, lock)
    data["用户"] = _collect_users(session)
    data["阅读状态"] = _collect_reading_states(session)
    data["批注与书评"] = _collect_annotations(session)
    data["书单"] = _collect_book_lists(session)
    data["书单条目"] = _collect_book_list_entries(session)

    columns = export_columns(custom_columns)
    notices = _truncate_rows(data, columns)
    notices.extend(_truncate_long_cells(data, columns))
    data[NOTES_TABLE] = _build_notes(data, custom_columns, notices)
    columns = columns + [(NOTES_TABLE, NOTES_COLUMNS)]
    return data, columns


def export_columns(custom_columns=()):
    """返回导出表列定义；书籍元数据追加 Calibre 自定义列。"""
    result = []
    for table_name, columns in EXPORT_COLUMNS:
        if table_name == BOOK_TABLE and custom_columns:
            columns = list(columns) + ["#%s" % key.lstrip("#") for key in custom_columns]
        result.append((table_name, list(columns)))
    return result


def _calibre_lock(lock):
    return lock if lock is not None else contextlib.nullcontext()


def _custom_column_keys(db):
    """读取 Calibre 自定义列的字段键（形如 #genre）。"""
    field_metadata = getattr(db, "field_metadata", None)
    getter = getattr(field_metadata, "custom_field_keys", None)
    if not callable(getter):
        return []
    try:
        return sorted(key for key in getter() if isinstance(key, str) and key.startswith("#"))
    except Exception:
        logging.warning("读取 Calibre 自定义列失败", exc_info=True)
        return []


def _collect_books(session, db, lock=None):
    """书籍元数据：Calibre 书目（含自定义列）+ Talebook Item 馆藏字段。

    Calibre 书库（书目、自定义列元数据与取值）的读取全部在 lock 内完成。
    """
    if db is None:
        return [], []
    book_ids = []
    items = {}
    if session is not None:
        query = session.query(Item).order_by(Item.book_id).limit(MAX_EXPORT_ROWS + 1)
        item_rows = query.all()
        items = {item.book_id: item for item in item_rows}
        book_ids = [item.book_id for item in item_rows]
    with _calibre_lock(lock):
        custom_columns = _custom_column_keys(db)
        if not book_ids:
            return [], custom_columns
        try:
            books = db.get_data_as_dict(ids=book_ids)
        except Exception:
            logging.exception("读取 Calibre 书库数据失败，书籍元数据导出为空表")
            return [], custom_columns
        cache = getattr(db, "new_api", None)
        custom_values = {}
        for book_id in book_ids:
            custom_values[book_id] = {key: _custom_value(cache, key, book_id) for key in custom_columns}
    rows = []
    for book in sorted(books or [], key=lambda item: item.get("id", 0) if isinstance(item, dict) else 0):
        if not isinstance(book, dict):
            continue
        item = items.get(book.get("id"))
        row = {column: _book_value(book, column) for column in EXPORT_COLUMNS[0][1]}
        row.update(
            {
                "collector_id": "" if item is None or item.collector_id is None else item.collector_id,
                "scope": "" if item is None else (item.scope or ""),
                "book_type": "" if item is None else (item.book_type or ""),
                "media_type": "" if item is None else (item.media_type or ""),
                "create_time": _format_datetime(item.create_time) if item is not None else "",
            }
        )
        values = custom_values.get(book.get("id"), {})
        for key in custom_columns:
            row[key] = values.get(key, "")
        rows.append(row)
    return rows, custom_columns


def _custom_value(cache, key, book_id):
    field_for = getattr(cache, "field_for", None)
    if not callable(field_for) or book_id is None:
        return ""
    try:
        value = field_for(key, book_id)
    except Exception:
        return ""
    return _text_value(value)


def _book_value(book, column):
    if column == "format":
        formats = book.get("available_formats") or book.get("formats") or []
        if isinstance(formats, (list, tuple, set)):
            return ", ".join(_text_value(fmt) for fmt in formats)
        return _text_value(formats)
    if column == "language":
        return _text_value(book.get("language") or book.get("languages"))
    if column == "isbn":
        if book.get("isbn"):
            return _text_value(book.get("isbn"))
        identifiers = book.get("identifiers")
        if isinstance(identifiers, dict):
            return _text_value(identifiers.get("isbn"))
        return ""
    return _text_value(book.get(column))


def _collect_users(session):
    """用户基础资料；绝不包含 password、salt、session token、API key、插件凭据、分享提取码。"""
    if session is None:
        return []
    rows = []
    for user in session.query(Reader).order_by(Reader.id).limit(MAX_EXPORT_ROWS + 1).all():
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
    query = session.query(ReadingState).order_by(ReadingState.book_id, ReadingState.reader_id).limit(MAX_EXPORT_ROWS + 1)
    for state in query.all():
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
    query = session.query(Annotation).order_by(Annotation.id).limit(MAX_EXPORT_ROWS + 1)
    for annotation in query.all():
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
                "root_id": "" if annotation.root_id is None else annotation.root_id,
                "reply_to_id": "" if annotation.reply_to_id is None else annotation.reply_to_id,
                "thread_id": "" if annotation.thread_id is None else annotation.thread_id,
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
    query = session.query(PersonalBookList).order_by(PersonalBookList.id).limit(MAX_EXPORT_ROWS + 1)
    for book_list in query.all():
        rows.append({"id": book_list.id, "name": book_list.name or "", "reader_id": book_list.reader_id})
    return rows


def _collect_book_list_entries(session):
    if session is None:
        return []
    rows = []
    query = (
        session.query(PersonalBookListEntry)
        .order_by(PersonalBookListEntry.list_id, PersonalBookListEntry.book_id)
        .limit(MAX_EXPORT_ROWS + 1)
    )
    for entry in query.all():
        rows.append({"list_id": entry.list_id, "book_id": entry.book_id})
    return rows


def _truncate_rows(data, columns):
    """每张表限制行数上限；返回截断说明列表。"""
    notices = []
    for table_name, _columns in columns:
        rows = data.get(table_name) or []
        if len(rows) > MAX_EXPORT_ROWS:
            data[table_name] = rows[:MAX_EXPORT_ROWS]
            notices.append("%s：超过 %d 行上限，已截断导出前 %d 行" % (table_name, MAX_EXPORT_ROWS, MAX_EXPORT_ROWS))
    return notices


def _truncate_long_cells(data, columns):
    """超长单元格截断到 Excel 单元格上限以内；返回截断说明列表。"""
    notices = []
    limit = MAX_CELL_LENGTH - len(TRUNCATION_SUFFIX)
    for table_name, table_columns in columns:
        truncated = False
        for row in data.setdefault(table_name, []):
            for column in table_columns:
                value = row.get(column, "")
                if isinstance(value, str) and len(value) > MAX_CELL_LENGTH:
                    row[column] = value[:limit] + TRUNCATION_SUFFIX
                    truncated = True
        if truncated:
            notices.append("%s：存在超过 %d 字符的单元格，已截断" % (table_name, MAX_CELL_LENGTH))
    return notices


def _build_notes(data, custom_columns, notices):
    rows = [
        {"项目": "导出时间", "内容": _format_datetime(datetime.now())},
        {"项目": "站点时区", "内容": site_timezone_name()},
        {"项目": "每表行数上限", "内容": str(MAX_EXPORT_ROWS)},
        {"项目": "单元格长度上限", "内容": str(MAX_CELL_LENGTH)},
        {"项目": "Calibre 自定义列", "内容": ", ".join(custom_columns) if custom_columns else "无"},
        {"项目": "截断说明", "内容": "；".join(notices) if notices else "无"},
    ]
    for table_name, columns in export_columns(custom_columns):
        rows.append({"项目": "%s 行数" % table_name, "内容": str(len(data.get(table_name) or []))})
    return rows


def render_export(fmt, data, columns=None):
    """按 format 生成导出文件字节；format 为 xlsx 或 csv。"""
    if columns is None:
        columns = export_columns()
    if fmt == "xlsx":
        return render_xlsx(data, columns)
    if fmt == "csv":
        return render_csv_zip(data, columns)
    raise ValueError("unsupported export format: %s" % fmt)


def render_xlsx(data, columns=None):
    """多工作表工作簿；工作表名为数据表名，表头为字段名（导出说明表头为「项目」「内容」）。"""
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter

    if columns is None:
        columns = export_columns()
    workbook = Workbook()
    workbook.remove(workbook.active)
    for table_name, table_columns in columns:
        worksheet = workbook.create_sheet(title=table_name[:31])
        worksheet.append(table_columns)
        rows = data.get(table_name) or []
        for row in rows:
            values = [row.get(column, "") for column in table_columns]
            worksheet.append(["" if value is None else value for value in values])
            for cell in worksheet[worksheet.max_row]:
                if isinstance(cell.value, str):
                    # openpyxl 会把以 = 开头的字符串识别为公式：保持原值，强制按文本类型写入。
                    cell.data_type = "s"
        # 列宽：按表头与数据宽度计算，上下限，保证中文表名与列名可见。
        for index, column in enumerate(table_columns, start=1):
            width = len(str(column)) + 4
            for row in rows:
                width = max(width, len(str(row.get(column, ""))) + 4)
            worksheet.column_dimensions[get_column_letter(index)].width = min(max(width, 8), 60)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def render_csv_zip(data, columns=None):
    """每个数据表一个 CSV 文件，打包为 zip；UTF-8（带 BOM），CSV 输出防公式注入。"""
    if columns is None:
        columns = export_columns()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for table_name, table_columns in columns:
            lines = io.StringIO()
            writer = csv.writer(lines, lineterminator="\n")
            writer.writerow(table_columns)
            for row in data.get(table_name) or []:
                writer.writerow([_csv_safe(row.get(column, "")) for column in table_columns])
            archive.writestr("%s.csv" % table_name, lines.getvalue().encode("utf-8-sig"))
    return buffer.getvalue()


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
        # 用站点当前的固定偏移时区换算：Windows 上 datetime.astimezone()
        # 对 1970 年前的日期（Calibre 未知出版日期为公元 101 年）会抛 OSError。
        try:
            return value.astimezone(site_now().tzinfo).strftime("%Y-%m-%d %H:%M:%S")
        except (OSError, OverflowError, ValueError):
            return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return _text_value(value)
