#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

from unittest import mock

from tests.test_main import TestWithUserLogin
from tests.test_main import setUpModule as init
from webserver.services import autofill
from webserver.services.autofill import AutoFillService


def setUpModule():
    init()


def _make_mi(title, has_cover=False, cover_data=None, authors=("原作者",), isbn=None, publisher=None, comments="原简介"):
    from calibre.ebooks.metadata.book.base import Metadata

    mi = Metadata(title, list(authors))
    mi.comments = comments
    mi.has_cover = has_cover
    mi.cover_data = cover_data
    mi.isbn = isbn
    mi.publisher = publisher
    return mi


class AutoFillTestCase(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        self.service = AutoFillService()
        self.original_db = self.service.db
        self.service.db = mock.MagicMock()
        # 插件运行时与写库路径都需要 session，测试里用 mock 会话代替真实业务库连接
        session_patcher = mock.patch.object(AutoFillService, "session_maker", mock.MagicMock())
        session_patcher.start()
        self.addCleanup(session_patcher.stop)

    def tearDown(self):
        self.service.db = self.original_db
        super().tearDown()

    def _make_mi(self, *args, **kwargs):
        return _make_mi(*args, **kwargs)


class TestAutoFillKeepCover(AutoFillTestCase):
    @mock.patch.object(AutoFillService, "plugin_search_best_book_info")
    def test_keeps_original_cover_when_option_enabled(self, mock_search):
        mi = self._make_mi("原书名", has_cover=True, cover_data=("jpg", b"old-cover"))
        refer_mi = self._make_mi("原书名", has_cover=True, cover_data=("jpg", b"wrong-cover"), authors=["原作者", "合著者"])
        refer_mi.comments = "新简介"
        mock_search.return_value = refer_mi

        with mock.patch.dict("webserver.services.autofill.CONF", {"auto_fill_keep_cover": True}):
            ok = self.service.do_fill_metadata(1, mi)

        self.assertTrue(ok)
        # 封面保持原样，未被抓取到的错误封面覆盖
        self.assertEqual(mi.cover_data, ("jpg", b"old-cover"))
        # 其它字段仍然被更新
        self.assertEqual(mi.comments, "新简介")
        self.assertEqual(mi.authors, ["原作者", "合著者"])

    @mock.patch.object(AutoFillService, "plugin_search_best_book_info")
    def test_overwrites_cover_when_option_disabled(self, mock_search):
        mi = self._make_mi("原书名", has_cover=True, cover_data=("jpg", b"old-cover"))
        refer_mi = self._make_mi("原书名", has_cover=True, cover_data=("jpg", b"wrong-cover"))
        mock_search.return_value = refer_mi

        with mock.patch.dict("webserver.services.autofill.CONF", {"auto_fill_keep_cover": False}):
            ok = self.service.do_fill_metadata(1, mi)

        self.assertTrue(ok)
        self.assertEqual(mi.cover_data, ("jpg", b"wrong-cover"))

    @mock.patch.object(AutoFillService, "plugin_search_best_book_info")
    def test_updates_other_metadata_when_no_cover_found_and_option_disabled(self, mock_search):
        # 无法获取封面时，不应放弃其余元数据（作者、简介等）的更新
        mi = self._make_mi("原书名", has_cover=False, cover_data=None)
        refer_mi = self._make_mi("原书名", has_cover=False, cover_data=None, authors=["原作者", "合著者"])
        refer_mi.comments = "新简介"
        mock_search.return_value = refer_mi

        with mock.patch.dict("webserver.services.autofill.CONF", {"auto_fill_keep_cover": False}):
            ok = self.service.do_fill_metadata(1, mi)

        self.assertTrue(ok)
        self.assertEqual(mi.comments, "新简介")
        self.assertEqual(mi.authors, ["原作者", "合著者"])
        self.assertFalse(mi.has_cover and mi.cover_data and mi.cover_data[1])

    @mock.patch.object(AutoFillService, "plugin_search_best_book_info")
    def test_keeps_existing_cover_when_no_cover_found(self, mock_search):
        # 书籍原本已有封面，抓取结果没有封面时，不应清空原有封面
        mi = self._make_mi("原书名", has_cover=True, cover_data=("jpg", b"old-cover"))
        refer_mi = self._make_mi("原书名", has_cover=False, cover_data=None)
        refer_mi.comments = "新简介"
        mock_search.return_value = refer_mi

        with mock.patch.dict("webserver.services.autofill.CONF", {"auto_fill_keep_cover": False}):
            ok = self.service.do_fill_metadata(1, mi)

        self.assertTrue(ok)
        self.assertEqual(mi.comments, "新简介")
        self.assertEqual(mi.cover_data, ("jpg", b"old-cover"))


class TestAutoFillCandidateValidation(AutoFillTestCase):
    """自动补全会整体覆盖现有元数据，候选对不上时必须一条都不写（talebook#404）。"""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(autofill, "set_metadata_preserving_external_paths")
        self.set_external_metadata = patcher.start()
        self.addCleanup(patcher.stop)

    def _fill(self, mi, refer_mi):
        with (
            mock.patch.object(AutoFillService, "plugin_search_best_book_info", return_value=refer_mi),
            mock.patch.dict("webserver.services.autofill.CONF", {"auto_fill_keep_cover": False}),
        ):
            return self.service.do_fill_metadata(7, mi)

    def test_rejects_candidate_with_different_title(self):
        mi = self._make_mi("难道我是神", authors=["熊狼狗"])
        refer_mi = self._make_mi("余华杂文集", authors=["余华"])

        self.assertFalse(self._fill(mi, refer_mi))
        self.assertEqual(mi.title, "难道我是神")
        self.assertEqual(mi.authors, ["熊狼狗"])
        self.assertEqual(mi.comments, "原简介")
        self.set_external_metadata.assert_not_called()

    def test_rejects_candidate_with_conflicting_author(self):
        # 同名不同作者：不能把别人的版本写进来
        mi = self._make_mi("中国通史", authors=["吕思勉"])
        refer_mi = self._make_mi("中国通史", authors=["傅乐成"])

        self.assertFalse(self._fill(mi, refer_mi))
        self.assertEqual(mi.authors, ["吕思勉"])
        self.set_external_metadata.assert_not_called()

    def test_rejects_candidate_with_conflicting_isbn(self):
        mi = self._make_mi("中国通史", authors=["佚名"], isbn="9787115420533")
        refer_mi = self._make_mi("中国通史", authors=["佚名"], isbn="9787500000000")

        self.assertFalse(self._fill(mi, refer_mi))
        self.set_external_metadata.assert_not_called()

    def test_matches_title_with_bracket_suffix(self):
        # 带括号的书名与去掉括号的候选是同一本书
        mi = self._make_mi("难道我是神（全两册）", authors=["熊狼狗"])
        refer_mi = self._make_mi("难道我是神", authors=["熊狼狗"], comments="正确的简介")

        self.assertTrue(self._fill(mi, refer_mi))
        self.assertEqual(mi.comments, "正确的简介")
        self.assertEqual(mi.title, "难道我是神（全两册）")
        self.set_external_metadata.assert_called_once()

    def test_matches_isbn_with_separators(self):
        mi = self._make_mi("中国通史", authors=["佚名"], isbn="978-7-115-42053-3")
        refer_mi = self._make_mi("中国通史", authors=["佚名"], isbn="9787115420533", comments="新简介")

        self.assertTrue(self._fill(mi, refer_mi))
        self.assertEqual(mi.comments, "新简介")

    def test_writes_when_title_and_author_match(self):
        mi = self._make_mi("寂静杀戮", authors=["熊狼狗"], isbn=None)
        refer_mi = self._make_mi("寂静杀戮", authors=["熊狼狗"], comments="新简介")

        self.assertTrue(self._fill(mi, refer_mi))
        self.assertEqual(mi.comments, "新简介")
        self.set_external_metadata.assert_called_once()


class TestBestCandidate(AutoFillTestCase):
    """候选选择：标题必须匹配，作者/ISBN 冲突或同名歧义时宁可不写。"""

    def _pick(self, records, mi):
        return self.service._best_candidate(records, mi, lambda method, *args: None)

    def test_rejects_unconfirmed_ties_and_partial_names(self):
        unknown = self._make_mi("Book", authors=["N/A"])
        named = self._make_mi("Book", authors=["Johannes"])
        self.assertIs(self._pick([named], unknown), named)
        self.assertIsNone(self._pick([unknown, self._make_mi("Book", authors=["佚名"])], unknown))
        self.assertIsNone(self._pick([named], self._make_mi("Book", authors=["Ann"])))

    def test_equivalent_isbn_and_provider_identity(self):
        from webserver.plugins.meta.douban_v2 import api as douban
        from webserver.plugins.meta.neodb import api as neodb

        local = self._make_mi("Book", authors=["佚名"], isbn="0-306-40615-2")
        same = self._make_mi("Book", authors=["佚名"], isbn="9780306406157")
        self.assertIs(self._pick([same], local), same)
        item = {"title": "Book", "isbn": "9787115420533"}
        for build in (
            lambda data: douban.build_metadata(data, "", isbn=local.isbn),
            lambda data: neodb.build_metadata(data, isbn=local.isbn),
        ):
            self.assertEqual(build(item).isbn, item["isbn"])
            self.assertIsNone(self._pick([build(item)], local))
            self.assertFalse(build({"title": "Book"}).isbn)

    def test_picks_matching_candidate_over_first_result(self):
        mi = self._make_mi("难道我是神", authors=["熊狼狗"])
        wrong = self._make_mi("余华杂文集", authors=["余华"])
        right = self._make_mi("难道我是神", authors=["熊狼狗"])

        self.assertIs(self._pick([wrong, right], mi), right)

    def test_returns_none_when_no_candidate_matches(self):
        mi = self._make_mi("难道我是神", authors=["熊狼狗"])
        wrong = self._make_mi("他人即地狱", authors=["某某"])

        self.assertIsNone(self._pick([wrong], mi))

    def test_prefers_candidate_with_matching_author(self):
        mi = self._make_mi("中国通史", authors=["吕思勉"])
        other_author = self._make_mi("中国通史", authors=["傅乐成"])
        same_author = self._make_mi("中国通史", authors=["吕思勉"])

        self.assertIs(self._pick([other_author, same_author], mi), same_author)

    def test_returns_none_for_ambiguous_same_title_candidates(self):
        # 本地书没有可用作者，两个同名候选作者互不一致：无法判定是哪一本
        mi = self._make_mi("中国通史", authors=["佚名"])
        first = self._make_mi("中国通史", authors=["吕思勉"])
        second = self._make_mi("中国通史", authors=["傅乐成"])

        self.assertIsNone(self._pick([first, second], mi))

    def test_accepts_same_title_candidates_sharing_author(self):
        mi = self._make_mi("中国通史", authors=["佚名"])
        first = self._make_mi("中国通史", authors=["吕思勉"])
        second = self._make_mi("中国通史", authors=["吕思勉", "某整理者"])

        self.assertIs(self._pick([first, second], mi), first)

    def test_fetches_cover_for_selected_candidate(self):
        mi = self._make_mi("难道我是神", authors=["熊狼狗"])
        right = self._make_mi("难道我是神", authors=["熊狼狗"])
        right.cover_url = "https://example.com/cover.jpg"
        calls = []

        def call(method, *args):
            calls.append((method, args))
            return ("jpg", b"cover")

        best = self.service._best_candidate([right], mi, call)

        self.assertIs(best, right)
        self.assertEqual(best.cover_data, ("jpg", b"cover"))
        self.assertEqual(calls, [("get_cover", ("https://example.com/cover.jpg",))])


class TestSearchBestBookInfo(AutoFillTestCase):
    def test_tries_next_source_when_first_source_has_no_reliable_match(self):
        mi = self._make_mi("难道我是神", authors=["熊狼狗"])
        wrong = self._make_mi("余华杂文集", authors=["余华"])
        right = self._make_mi("难道我是神", authors=["熊狼狗"])
        units = [
            {"plugin_key": "talebook.meta.douban-v2", "call": lambda method, *args: [wrong]},
            {"plugin_key": "talebook.meta.calibre", "call": lambda method, *args: [right]},
        ]

        with (
            mock.patch.object(autofill, "ensure_runtime_installations"),
            mock.patch.object(autofill, "PluginRuntime") as runtime_cls,
        ):
            runtime_cls.return_value.connections_for.return_value = ["connection-1", "connection-2"]
            runtime_cls.return_value.prepare_read.return_value = (units, {})
            result = self.service.plugin_search_best_book_info(mi)

        self.assertIs(result, right)

    def test_returns_none_when_no_source_has_a_reliable_match(self):
        mi = self._make_mi("难道我是神", authors=["熊狼狗"])
        wrong = self._make_mi("余华杂文集", authors=["余华"])
        units = [{"plugin_key": "talebook.meta.douban-v2", "call": lambda method, *args: [wrong]}]

        with (
            mock.patch.object(autofill, "ensure_runtime_installations"),
            mock.patch.object(autofill, "PluginRuntime") as runtime_cls,
        ):
            runtime_cls.return_value.connections_for.return_value = ["connection-1"]
            runtime_cls.return_value.prepare_read.return_value = (units, {})
            result = self.service.plugin_search_best_book_info(mi)

        self.assertIsNone(result)
