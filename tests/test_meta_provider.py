#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
#
# 验证 NeoDB / 豆瓣V2 信息源 get_metadata_by_provider 的"应用选中条目"逻辑：
# 选择 refer 对话框中的结果后，应按 provider_value 重新匹配并构建完整元数据，
# 而不是直接返回本地原始 mi（否则 smart_update 等于用书自身覆盖自身）。

import json
from unittest import TestCase, mock

from webserver.plugins.meta.douban_v2 import plugin as douban_v2_plugin
from webserver.plugins.meta.douban_v2.plugin import DoubanV2MetaPlugin, DoubanV2Provider
from webserver.plugins.meta.neodb.plugin import NeodbMetaPlugin


class FakeMi:
    def __init__(self, title=None, isbn=None, cover_url=None, provider_value=None):
        self.title = title
        self.isbn = isbn
        self.cover_url = cover_url
        self.provider_value = provider_value


class TestNeodbProvider(TestCase):
    def test_search_returns_multiple_candidates(self):
        # 自动补全需要在同一来源的多条候选里按书名/作者筛选
        items = [{"url": "https://neodb.social/book/%d" % index, "title": "同名书"} for index in range(5)]
        with (
            mock.patch("webserver.plugins.meta.neodb.plugin.api.search", return_value=items) as m_search,
            mock.patch("webserver.plugins.meta.neodb.plugin.api.build_metadata", return_value=FakeMi(title="同名书")) as m_build,
        ):
            results = NeodbMetaPlugin().search(title="同名书")

        m_search.assert_called_once_with("同名书", max_count=5)
        self.assertEqual(m_build.call_count, 5)
        self.assertEqual(len(results), 5)

    @mock.patch("webserver.plugins.meta.neodb.plugin.api.build_metadata")
    @mock.patch("webserver.plugins.meta.neodb.plugin.api.search")
    def test_matches_provider_value(self, m_search, m_build):
        m_search.return_value = [
            {"url": "https://neodb.social/book/AAA", "title": "A"},
            {"url": "https://neodb.social/book/BBB", "title": "B"},
        ]
        m_build.return_value = "BUILT"
        mi = FakeMi(title="书名")
        result = NeodbMetaPlugin().get_metadata_by_provider("https://neodb.social/book/BBB", mi)
        self.assertEqual(result, "BUILT")
        m_search.assert_called_once_with("书名", max_count=10)
        # 用匹配到的第二个条目（而非首个）构建完整元数据
        self.assertEqual(m_build.call_args.args[0]["url"], "https://neodb.social/book/BBB")

    @mock.patch("webserver.plugins.meta.neodb.plugin.api.get_cover")
    @mock.patch("webserver.plugins.meta.neodb.plugin.api.build_metadata")
    @mock.patch("webserver.plugins.meta.neodb.plugin.api.search")
    def test_no_match_falls_back_to_cover(self, m_search, m_build, m_cover):
        m_search.return_value = [{"url": "https://neodb.social/book/AAA"}]
        m_cover.return_value = ("jpg", b"x")
        mi = FakeMi(title="书名", cover_url="http://c/cover.jpg")
        result = NeodbMetaPlugin().get_metadata_by_provider("https://neodb.social/book/ZZZ", mi)
        self.assertIs(result, mi)
        m_build.assert_not_called()
        self.assertEqual(mi.cover_data, ("jpg", b"x"))

    @mock.patch("webserver.plugins.meta.neodb.plugin.api.search")
    def test_prefers_isbn_query(self, m_search):
        m_search.return_value = []
        mi = FakeMi(title="书名", isbn="9787000000000")
        NeodbMetaPlugin().get_metadata_by_provider("x", mi)
        m_search.assert_called_once_with("9787000000000", max_count=10)


class TestDoubanV2Provider(TestCase):
    def test_search_returns_multiple_candidates(self):
        # 豆瓣搜索页本身返回多条，插件按 SEARCH_MAX_COUNT 多取几条供平台筛选
        items = [{"id": index, "title": "同名书"} for index in range(3)]
        with (
            mock.patch(
                "webserver.plugins.meta.douban_v2.plugin.api.search",
                return_value=(items, "http://search"),
            ) as m_search,
            mock.patch(
                "webserver.plugins.meta.douban_v2.plugin.api.build_metadata",
                return_value=FakeMi(title="同名书"),
            ) as m_build,
        ):
            results = DoubanV2MetaPlugin().search(title="同名书")

        m_search.assert_called_once_with("同名书", max_count=douban_v2_plugin.SEARCH_MAX_COUNT)
        self.assertEqual(m_build.call_count, len(items))
        self.assertEqual(len(results), len(items))

    @mock.patch("webserver.plugins.meta.douban_v2.plugin.api.build_metadata")
    @mock.patch("webserver.plugins.meta.douban_v2.plugin.api.search")
    def test_matches_by_id_via_isbn_search(self, m_search, m_build):
        m_search.return_value = ([{"id": 111}, {"id": 222}], "http://search")
        m_build.return_value = "BUILT"
        mi = FakeMi(title="标题", isbn="9787000000000")
        result = DoubanV2MetaPlugin().get_metadata_by_provider("222", mi)
        self.assertEqual(result, "BUILT")
        # 初次可能用 ISBN 搜到的条目，应按 ISBN 重搜而非仅按标题
        m_search.assert_called_once_with("9787000000000", max_count=10)
        self.assertEqual(m_build.call_args.args[0]["id"], 222)

    @mock.patch("webserver.plugins.meta.douban_v2.plugin.api.get_cover")
    @mock.patch("webserver.plugins.meta.douban_v2.plugin.api.build_metadata")
    @mock.patch("webserver.plugins.meta.douban_v2.plugin.api.search")
    def test_no_match_falls_back_to_cover(self, m_search, m_build, m_cover):
        m_search.return_value = ([{"id": 111}], "http://search")
        m_cover.return_value = ("jpg", b"x")
        mi = FakeMi(title="标题", cover_url="http://c.jpg")
        result = DoubanV2MetaPlugin().get_metadata_by_provider("999", mi)
        self.assertIs(result, mi)
        m_build.assert_not_called()
        self.assertEqual(mi.cover_data, ("jpg", b"x"))


class TestDoubanV2ProviderReferences(TestCase):
    """验证通用插件详情路径（_search/_fetch）：_fetch 只收到 external_id，没有原书 mi。

    talebook#1060：详情请求在这条路径下一直把 mi 当 None 传给
    get_metadata_by_provider，重搜 query 变空，直接返回 None，书籍页报
    "未获取到所选记录，请重新搜索"。provider_value 现在编码 isbn/title，
    让 _fetch 能在没有 mi 的情况下还原查询词。
    """

    def setUp(self):
        self.provider = DoubanV2Provider()
        self.search = self.enterContext(mock.patch("webserver.plugins.meta.douban_v2.plugin.api.search"))
        self.build = self.enterContext(mock.patch("webserver.plugins.meta.douban_v2.plugin.api.build_metadata"))

    def test_search_reference_round_trips_through_fetch(self):
        self.search.return_value = ([{"id": 222}], "http://search")
        self.build.side_effect = [
            FakeMi(title="标题", isbn="9787000000000", provider_value="222"),
            FakeMi(title="标题", isbn="9787000000000", provider_value="222"),
        ]

        records = self.provider.search_books({"title": "标题", "isbn": "9787000000000"}, {})
        self.assertEqual(len(records), 1)
        value = records[0]["provider_value"]
        self.assertTrue(value.startswith("douban_v2:v1:"))
        self.assertEqual(
            json.loads(value[len("douban_v2:v1:") :]),
            {"id": "222", "isbn": "9787000000000", "title": "标题"},
        )

        detail = self.provider.get_metadata(value, {})
        self.assertIsNotNone(detail)
        self.assertEqual(detail["title"], "标题")
        # 用还原出的 isbn 重搜，而不是只按标题（会漏掉 ISBN 搜到的条目）
        self.assertEqual(self.search.call_args.args[0], "9787000000000")

    def test_title_only_search_keeps_original_query_when_candidate_has_isbn(self):
        # 用户只按书名搜，豆瓣候选补出了 ISBN：重搜仍应使用原书名，而不是候选 ISBN。
        self.search.return_value = ([{"id": 333}], "http://search")
        self.build.side_effect = [
            FakeMi(title="候选标题", isbn="9787111111111", provider_value="333"),
            FakeMi(title="候选标题", isbn="9787111111111", provider_value="333"),
        ]

        records = self.provider.search_books({"title": "原书名"}, {})
        value = records[0]["provider_value"]
        self.assertEqual(
            json.loads(value[len("douban_v2:v1:") :]),
            {"id": "333", "isbn": None, "title": "原书名"},
        )

        detail = self.provider.get_metadata(value, {})
        self.assertIsNotNone(detail)
        self.assertEqual(self.search.call_args.args[0], "原书名")

    def test_isbn_only_reference_is_accepted(self):
        self.search.return_value = ([{"id": 444}], "http://search")
        self.build.return_value = FakeMi(title="标题", isbn="9787000000000", provider_value="444")
        value = 'douban_v2:v1:{"id":"444","isbn":"9787000000000","title":null}'
        self.assertIsNotNone(self.provider.get_metadata(value, {}))
        self.assertEqual(self.search.call_args.args[0], "9787000000000")

    def test_selected_item_missing_on_research_returns_not_found(self):
        # 重搜结果里没有所选 id：不能把查询占位对象包装成成功结果。
        self.search.return_value = ([{"id": 999}], "http://search")
        value = 'douban_v2:v1:{"id":"222","isbn":null,"title":"标题"}'
        self.assertIsNone(self.provider.get_metadata(value, {}))
        self.build.assert_not_called()

    def test_build_failure_on_research_returns_not_found(self):
        self.search.return_value = ([{"id": 222}], "http://search")
        self.build.side_effect = RuntimeError("boom")
        value = 'douban_v2:v1:{"id":"222","isbn":null,"title":"标题"}'
        self.assertIsNone(self.provider.get_metadata(value, {}))

    def test_legacy_and_malformed_references_require_a_new_search_without_http(self):
        for value in (
            "222",
            "douban_v2:v2:{}",
            "douban_v2:v1:[]",
            "douban_v2:v1:{",
            '{"id":"222","isbn":"","title":"标题"}',
            'douban_v2:v1:{"id":222,"isbn":"","title":"标题"}',
            'douban_v2:v1:{"id":"222","isbn":"","title":""}',
            'douban_v2:v1:{"id":"222","isbn":null,"title":null}',
            'douban_v2:v1:{"id":"222","isbn":"","title":123}',
            'douban_v2:v1:{"id":"../222","isbn":"","title":"标题"}',
            "x" * 4097,
        ):
            with self.subTest(value=value[:80]):
                self.assertIsNone(self.provider.get_metadata(value, {}))
        self.search.assert_not_called()
        self.build.assert_not_called()
