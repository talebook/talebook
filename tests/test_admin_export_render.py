#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""数据导出的纯逻辑测试：不依赖 Calibre 与 tests.test_main，可在无 Calibre 环境运行。

覆盖：渲染结构、CSV BOM、CSV/xlsx 公式注入、超长单元格与行数上限、
敏感字段黑名单、Calibre 自定义列与 Item 馆藏字段采集、Calibre 读取加锁、
并发导出互斥与异常回退。
"""

import datetime
import io
import threading
import unittest
import zipfile
from unittest import mock

from webserver.models import (
    Annotation,
    Item,
    PersonalBookList,
    PersonalBookListEntry,
    Reader,
    ReadingState,
)
from webserver.services import data_export
from webserver.services.data_export import (
    BOOK_TABLE,
    EXPORT_COLUMNS,
    MAX_CELL_LENGTH,
    MAX_EXPORT_ROWS,
    NOTES_TABLE,
    SENSITIVE_COLUMN_MARKERS,
    TRUNCATION_SUFFIX,
    _csv_safe,
    _truncate_long_cells,
    _truncate_rows,
    collect_export_data,
    export_columns,
    release_export,
    render_export,
    try_acquire_export,
)


def empty_data(columns):
    return {table_name: [] for table_name, _columns in columns}


def _book_row(**overrides):
    row = {}
    for column in export_columns(["#genre"])[0][1]:
        row[column] = ""
    row.update(overrides)
    return row


class TestExportRender(unittest.TestCase):
    def _columns(self):
        return export_columns(["#genre"])

    def _data(self):
        data = empty_data(self._columns())
        data[BOOK_TABLE] = [_book_row(title="三体", **{"#genre": "科幻"})]
        return data

    def test_csv_zip_has_one_utf8_bom_file_per_table(self):
        columns = self._columns()
        data = self._data()
        payload = render_export("csv", data, columns)
        archive = zipfile.ZipFile(io.BytesIO(payload))
        names = set(archive.namelist())
        self.assertEqual(names, {"%s.csv" % table_name for table_name, _ in columns})
        for table_name, table_columns in columns:
            raw = archive.read("%s.csv" % table_name)
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), table_name)
            text = raw.decode("utf-8-sig")
            self.assertTrue(text.startswith(",".join(table_columns) + "\n"), table_name)
        book_csv = archive.read("%s.csv" % BOOK_TABLE).decode("utf-8-sig")
        self.assertIn("三体", book_csv)
        self.assertIn("#genre", book_csv)
        # decode("utf-8") 仍能看到 BOM 字符，证明 BOM 真实写入。
        self.assertTrue(archive.read("%s.csv" % BOOK_TABLE).decode("utf-8").startswith("\ufeff"))

    def test_xlsx_has_one_sheet_per_table_with_headers(self):
        from openpyxl import load_workbook

        columns = self._columns()
        payload = render_export("xlsx", self._data(), columns)
        workbook = load_workbook(io.BytesIO(payload))
        self.assertEqual(workbook.sheetnames, [table_name[:31] for table_name, _ in columns])
        sheet = workbook[BOOK_TABLE]
        headers = [cell.value for cell in sheet[1]]
        self.assertEqual(headers, columns[0][1])
        self.assertIn("#genre", headers)
        self.assertEqual(sheet.cell(row=2, column=2).value, "三体")

    def test_csv_formula_injection_is_defended_for_all_prefixes(self):
        dangerous = ("=cmd()", "+1+1", "-1+1", "@SUM(A1)")
        for value in dangerous:
            self.assertEqual(_csv_safe(value), "'" + value)
        self.assertEqual(_csv_safe("plain"), "plain")
        columns = export_columns()
        data = empty_data(columns)
        data["书单"] = [{"id": index + 1, "name": value, "reader_id": 1} for index, value in enumerate(dangerous)]
        archive = zipfile.ZipFile(io.BytesIO(render_export("csv", data, columns)))
        content = archive.read("书单.csv").decode("utf-8-sig")
        for value in dangerous:
            self.assertIn("'" + value, content)

    def test_xlsx_formula_injection_is_stored_as_text(self):
        from openpyxl import load_workbook

        columns = export_columns()
        data = empty_data(columns)
        dangerous = ["=cmd|' /C calc'!A0", "+1+1", "-1+1", "@SUM(A1)"]
        data["书单"] = [{"id": index + 1, "name": value, "reader_id": 1} for index, value in enumerate(dangerous)]
        payload = render_export("xlsx", data, columns)
        workbook = load_workbook(io.BytesIO(payload))
        sheet = workbook["书单"]
        for index, value in enumerate(dangerous, start=2):
            cell = sheet.cell(row=index, column=2)
            self.assertEqual(cell.data_type, "s", value)
            self.assertEqual(cell.value, value)

    def test_long_cell_is_truncated_within_excel_limit(self):
        columns = EXPORT_COLUMNS
        data = empty_data(columns)
        data["书单"] = [{"id": 1, "name": "x" * (MAX_CELL_LENGTH + 100), "reader_id": 1}]
        notices = _truncate_long_cells(data, columns)
        truncated = data["书单"][0]["name"]
        self.assertEqual(len(truncated), MAX_CELL_LENGTH)
        self.assertTrue(truncated.endswith(TRUNCATION_SUFFIX))
        self.assertTrue(any("书单" in notice for notice in notices))
        # 渲染到 xlsx/csv 后也不超过 Excel 单元格上限。
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(render_export("xlsx", data, columns)))
        self.assertEqual(len(workbook["书单"].cell(row=2, column=2).value), MAX_CELL_LENGTH)

    def test_row_limit_truncates_and_records_notice(self):
        with mock.patch.object(data_export, "MAX_EXPORT_ROWS", 2):
            columns = EXPORT_COLUMNS
            data = empty_data(columns)
            data["书单"] = [{"id": index, "name": "n%d" % index, "reader_id": 1} for index in range(3)]
            notices = _truncate_rows(data, columns)
        self.assertEqual([row["id"] for row in data["书单"]], [0, 1])
        self.assertTrue(any("书单" in notice and "2" in notice for notice in notices))

    def test_empty_data_exports_headers_only(self):
        from openpyxl import load_workbook

        columns = export_columns()
        data = empty_data(columns)
        xlsx = render_export("xlsx", data, columns)
        workbook = load_workbook(io.BytesIO(xlsx))
        for table_name, table_columns in columns:
            sheet = workbook[table_name[:31]]
            self.assertEqual([cell.value for cell in sheet[1]], table_columns)
            self.assertEqual(sheet.max_row, 1)
        archive = zipfile.ZipFile(io.BytesIO(render_export("csv", data, columns)))
        for table_name, table_columns in columns:
            text = archive.read("%s.csv" % table_name).decode("utf-8-sig")
            self.assertEqual(text, ",".join(table_columns) + "\n")

    def test_render_rejects_unknown_format(self):
        with self.assertRaises(ValueError):
            render_export("pdf", {}, [])

    def test_export_columns_only_appends_custom_columns_to_books(self):
        columns = dict(export_columns(["#genre", "shelf"]))
        self.assertIn("#genre", columns[BOOK_TABLE])
        self.assertIn("#shelf", columns[BOOK_TABLE])
        self.assertEqual(columns[BOOK_TABLE][-2:], ["#genre", "#shelf"])
        for table_name in ("用户", "阅读状态", "批注与书评", "书单", "书单条目"):
            self.assertFalse(any(column.startswith("#") for column in columns[table_name]))


class TestFormatDatetime(unittest.TestCase):
    def test_aware_pre_1970_datetime_is_converted_without_os_localtime(self):
        # Calibre 未知出版日期为公元 101 年；Windows 上 astimezone() 对 1970 年前日期抛 OSError。
        value = datetime.datetime(101, 1, 1, 0, 0, tzinfo=datetime.timezone.utc)
        text = data_export._format_datetime(value)
        # 换算失败时回退到原始字段值，导出流程整体不失败。
        self.assertRegex(text, r"^\d+-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertTrue(text.startswith("101-"))

    def test_naive_datetime_is_formatted_as_is(self):
        self.assertEqual(data_export._format_datetime(datetime.datetime(2008, 1, 1, 8, 30)), "2008-01-01 08:30:00")


class TestSensitiveColumns(unittest.TestCase):
    def test_no_exported_column_matches_sensitive_markers(self):
        for table_name, columns in export_columns(["#genre"]):
            for column in columns:
                lowered = column.lower()
                for marker in SENSITIVE_COLUMN_MARKERS:
                    self.assertNotIn(marker, lowered, "%s.%s" % (table_name, column))

    def test_user_table_excludes_secret_model_fields(self):
        user_columns = dict(EXPORT_COLUMNS)["用户"]
        for forbidden in ("password", "salt", "session_version", "session_token", "api_key", "share_token", "extra"):
            self.assertNotIn(forbidden, user_columns)
        for secret in ("password", "salt", "session", "token", "api_key", "share_token"):
            for column in user_columns:
                self.assertNotIn(secret, column.lower())

    def test_rendered_headers_do_not_leak_sensitive_columns(self):
        columns = export_columns()
        data = empty_data(columns)
        archive = zipfile.ZipFile(io.BytesIO(render_export("csv", data, columns)))
        for name in archive.namelist():
            header = archive.read(name).decode("utf-8-sig").splitlines()[0].lower()
            for marker in SENSITIVE_COLUMN_MARKERS:
                self.assertNotIn(marker, header, name)


class _FakeQuery:
    def __init__(self, rows):
        self._rows = list(rows)
        self.limit_value = None

    def order_by(self, *args):
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def filter(self, *args):
        return self

    def all(self):
        if self.limit_value is not None:
            return self._rows[: self.limit_value]
        return list(self._rows)


class _FakeSession:
    def __init__(self, mapping):
        self.mapping = mapping
        self.queries = []

    def query(self, target):
        query = _FakeQuery(self.mapping.get(target, []))
        self.queries.append((target, query))
        return query


class _FakeItem:
    def __init__(self, **kwargs):
        self.book_id = 1
        self.collector_id = 1
        self.scope = "public"
        self.book_type = "ebook"
        self.media_type = "unknown"
        self.create_time = None
        for key, value in kwargs.items():
            setattr(self, key, value)


class _FakeReader:
    def __init__(self, **kwargs):
        self.id = 1
        self.username = "alice"
        self.name = "Alice"
        self.email = "alice@example.com"
        self.admin = False
        self.active = True
        self.permission = ""
        self.create_time = None
        self.update_time = None
        for key, value in kwargs.items():
            setattr(self, key, value)


class _FakeReadingState:
    def __init__(self, **kwargs):
        self.book_id = 1
        self.reader_id = 1
        self.favorite = False
        self.wants = False
        self.read_state = ""
        self.online_read = 0
        self.download = 0
        self.progress = {}
        self.progress_update_time = None
        for key, value in kwargs.items():
            setattr(self, key, value)


class _FakeAnnotation:
    def __init__(self, **kwargs):
        self.id = 1
        self.reader_id = 1
        self.book_id = 1
        self.annotation_type = "highlight"
        self.is_private = False
        self.cfi = ""
        self.range_cfi = ""
        self.chapter = ""
        self.quote_text = ""
        self.content = ""
        self.color = ""
        self.author_name = ""
        self.rating = None
        self.review_status = None
        self.root_id = None
        self.reply_to_id = None
        self.thread_id = None
        self.deleted_at = None
        self.create_time = None
        self.update_time = None
        for key, value in kwargs.items():
            setattr(self, key, value)


class _FakeBookList:
    def __init__(self, **kwargs):
        self.id = 1
        self.name = "想读"
        self.reader_id = 1
        for key, value in kwargs.items():
            setattr(self, key, value)


class _FakeBookListEntry:
    def __init__(self, list_id=1, book_id=1):
        self.list_id = list_id
        self.book_id = book_id


class _FakeFieldMetadata:
    def __init__(self, keys):
        self.keys = keys

    def custom_field_keys(self):
        return list(self.keys)


class _FakeCache:
    def __init__(self, values):
        self.values = values
        self.calls = []
        self.lock = None
        self.lock_states = []

    def field_for(self, key, book_id):
        if self.lock is not None:
            self.lock_states.append(self.lock.locked())
        self.calls.append((key, book_id))
        return self.values.get((key, book_id), "")


class _FakeDB:
    def __init__(self, books, custom_keys=("#genre",), custom_values=None, fail=False):
        self.field_metadata = _FakeFieldMetadata(custom_keys)
        self.new_api = _FakeCache(custom_values or {})
        self.books = books
        self.fail = fail
        self.ids = None
        self.lock = None
        self.lock_states = []

    def get_data_as_dict(self, *, ids=None):
        if self.lock is not None:
            self.lock_states.append(self.lock.locked())
        self.ids = ids
        if self.fail:
            raise RuntimeError("calibre unavailable")
        return self.books


class TestCollectExportData(unittest.TestCase):
    def _session(self, mapping=None):
        mapping = dict(mapping or {})
        mapping.setdefault(Reader, [_FakeReader()])
        return _FakeSession(mapping)

    def _books(self):
        return [
            {
                "id": 1,
                "title": "三体",
                "authors": ["刘慈欣"],
                "tags": ["科幻"],
                "series": "地球往事",
                "series_index": 1.0,
                "rating": 8.0,
                "formats": ["EPUB", "MOBI"],
                "publisher": "重庆出版社",
                "pubdate": datetime.datetime(2008, 1, 1),
                "isbn": "9787536692930",
                "languages": ["zho"],
                "comments": "地球往事三部曲",
            }
        ]

    def test_collects_custom_columns_and_item_fields_with_keyword_ids(self):
        item = _FakeItem(
            book_id=1,
            collector_id=7,
            scope="private",
            book_type="ebook",
            media_type="text",
            create_time=datetime.datetime(2026, 1, 2, 3, 4, 5),
        )
        session = self._session({Item.book_id: [(1,)], Item: [item]})
        db = _FakeDB(
            self._books(), custom_values={("#genre", 1): "科幻", ("#shelf", 1): ["A", "B"]}, custom_keys=("#genre", "#shelf")
        )
        data, columns = collect_export_data(session, db)
        self.assertEqual(db.ids, [1])
        book_columns = dict(columns)[BOOK_TABLE]
        self.assertEqual(book_columns[-2:], ["#genre", "#shelf"])
        self.assertIn(NOTES_TABLE, dict(columns))
        row = data[BOOK_TABLE][0]
        self.assertEqual(row["title"], "三体")
        self.assertEqual(row["authors"], "刘慈欣")
        self.assertEqual(row["format"], "EPUB, MOBI")
        self.assertEqual(row["publisher"], "重庆出版社")
        self.assertEqual(row["isbn"], "9787536692930")
        self.assertEqual(row["language"], "zho")
        self.assertEqual(row["comments"], "地球往事三部曲")
        self.assertEqual(row["collector_id"], 7)
        self.assertEqual(row["scope"], "private")
        self.assertEqual(row["book_type"], "ebook")
        self.assertEqual(row["media_type"], "text")
        self.assertEqual(row["create_time"], "2026-01-02 03:04:05")
        self.assertEqual(row["#genre"], "科幻")
        self.assertEqual(row["#shelf"], "A, B")

    def test_calibre_reads_happen_while_holding_lock(self):
        session = self._session({Item.book_id: [(1,)], Item: [_FakeItem(book_id=1)]})
        db = _FakeDB(self._books(), custom_values={("#genre", 1): "科幻"})
        lock = threading.Lock()
        db.lock = lock
        db.new_api.lock = lock
        collect_export_data(session, db, lock=lock)
        self.assertEqual(db.lock_states, [True])
        self.assertTrue(db.new_api.lock_states)
        self.assertTrue(all(db.new_api.lock_states))

    def test_calibre_failure_returns_empty_books_and_keeps_columns(self):
        session = self._session({Item.book_id: [(1,)], Item: [_FakeItem(book_id=1)]})
        db = _FakeDB(self._books(), fail=True)
        data, columns = collect_export_data(session, db)
        self.assertEqual(data[BOOK_TABLE], [])
        self.assertIn("#genre", dict(columns)[BOOK_TABLE])
        self.assertTrue(any(row["项目"] == "截断说明" for row in data[NOTES_TABLE]))

    def test_annotation_reply_hierarchy_and_book_list_entries(self):
        annotation = _FakeAnnotation(id=2, annotation_type="comment", root_id=1, reply_to_id=1, thread_id=1)
        entries = [_FakeBookListEntry(list_id=1, book_id=2), _FakeBookListEntry(list_id=1, book_id=1)]
        session = self._session(
            {
                Annotation: [annotation],
                PersonalBookList: [_FakeBookList()],
                PersonalBookListEntry: entries,
            }
        )
        data, columns = collect_export_data(session, None)
        row = data["批注与书评"][0]
        self.assertEqual((row["root_id"], row["reply_to_id"], row["thread_id"]), (1, 1, 1))
        self.assertIn("root_id", dict(columns)["批注与书评"])
        entries_columns = dict(columns)["书单条目"]
        self.assertEqual(entries_columns, ["list_id", "book_id"])
        self.assertEqual([entry["book_id"] for entry in data["书单条目"]], [2, 1])

    def test_row_cap_applies_to_queries_and_reports_in_notes(self):
        with mock.patch.object(data_export, "MAX_EXPORT_ROWS", 2):
            states = [_FakeReadingState(book_id=index, reader_id=1) for index in range(3)]
            session = self._session({ReadingState: states})
            data, columns = collect_export_data(session, None)
        self.assertEqual(len(data["阅读状态"]), 2)
        notes = {row["项目"]: row["内容"] for row in data[NOTES_TABLE]}
        self.assertEqual(notes["每表行数上限"], "2")
        self.assertIn("阅读状态", notes["截断说明"])
        reading_state_query = next(query for target, query in session.queries if target is ReadingState)
        self.assertEqual(reading_state_query.limit_value, 3)

    def test_collect_without_session_or_db_returns_empty_tables_and_notes(self):
        data, columns = collect_export_data(None, None)
        table_names = [table_name for table_name, _ in columns]
        self.assertEqual(table_names, [table_name for table_name, _ in EXPORT_COLUMNS] + [NOTES_TABLE])
        for table_name, table_columns in columns:
            for row in data[table_name]:
                for column in table_columns:
                    self.assertIn(column, row)
        notes = {row["项目"]: row["内容"] for row in data[NOTES_TABLE]}
        self.assertEqual(notes["每表行数上限"], str(MAX_EXPORT_ROWS))
        self.assertEqual(notes["单元格长度上限"], str(MAX_CELL_LENGTH))
        self.assertIn("站点时区", notes)
        # 空数据也能渲染出结构正确的文件。
        self.assertTrue(render_export("xlsx", data, columns).startswith(b"PK"))
        self.assertTrue(render_export("csv", data, columns).startswith(b"PK"))


class TestExportConcurrency(unittest.TestCase):
    def test_export_lock_is_exclusive_and_released(self):
        self.assertTrue(try_acquire_export())
        try:
            self.assertFalse(try_acquire_export())
        finally:
            release_export()
        self.assertTrue(try_acquire_export())
        release_export()


class TestCollectInThread(unittest.TestCase):
    class FakeSession:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    def test_collect_uses_independent_session_and_calibre_lock(self):
        from webserver.handlers import admin_export
        from webserver.handlers.base import BaseHandler

        session = self.FakeSession()
        db = object()
        captured = {}

        def fake_collect(*args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs
            return {BOOK_TABLE: []}, [(BOOK_TABLE, ["id"])]

        with mock.patch.object(admin_export, "collect_export_data", side_effect=fake_collect):
            result = admin_export._collect_in_thread({"SessionMaker": lambda: session}, db)
        self.assertEqual(result, ({BOOK_TABLE: []}, [(BOOK_TABLE, ["id"])]))
        self.assertEqual(captured["args"], (session, db))
        self.assertIs(captured["kwargs"]["lock"], BaseHandler._db_lock)
        self.assertTrue(session.closed)

    def test_collect_closes_session_when_collect_raises(self):
        from webserver.handlers import admin_export

        session = self.FakeSession()
        with mock.patch.object(admin_export, "collect_export_data", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                admin_export._collect_in_thread({"SessionMaker": lambda: session}, object())
        self.assertTrue(session.closed)


if __name__ == "__main__":
    unittest.main()
