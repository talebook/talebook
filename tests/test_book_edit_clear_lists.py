#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""书籍编辑页清空全部标签/作者的回归测试。

前端在标签或作者为空数组时会发送 ``["__DELETE__"]``；后端必须把它当作清空
处理，而不是原样保留旧值。
"""

import json
from unittest import mock

from calibre.utils.localization import _ as calibre_text

from tests.test_main import BID_EPUB, TestWithUserLogin
from tests.test_main import setUpModule as init


def setUpModule():
    init()


class TestBookEditClearLists(TestWithUserLogin):
    def edit_book(self, body):
        return self.json(
            f"/api/book/{BID_EPUB}/edit",
            method="POST",
            body=json.dumps(body),
        )

    def test_delete_marker_clears_all_tags_and_authors(self):
        legacy = self._app.settings["legacy"]
        with (
            mock.patch.object(legacy, "set_metadata") as set_metadata,
            mock.patch.object(legacy, "set_tags") as set_tags,
        ):
            result = self.edit_book({"tags": ["__DELETE__"], "authors": ["__DELETE__"]})

        self.assertEqual(result["err"], "ok")
        # Calibre 的 set_metadata 会把空 tags 视为 null 而跳过，必须单独调用 set_tags 清空。
        set_tags.assert_called_once_with(BID_EPUB, [])
        mi = set_metadata.call_args[0][1]
        self.assertEqual(list(mi.tags), [])
        self.assertEqual(list(mi.authors), [])

    def test_empty_arrays_clear_all_tags_and_authors(self):
        legacy = self._app.settings["legacy"]
        with (
            mock.patch.object(legacy, "set_metadata") as set_metadata,
            mock.patch.object(legacy, "set_tags") as set_tags,
        ):
            result = self.edit_book({"tags": [], "authors": []})

        self.assertEqual(result["err"], "ok")
        set_tags.assert_called_once_with(BID_EPUB, [])
        mi = set_metadata.call_args[0][1]
        self.assertEqual(list(mi.tags), [])
        self.assertEqual(list(mi.authors), [])

    def test_delete_marker_for_other_fields_is_unchanged(self):
        legacy = self._app.settings["legacy"]
        with (
            mock.patch.object(legacy, "set_metadata") as set_metadata,
            mock.patch.object(legacy, "set_tags") as set_tags,
        ):
            result = self.edit_book(
                {
                    "publisher": "__DELETE__",
                    "series": ["__DELETE__"],
                    "comments": "__DELETE__",
                    "tags": ["小说"],
                    "authors": ["加西亚·马尔克斯"],
                }
            )

        self.assertEqual(result["err"], "ok")
        set_tags.assert_not_called()
        mi = set_metadata.call_args[0][1]
        self.assertEqual(mi.publisher, " ")
        self.assertEqual(mi.series, " ")
        self.assertEqual(mi.comments, " ")
        self.assertEqual(list(mi.tags), ["小说"])
        self.assertEqual(list(mi.authors), ["加西亚·马尔克斯"])


class TestBookEditClearTagsPersisted(TestWithUserLogin):
    def test_cleared_tags_are_persisted(self):
        legacy = self._app.settings["legacy"]
        cache = self._app.settings["cache"]
        original_tags = list(cache.get_metadata(BID_EPUB).tags)
        self.assertTrue(original_tags, "测试书籍应带有标签")
        try:
            result = self.json(
                f"/api/book/{BID_EPUB}/edit",
                method="POST",
                body=json.dumps({"tags": ["__DELETE__"]}),
            )

            self.assertEqual(result["err"], "ok")
            self.assertEqual(list(cache.get_metadata(BID_EPUB).tags), [])
            self.assertEqual(self.json(f"/api/book/{BID_EPUB}")["book"]["tags"], [])
        finally:
            legacy.set_tags(BID_EPUB, original_tags)
            self.assertEqual(list(cache.get_metadata(BID_EPUB).tags), original_tags)

    def test_cleared_authors_fall_back_to_unknown(self):
        legacy = self._app.settings["legacy"]
        cache = self._app.settings["cache"]
        original_mi = cache.get_metadata(BID_EPUB)
        original_authors = list(original_mi.authors)
        self.assertTrue(original_authors, "测试书籍应带有作者")
        try:
            result = self.json(
                f"/api/book/{BID_EPUB}/edit",
                method="POST",
                body=json.dumps({"authors": ["__DELETE__"]}),
            )

            self.assertEqual(result["err"], "ok")
            authors = list(cache.get_metadata(BID_EPUB).authors)
            # Calibre 的写入层强制至少一个作者，清空后落为 Unknown 占位。
            self.assertEqual(authors, [calibre_text("Unknown")])
            self.assertEqual(self.json(f"/api/book/{BID_EPUB}")["book"]["authors"], authors)
        finally:
            legacy.set_metadata(BID_EPUB, original_mi)
            self.assertEqual(list(cache.get_metadata(BID_EPUB).authors), original_authors)
