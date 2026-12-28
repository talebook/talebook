#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""丛书卷序的解析、排序、警告与编辑接口回归测试。"""

import json
import unittest
from unittest import mock
from urllib.parse import quote

from webserver.services.series_index import (
    SERIES_INDEX_DEFAULT,
    InvalidSeriesIndex,
    book_series_index,
    parse_series_index,
    series_index_warnings,
    sort_series_books,
)


class TestSeriesIndexParsing(unittest.TestCase):
    def test_accepts_numbers_and_numeric_strings(self):
        self.assertEqual(parse_series_index(0), 0.0)
        self.assertEqual(parse_series_index(2), 2.0)
        self.assertEqual(parse_series_index(" 2.5 "), 2.5)
        self.assertEqual(parse_series_index(0.5), 0.5)

    def test_empty_values_reset_to_default_marker(self):
        for value in ("", "  ", None, "__DELETE__", ["__DELETE__"]):
            with self.subTest(value=value):
                self.assertIsNone(parse_series_index(value))

    def test_rejects_invalid_values(self):
        for value in ("abc", 10**400, -0.1, "-1", "NaN", "Infinity", float("nan"), True, [], [1], {}):
            with self.subTest(value=value), self.assertRaises(InvalidSeriesIndex):
                parse_series_index(value)

    def test_book_series_index_ignores_missing_series_or_invalid_values(self):
        self.assertIsNone(book_series_index({"series": None, "series_index": 2}))
        self.assertIsNone(book_series_index({"series": "S", "series_index": None}))
        self.assertIsNone(book_series_index({"series": "S", "series_index": "bad"}))
        self.assertIsNone(book_series_index({"series": "S", "series_index": -1}))
        self.assertEqual(book_series_index({"series": "S", "series_index": 2.5}), 2.5)
        self.assertEqual(book_series_index({"series": "S", "series_index": "3"}), 3.0)


class TestSeriesIndexOrdering(unittest.TestCase):
    def books(self):
        return [
            {"id": 1, "title": "乙", "series": "S", "series_index": None, "pubdate": "2020-01-01"},
            {"id": 2, "title": "甲", "series": "S", "series_index": 2.0, "pubdate": "2022-01-01"},
            {"id": 3, "title": "丙", "series": "S", "series_index": 0.5, "pubdate": "2019-01-01"},
            {"id": 4, "title": "丁", "series": "S", "series_index": "bad", "pubdate": None},
        ]

    def test_default_sort_by_series_index_with_missing_last(self):
        result = sort_series_books(self.books())
        self.assertEqual([book["id"] for book in result[:2]], [3, 2])
        self.assertEqual({book["id"] for book in result[2:]}, {1, 4})

    def test_title_and_pubdate_sorts_and_invalid_mode_fallback(self):
        result = sort_series_books(self.books(), "title")
        self.assertEqual([book["id"] for book in result], [4, 3, 1, 2])
        result = sort_series_books(self.books(), "pubdate")
        self.assertEqual([book["id"] for book in result[:3]], [2, 1, 3])
        self.assertEqual(result[-1]["id"], 4)
        self.assertEqual([book["id"] for book in sort_series_books(self.books(), "unknown")[:2]], [3, 2])

    def test_warnings_report_missing_and_duplicate_indexes(self):
        books = self.books() + [{"id": 5, "title": "戊", "series": "S", "series_index": 2.0}]
        warnings = series_index_warnings(books[-1:] + books[:-1])
        self.assertEqual(warnings["missing"], [1, 4])
        self.assertEqual(warnings["duplicates"], [{"index": 2.0, "book_ids": [2, 5]}])


try:
    from calibre.ebooks.metadata.book.base import Metadata

    from tests.test_main import BID_EPUB, TestWithUserLogin
    from tests.test_main import setUpModule as init
except ImportError:  # 本地无 Calibre 时可运行纯逻辑测试
    Metadata = None
    BID_EPUB = None


if Metadata is not None:

    def setUpModule():
        init()

    class TestSeriesIndexEdit(TestWithUserLogin):
        def edit_book(self, body):
            return self.json(f"/api/book/{BID_EPUB}/edit", method="POST", body=json.dumps(body))

        def test_invalid_series_index_returns_error_without_write(self):
            legacy = self._app.settings["legacy"]
            for value in ("abc", -1, "NaN", "Infinity", True, [1]):
                with self.subTest(value=value), mock.patch.object(legacy, "set_metadata") as set_metadata:
                    result = self.edit_book({"series_index": value})
                    self.assertEqual(result["err"], "params.series_index.invalid")
                    set_metadata.assert_not_called()

        def test_rejects_series_index_without_series(self):
            legacy = self._app.settings["legacy"]
            metadata = Metadata("无丛书", ["作者"])
            metadata.series = ""
            metadata.series_index = 1.0
            with (
                mock.patch.object(legacy, "get_metadata", return_value=metadata),
                mock.patch.object(legacy, "set_metadata") as set_metadata,
            ):
                result = self.edit_book({"series_index": 2})
            self.assertEqual(result["err"], "params.series_index.invalid")
            set_metadata.assert_not_called()

        def test_edit_accepts_decimal_and_zero(self):
            legacy = self._app.settings["legacy"]
            with mock.patch.object(legacy, "set_metadata") as set_metadata:
                result = self.edit_book({"series": "测试丛书", "series_index": "2.5"})
                self.assertEqual(result["err"], "ok")
                mi = set_metadata.call_args[0][1]
                self.assertEqual(mi.series, "测试丛书")
                self.assertEqual(mi.series_index, 2.5)

                result = self.edit_book({"series": "测试丛书", "series_index": 0})
                self.assertEqual(result["err"], "ok")
                mi = set_metadata.call_args[0][1]
                self.assertEqual(mi.series_index, 0.0)

        def test_empty_and_delete_reset_to_default(self):
            legacy = self._app.settings["legacy"]
            for value in ("", "__DELETE__", ["__DELETE__"]):
                with self.subTest(value=value), mock.patch.object(legacy, "set_metadata") as set_metadata:
                    result = self.edit_book({"series_index": value})
                    self.assertEqual(result["err"], "ok")
                    self.assertEqual(set_metadata.call_args[0][1].series_index, SERIES_INDEX_DEFAULT)

        def test_clearing_series_resets_index(self):
            legacy = self._app.settings["legacy"]
            with mock.patch.object(legacy, "set_metadata") as set_metadata:
                result = self.edit_book({"series": "__DELETE__"})
                self.assertEqual(result["err"], "ok")
                mi = set_metadata.call_args[0][1]
                self.assertEqual(mi.series, " ")
                self.assertEqual(mi.series_index, SERIES_INDEX_DEFAULT)

        def test_persisted_series_index_is_returned_by_book_api(self):
            legacy = self._app.settings["legacy"]
            original = legacy.get_metadata(BID_EPUB, index_is_id=True)
            original_series = original.series
            original_index = original.series_index
            try:
                result = self.edit_book({"series": original_series, "series_index": "2.5"})
                self.assertEqual(result["err"], "ok")
                book = self.json(f"/api/book/{BID_EPUB}")["book"]
                self.assertEqual(book["series_index"], 2.5)
            finally:
                restore = legacy.get_metadata(BID_EPUB, index_is_id=True)
                restore.series = original_series
                restore.series_index = original_index
                legacy.set_metadata(BID_EPUB, restore)

    class TestSeriesIndexMeta(TestWithUserLogin):
        SERIES_NAME = None

        def test_series_detail_sorted_and_warnings(self):
            legacy = self._app.settings["legacy"]
            book_ids = [1, 2, 3]
            first = legacy.get_metadata(book_ids[0], index_is_id=True)
            series_name = first.series
            originals = {}
            for book_id in book_ids:
                mi = legacy.get_metadata(book_id, index_is_id=True)
                originals[book_id] = (mi.series, mi.series_index)
            try:
                for book_id, index in ((1, 3.0), (2, 0.5), (3, 1.25)):
                    mi = legacy.get_metadata(book_id, index_is_id=True)
                    mi.series = series_name
                    mi.series_index = index
                    legacy.set_metadata(book_id, mi)

                url = f"/api/series/{quote(series_name)}"
                result = self.json(url)
                self.assertEqual(result["err"], "ok")
                self.assertEqual(result["sort"], "series_index")
                self.assertEqual([book["id"] for book in result["books"]], [2, 3, 1])
                self.assertEqual(result["books"][0]["series_index"], 0.5)
                self.assertEqual(result["series_index_warnings"], {"missing": [], "duplicates": []})

                mi = legacy.get_metadata(2, index_is_id=True)
                mi.series_index = 3.0
                legacy.set_metadata(2, mi)
                result = self.json(url)
                self.assertEqual(result["series_index_warnings"]["duplicates"], [{"index": 3.0, "book_ids": [1, 2]}])

                result = self.json(url + "?sort=title")
                self.assertEqual(result["sort"], "title")
                # 其他测试会更改示例书名，用当前书库的书名独立计算预期顺序。
                titles = {bid: legacy.get_metadata(bid, index_is_id=True).title for bid in book_ids}
                expected = sorted(book_ids, key=lambda bid: (titles[bid].casefold(), bid))
                self.assertEqual([book["id"] for book in result["books"]], expected)
            finally:
                for book_id, (series, index) in originals.items():
                    mi = legacy.get_metadata(book_id, index_is_id=True)
                    mi.series = series
                    mi.series_index = index
                    legacy.set_metadata(book_id, mi)
