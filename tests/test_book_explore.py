#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Integration tests for the book exploration API (dims + related books)."""

import json
import urllib.parse
from unittest import mock

from tests.test_main import (
    BID_AZW3,
    BID_EPUB,
    BID_MOBI,
    TestWithUserLogin,
    get_db,
    temporary_book_scope,
)
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler
from webserver.models import Item, Reader, ReadingState


# tests/cases 书库里的固定关系：book 3（安徒生童话）与 book 9、10 同属「译文名著文库」，
# 出版社同为「上海译文出版社」；book 5、13 与它同为「童话」标签。
RELATED_BY_SERIES = {9, 10}
RELATED_BY_PUBLISHER = {9, 10}
RELATED_BY_TAG = {5, 13}

# tests/cases/users.db 里 1 号是管理员，按 spec/书籍.md 的可见性口径能看到全部私藏书；
# 验证据可见性过滤时需要切到普通读者身份，否则测的仍然是管理员口径。
ADMIN_ID = 1
OTHER_READER_ID = 2
THIRD_READER_ID = 3


def setUpModule():
    init()


def Q(value):
    return urllib.parse.quote(str(value).encode("UTF-8"))


class TestBookExplore(TestWithUserLogin):
    def dimensions(self, book_id=BID_MOBI):
        return self.json("/api/book/%d/explore" % book_id)

    def related(self, dimension, value, book_id=BID_MOBI, **params):
        query = {"value": value}
        query.update(params)
        url = "/api/book/%d/explore/%s?%s" % (book_id, dimension, "&".join("%s=%s" % (k, Q(v)) for k, v in query.items()))
        return self.json(url)

    def as_reader(self, user_id):
        return mock.patch.object(BaseHandler, "user_id", return_value=user_id)

    def as_guest(self):
        return self.as_reader(None)

    def dimension_map(self, payload):
        self.assertEqual(payload["err"], "ok", payload)
        return {item["key"]: item for item in payload["dimensions"]}

    def test_dimensions_come_from_the_current_book(self):
        dims = self.dimension_map(self.dimensions())
        self.assertEqual(sorted(dims), ["author", "publisher", "series", "tag"])
        self.assertTrue(all(item["label"] for item in dims.values()))
        self.assertEqual([item["value"] for item in dims["author"]["values"]], ["安徒生"])
        self.assertEqual([item["value"] for item in dims["publisher"]["values"]], ["上海译文出版社"])
        self.assertEqual([item["value"] for item in dims["series"]["values"]], ["译文名著文库"])
        for item in dims["author"]["values"] + dims["publisher"]["values"] + dims["series"]["values"]:
            self.assertNotEqual(item["value"], "安徒生童话")
        tags = {item["value"] for item in dims["tag"]["values"]}
        self.assertIn("童话", tags)
        self.assertIn("外国文学", tags)

    def test_related_books_exclude_the_current_book(self):
        for dimension, value, expected in (
            ("series", "译文名著文库", RELATED_BY_SERIES),
            ("publisher", "上海译文出版社", RELATED_BY_PUBLISHER),
            ("tag", "童话", RELATED_BY_TAG),
            ("author", "安徒生", set()),
        ):
            with self.subTest(dimension=dimension):
                payload = self.related(dimension, value)
                self.assertEqual(payload["err"], "ok", payload)
                ids = {book["id"] for book in payload["books"]}
                self.assertEqual(ids, expected)
                self.assertNotIn(BID_MOBI, ids)
                self.assertEqual(payload["total"], len(expected))
                self.assertFalse(payload["has_more"])
                self.assertEqual(payload["value"], value)
                for book in payload["books"]:
                    for field in ("id", "title", "authors", "author", "img", "thumb"):
                        self.assertIn(field, book)

    def test_dimension_counts_ignore_the_current_book(self):
        dims = self.dimension_map(self.dimensions())
        series = {item["value"]: item["count"] for item in dims["series"]["values"]}
        self.assertEqual(series["译文名著文库"], len(RELATED_BY_SERIES))
        self.assertEqual(dims["series"]["total"], len(RELATED_BY_SERIES))
        tag_counts = {item["value"]: item["count"] for item in dims["tag"]["values"]}
        self.assertEqual(tag_counts["童话"], len(RELATED_BY_TAG))

    def test_pagination_is_stable_and_capped(self):
        first = self.related("tag", "外国文学", size=2, start=0)
        self.assertEqual(first["err"], "ok", first)
        self.assertEqual(len(first["books"]), 2)
        self.assertEqual(first["total"], 4)
        self.assertTrue(first["has_more"])
        second = self.related("tag", "外国文学", size=2, start=2)
        self.assertEqual(len(second["books"]), 2)
        self.assertFalse(second["has_more"])
        first_ids = [book["id"] for book in first["books"]]
        second_ids = [book["id"] for book in second["books"]]
        self.assertEqual(set(first_ids + second_ids), {1, 9, 10, 13})
        self.assertEqual(len(set(first_ids + second_ids)), 4)

        capped = self.related("tag", "外国文学", size=1000)
        self.assertEqual(capped["err"], "ok", capped)
        self.assertEqual(capped["size"], 60)
        overlap = self.related("tag", "外国文学", size=2, start=1)
        self.assertEqual([book["id"] for book in overlap["books"]], (first_ids + second_ids)[1:3])

    def test_private_books_are_filtered_from_results_and_counts(self):
        # 他人私藏：收藏者是 THIRD_READER_ID，当前访问者是普通读者 OTHER_READER_ID。
        with (
            temporary_book_scope(9, "private", collector_id=THIRD_READER_ID),
            temporary_book_scope(10, "private", collector_id=THIRD_READER_ID),
            self.as_reader(OTHER_READER_ID),
        ):
            dims = self.dimension_map(self.dimensions())
            series = {item["value"]: item["count"] for item in dims["series"]["values"]}
            self.assertEqual(series["译文名著文库"], 0)
            self.assertEqual(dims["series"]["total"], 0)
            payload = self.related("series", "译文名著文库")
            self.assertEqual(payload["err"], "ok", payload)
            self.assertEqual(payload["books"], [])
            self.assertEqual(payload["total"], 0)
            self.assertNotIn("译文名著文库", json.dumps(payload["books"], ensure_ascii=False))

            guest_dims_payload = None
            with self.as_guest():
                guest_dims_payload = self.dimensions()
            guest_series = {item["value"]: item["count"] for item in self.dimension_map(guest_dims_payload)["series"]["values"]}
            self.assertEqual(guest_series["译文名著文库"], 0)

    def test_owner_keeps_their_own_private_books(self):
        with temporary_book_scope(9, "private", collector_id=OTHER_READER_ID):
            with self.as_reader(OTHER_READER_ID):
                payload = self.related("series", "译文名著文库")
                self.assertEqual(payload["err"], "ok", payload)
                self.assertEqual({book["id"] for book in payload["books"]}, RELATED_BY_SERIES)
                dims = self.dimension_map(self.dimensions())
                series = {item["value"]: item["count"] for item in dims["series"]["values"]}
                self.assertEqual(series["译文名著文库"], len(RELATED_BY_SERIES))

    def test_admin_sees_other_readers_private_books(self):
        self.assertTrue(get_db().get(Reader, ADMIN_ID).is_admin())
        with temporary_book_scope(9, "private", collector_id=OTHER_READER_ID):
            payload = self.related("series", "译文名著文库")
            self.assertEqual(payload["err"], "ok", payload)
            self.assertEqual({book["id"] for book in payload["books"]}, RELATED_BY_SERIES)

    def test_guest_sees_only_public_books(self):
        with temporary_book_scope(9, "private", collector_id=OTHER_READER_ID):
            with self.as_guest():
                payload = self.related("series", "译文名著文库")
                self.assertEqual(payload["err"], "ok", payload)
                self.assertEqual({book["id"] for book in payload["books"]}, {10})
                dims = self.dimension_map(self.dimensions())
                series = {item["value"]: item["count"] for item in dims["series"]["values"]}
                self.assertEqual(series["译文名著文库"], 1)

    def test_inaccessible_book_reports_structured_error(self):
        with temporary_book_scope(BID_MOBI, "private", collector_id=THIRD_READER_ID), self.as_reader(OTHER_READER_ID):
            payload = self.dimensions()
            self.assertEqual(payload["err"], "book.not_found")
            self.assertTrue(payload["msg"])
            related = self.related("series", "译文名著文库")
            self.assertEqual(related["err"], "book.not_found")

    def test_missing_book_and_invalid_parameters(self):
        self.assertEqual(self.json("/api/book/9999/explore")["err"], "book.not_found")
        self.assertEqual(self.json("/api/book/9999/explore/series?value=x")["err"], "book.not_found")
        self.assertEqual(self.related("unknown", "x")["err"], "params.dimension.invalid")
        self.assertEqual(self.related("series", "")["err"], "params.value.required")
        self.assertEqual(self.related("series", "x" * 201)["err"], "params.value.too_long")
        self.assertEqual(self.related("series", "不存在的丛书")["err"], "params.value.invalid")
        for params in ({"start": "-1"}, {"size": "0"}, {"start": "abc"}, {"size": "1.5"}):
            with self.subTest(params=params):
                payload = self.related("series", "译文名著文库", **params)
                self.assertEqual(payload["err"], "params.pagination.invalid", payload)

    def test_exploration_is_read_only(self):
        session = get_db()
        with temporary_book_scope(BID_MOBI, "public", collector_id=1):
            session = get_db()
            before_item = session.get(Item, BID_MOBI)
            before_visits = before_item.count_visit if before_item else None
            before_downloads = before_item.count_download if before_item else None
            before_states = session.query(ReadingState).count()
            before_books = len(self.json("/api/library?size=100")["books"])

            self.dimensions()
            self.related("series", "译文名著文库")

            session = get_db()
            after_item = session.get(Item, BID_MOBI)
            self.assertEqual(after_item.count_visit if after_item else None, before_visits)
            self.assertEqual(after_item.count_download if after_item else None, before_downloads)
            self.assertEqual(session.query(ReadingState).count(), before_states)
            self.assertEqual(len(self.json("/api/library?size=100")["books"]), before_books)

    def test_dimensions_endpoint_is_not_shared_cached(self):
        with temporary_book_scope(9, "private", collector_id=OTHER_READER_ID):
            with self.as_guest():
                response = self.fetch("/api/book/%d/explore" % BID_MOBI)
                self.assertEqual(response.headers["Cache-Control"], "private, no-store")
                self.assertEqual(json.loads(response.body)["err"], "ok")

    def test_unrelated_book_is_explorable_too(self):
        # 另一本书（百年孤独）的维度同样只返回它自己的元数据值。
        dims = self.dimension_map(self.dimensions(BID_EPUB))
        self.assertEqual([item["value"] for item in dims["author"]["values"]], ["加西亚·马尔克斯"])
        self.assertEqual([item["value"] for item in dims["series"]["values"]], ["新经典文库：加西亚·马尔克斯作品"])
        self.assertEqual(dims["series"]["total"], 0)
        self.assertEqual(dims["author"]["total"], 0)
        self.assertGreater(dims["tag"]["total"], 0)
        azw3 = self.dimension_map(self.dimensions(BID_AZW3))
        self.assertEqual([item["value"] for item in azw3["series"]["values"]], ["麦肯锡学院"])
