#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Integration tests for the explainable advanced search API."""

import json
from unittest import mock

from tests.test_main import BID_EPUB, BID_MOBI, Q, TestAppWithoutLogin, temporary_book_scope
from tests.test_main import setUpModule as init


def setUpModule():
    init()


def filters(*clauses, match="all"):
    return json.dumps({"schema_version": 1, "match": match, "clauses": list(clauses)}, ensure_ascii=False)


class AdvancedSearchTest(TestAppWithoutLogin):
    def search(self, name="", payload=None, **params):
        query = {}
        if name:
            query["name"] = name
        if payload is not None:
            query["filters"] = payload
        query.update(params)
        url = "/api/search?" + "&".join("%s=%s" % (key, Q(str(value))) for key, value in query.items())
        return self.json(url)

    def test_fields_endpoint_exposes_capabilities(self):
        payload = self.json("/api/search/fields")
        self.assertEqual(payload["err"], "ok")
        self.assertEqual(payload["schema_version"], 1)
        names = [item["name"] for item in payload["fields"]]
        self.assertEqual(names, ["title", "author", "tag", "publisher", "series", "format", "rating", "pubdate"])
        author = next(item for item in payload["fields"] if item["name"] == "author")
        self.assertEqual(author["calibre_field"], "authors")
        self.assertTrue(payload["raw"]["enabled"])
        self.assertIn("max_length", payload["raw"])

    def test_structured_title_exact_returns_contract_and_hit_count(self):
        payload = self.search(payload=filters({"field": "title", "op": "exact", "value": "安徒生童话"}))
        self.assertEqual(payload["err"], "ok", payload)
        self.assertEqual([book["id"] for book in payload["books"]], [BID_MOBI])
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["hit_count"], 1)
        self.assertEqual(payload["canonical_query"], 'title:"=安徒生童话"')
        self.assertIn("全部满足", payload["human_readable"])
        self.assertIn("书名等于“安徒生童话”", payload["human_readable"])
        self.assertEqual(payload["clauses"][0]["kind"], "filter")
        self.assertEqual(payload["clauses"][0]["canonical"], 'title:"=安徒生童话"')
        self.assertEqual(payload["search"]["hit_count"], 1)
        self.assertEqual(payload["search"]["filters"]["clauses"][0]["field"], "title")

    def test_any_and_exclude_combine_clauses(self):
        payload = self.search(
            payload=filters(
                {"field": "title", "op": "contains", "value": "老人", "negate": False},
                {"field": "author", "op": "contains", "value": "安徒生", "negate": False},
                match="any",
            )
        )
        self.assertEqual(payload["err"], "ok", payload)
        ids = {book["id"] for book in payload["books"]}
        self.assertEqual(ids, {3, 10})
        self.assertIn(" or ", payload["canonical_query"])
        self.assertTrue(payload["human_readable"].startswith("任一满足："))

        excluded = self.search(
            payload=filters(
                {"field": "title", "op": "contains", "value": "童话", "negate": True},
                {"field": "format", "op": "exact", "value": "EPUB", "negate": False},
            )
        )
        self.assertEqual(excluded["err"], "ok", excluded)
        ids = {book["id"] for book in excluded["books"]}
        self.assertNotIn(BID_MOBI, ids)
        self.assertIn(1, ids)
        self.assertTrue(excluded["canonical_query"].startswith('not (title:"\\\\童话") and '))
        self.assertIn("排除：书名包含“童话”", excluded["human_readable"])

    def test_rating_and_pubdate_ranges(self):
        rating = self.search(
            payload=filters({"field": "rating", "op": "range", "min": 4, "max": 5})
        )
        self.assertEqual(rating["err"], "ok", rating)
        self.assertEqual(
            {book["id"] for book in rating["books"]},
            {1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 13},
        )
        self.assertEqual(rating["canonical_query"], "(rating:>=4 and rating:<=5)")

        excluded = self.search(
            payload=filters({"field": "rating", "op": "range", "min": 4, "max": 5, "negate": True})
        )
        self.assertEqual(excluded["err"], "ok", excluded)
        self.assertEqual({book["id"] for book in excluded["books"]}, {4, 12})

        pubdate = self.search(
            payload=filters({"field": "pubdate", "op": "range", "min": "2009", "max": "2010-12-31"})
        )
        self.assertEqual(pubdate["err"], "ok", pubdate)
        self.assertEqual({book["id"] for book in pubdate["books"]}, {4, 8, 12})
        self.assertEqual(pubdate["canonical_query"], "(pubdate:>=2009-01-01 and pubdate:<=2010-12-31)")

    def test_structured_literals_do_not_trigger_raw_modifiers(self):
        for value in ("~.*", "=安徒生童话", "^abc", "<abc"):
            with self.subTest(value=value):
                payload = self.search(
                    payload=filters({"field": "title", "op": "contains", "value": value})
                )
                self.assertEqual(payload["err"], "ok", payload)
                self.assertEqual(payload["total"], 0, payload)
                self.assertTrue(
                    payload["canonical_query"].startswith('title:"\\\\'),
                    payload["canonical_query"],
                )
                replay = self.search(name=payload["canonical_query"])
                self.assertEqual(replay["err"], "ok", replay)
                self.assertEqual(replay["hit_count"], 0)

        keyword = self.search(
            name="~.*",
            payload=filters({"field": "title", "op": "contains", "value": "童话"}),
        )
        self.assertEqual(keyword["err"], "ok", keyword)
        self.assertEqual(keyword["total"], 0, keyword)
        self.assertTrue(keyword["canonical_query"].startswith('("\\\\~.*") and '))
        self.assertEqual(keyword["clauses"][0]["kind"], "keyword")

    def test_canonical_query_replays_identically_in_raw_mode(self):
        cases = [
            filters({"field": "rating", "op": "range", "min": 4, "max": 5}),
            filters(
                {"field": "title", "op": "contains", "value": "童话"},
                {"field": "rating", "op": "range", "min": 4, "max": 5},
            ),
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                structured = self.search(payload=payload)
                self.assertEqual(structured["err"], "ok", structured)
                replay = self.search(name=structured["canonical_query"])
                self.assertEqual(replay["err"], "ok", replay)
                self.assertEqual(replay["clauses"][0]["kind"], "raw")
                self.assertEqual(
                    [book["id"] for book in replay["books"]],
                    [book["id"] for book in structured["books"]],
                )
                self.assertEqual(replay["hit_count"], structured["hit_count"])

    def test_structured_keyword_is_escaped_instead_of_passed_raw(self):
        payload = self.search(
            name='x" or title:"=安徒生童话',
            payload=filters({"field": "title", "op": "contains", "value": "童话"}),
        )
        self.assertEqual(payload["err"], "ok", payload)
        self.assertEqual(payload["total"], 0)
        self.assertIn('\\"', payload["canonical_query"])
        self.assertNotEqual(payload["canonical_query"], 'x" or title:"=安徒生童话')
        self.assertEqual(payload["clauses"][0]["kind"], "keyword")

    def test_raw_query_keeps_nested_boolean_and_regex_support(self):
        nested = self.search(name='(title:"童话" or title:"百年") and not tags:不存在标签')
        self.assertEqual(nested["err"], "ok", nested)
        self.assertEqual({book["id"] for book in nested["books"]}, {1, 3})
        self.assertEqual(nested["clauses"][0]["kind"], "raw")
        self.assertIn("原始查询", nested["human_readable"])
        self.assertEqual(nested["hit_count"], 2)

        regex = self.search(name='title:"~.*童话.*"')
        self.assertEqual(regex["err"], "ok", regex)
        self.assertIn(BID_MOBI, {book["id"] for book in regex["books"]})

    def test_legacy_keyword_search_exposes_explanation_without_breaking(self):
        payload = self.search(name="童话")
        self.assertEqual(payload["err"], "ok", payload)
        ids = [book["id"] for book in payload["books"]]
        self.assertIn(BID_MOBI, ids)
        self.assertEqual(payload["canonical_query"], "童话")
        self.assertEqual(payload["hit_count"], payload["total"])
        self.assertEqual(payload["search"]["mode"], "raw")

    def test_invalid_input_returns_structured_field_errors_without_searching_calibre(self):
        cases = [
            (
                filters({"field": "isbn", "op": "contains", "value": "123"}),
                "filters.clauses[0].field",
                "field.unsupported",
            ),
            (
                filters({"field": "title", "op": "contains", "value": "  "}),
                "filters.clauses[0].value",
                "value.required",
            ),
            (
                filters({"field": "rating", "op": "range", "min": 12}),
                "filters.clauses[0].min",
                "rating.range",
            ),
            (
                filters({"field": "pubdate", "op": "range", "min": "2020-02-30"}),
                "filters.clauses[0].min",
                "date.invalid",
            ),
            (
                "{not-json",
                "filters",
                "filters.invalid_json",
            ),
        ]
        for payload, path, code in cases:
            with self.subTest(code=code):
                response = self.search(payload=payload)
                self.assertEqual(response["err"], "params.search.invalid", response)
                self.assertTrue(
                    any(error["path"] == path and error["code"] == code for error in response["errors"]),
                    response["errors"],
                )

        raw_invalid = self.search(name="hack:1")
        self.assertEqual(raw_invalid["err"], "params.search.invalid")
        self.assertEqual(raw_invalid["errors"][0]["field"], "hack")
        self.assertEqual(raw_invalid["errors"][0]["path"], "name")

        with mock.patch(
            "webserver.handlers.book.SearchBook.search_library", new=mock.AsyncMock()
        ) as search_library:
            self.search(payload=filters({"field": "isbn", "op": "contains", "value": "123"}))
            search_library.assert_not_awaited()

    def test_sort_is_applied_across_all_results_and_recorded(self):
        payload = self.search(
            payload=filters(
                {"field": "title", "op": "contains", "value": "童话"},
                {"field": "author", "op": "contains", "value": "安徒生"},
                match="any",
            ),
            sort="title",
            order="desc",
        )
        self.assertEqual(payload["err"], "ok", payload)
        titles = [book["title"] for book in payload["books"]]
        self.assertEqual(titles, sorted(titles, reverse=True))
        self.assertEqual(payload["search"]["sort"], "title")
        self.assertEqual(payload["search"]["order"], "desc")
        self.assertEqual(payload["canonical_query"], payload["search"]["canonical_query"])

        invalid_sort = self.search(name="童话", sort="unknown")
        self.assertEqual(invalid_sort["err"], "params.search.invalid")
        self.assertEqual(invalid_sort["errors"][0]["path"], "sort")

    def test_private_books_are_excluded_from_count_and_results(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            payload = self.search(
                payload=filters({"field": "title", "op": "contains", "value": "百年"})
            )
            self.assertEqual(payload["err"], "ok", payload)
            self.assertEqual(payload["books"], [])
            self.assertEqual(payload["hit_count"], 0)
            self.assertEqual(payload["search"]["hit_count"], 0)
