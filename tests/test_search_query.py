#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Unit tests for the search query compiler (no Calibre dependency)."""

import json
import time

import pytest

from webserver.services.metadata_search import _suggestion_query
from webserver.services.search_query import (
    MAX_CLAUSES,
    MAX_RAW_DEPTH,
    MAX_RAW_LENGTH,
    MAX_TEXT_LENGTH,
    compile_search_request,
    describe_fields,
)


def filters_payload(*clauses, match="all", schema_version=1):
    return {
        "schema_version": schema_version,
        "match": match,
        "clauses": list(clauses),
    }


def compile_filters(payload, name="", sort="", order=""):
    return compile_search_request(filters=json.dumps(payload, ensure_ascii=False), name=name, sort=sort, order=order)


def test_fields_contract_lists_first_mvp_fields():
    payload = describe_fields()
    assert payload["err"] == "ok"
    assert payload["schema_version"] == 1
    assert [item["name"] for item in payload["fields"]] == [
        "title",
        "author",
        "tag",
        "publisher",
        "series",
        "format",
        "rating",
        "pubdate",
    ]
    by_name = {item["name"]: item for item in payload["fields"]}
    assert by_name["title"]["ops"] == ["contains", "exact"]
    assert by_name["author"]["calibre_field"] == "authors"
    assert by_name["rating"]["min"] == 0 and by_name["rating"]["max"] == 5
    assert by_name["pubdate"]["type"] == "date"
    assert payload["raw"]["enabled"] is True
    assert payload["limits"]["max_clauses"] == MAX_CLAUSES


def test_text_contains_and_exact_use_whitelisted_field_and_escape_value():
    result = compile_filters(
        filters_payload(
            {"field": "title", "op": "contains", "value": 'a"b\\c'},
            {"field": "author", "op": "exact", "value": "刘慈欣"},
            {"field": "format", "op": "exact", "value": "epub"},
        )
    )
    assert result["errors"] == []
    assert result["canonical_query"] == (
        'title:"\\\\a\\"b\\\\c" and authors:"=刘慈欣" and formats:"=EPUB"'
    )
    assert result["human_readable"].startswith("全部满足：")
    assert result["filters"]["clauses"] == [
        {"field": "title", "op": "contains", "value": 'a"b\\c', "negate": False},
        {"field": "author", "op": "exact", "value": "刘慈欣", "negate": False},
        {"field": "format", "op": "exact", "value": "EPUB", "negate": False},
    ]
    assert [item["kind"] for item in result["clauses"]] == ["filter", "filter", "filter"]
    assert result["clauses"][0]["canonical"] == 'title:"\\\\a\\"b\\\\c"'


def test_any_combination_negation_and_range_clauses():
    result = compile_filters(
        filters_payload(
            {"field": "title", "op": "contains", "value": "童话", "negate": True},
            {"field": "rating", "op": "range", "min": 3, "max": 5},
            {"field": "pubdate", "op": "range", "min": "2018", "max": "2020-03"},
            match="any",
        )
    )
    assert result["errors"] == []
    assert result["canonical_query"] == (
        'not (title:"\\\\童话") or (rating:>=3 and rating:<=5) or (pubdate:>=2018-01-01 and pubdate:<=2020-03-31)'
    )
    assert result["human_readable"].startswith("任一满足：")
    assert "排除：书名包含“童话”" in result["clauses"][0]["text"]
    assert result["filters"]["clauses"][2]["min"] == "2018"
    assert result["filters"]["clauses"][2]["max"] == "2020-03"


def test_rating_and_date_edges_normalize_bounds():
    assert compile_filters(
        filters_payload({"field": "rating", "op": "range", "min": "4"})
    )["canonical_query"] == "rating:>=4"
    assert compile_filters(
        filters_payload({"field": "rating", "op": "range", "max": 3})
    )["canonical_query"] == "rating:<=3"
    feb = compile_filters(
        filters_payload({"field": "pubdate", "op": "range", "max": "2020-02"})
    )
    assert feb["canonical_query"] == "pubdate:<=2020-02-29"
    assert feb["human_readable"] == "全部满足：出版日期不晚于 2020-02"


def test_structured_mode_escapes_keyword_instead_of_passing_raw_syntax():
    result = compile_filters(
        filters_payload({"field": "title", "op": "contains", "value": "童话"}),
        name='x" or title:"=安徒生童话',
    )
    assert result["errors"] == []
    assert result["canonical_query"] == (
        '("\\\\x\\" or title:\\"=安徒生童话") and (title:"\\\\童话")'
    )
    assert result["keyword"] == 'x" or title:"=安徒生童话'
    assert result["clauses"][0]["kind"] == "keyword"
    assert result["clauses"][1]["kind"] == "filter"
    assert result["clauses"][1]["index"] == 0


@pytest.mark.parametrize(
    "clause,path,code",
    [
        ({"field": "isbn", "op": "contains", "value": "123"}, "filters.clauses[0].field", "field.unsupported"),
        ({"field": "title", "op": "regex", "value": ".*"}, "filters.clauses[0].op", "op.unsupported"),
        ({"field": "title", "op": "contains", "value": "   "}, "filters.clauses[0].value", "value.required"),
        ({"field": "title", "op": "contains", "value": 1}, "filters.clauses[0].value", "value.type"),
        ({"field": "title", "op": "contains", "value": "x" * (MAX_TEXT_LENGTH + 1)}, "filters.clauses[0].value", "value.too_long"),
        ({"field": "format", "op": "exact", "value": 'EPUB" or x'}, "filters.clauses[0].value", "format.invalid"),
        ({"field": "title", "op": "contains", "value": "x", "negate": "yes"}, "filters.clauses[0].negate", "negate.invalid"),
        ({"field": "rating", "op": "range", "min": 6}, "filters.clauses[0].min", "rating.range"),
        ({"field": "rating", "op": "range", "min": 4, "max": 1}, "filters.clauses[0].min", "range.order"),
        ({"field": "rating", "op": "range"}, "filters.clauses[0].min", "range.required"),
        ({"field": "pubdate", "op": "range", "min": "2020-02-30"}, "filters.clauses[0].min", "date.invalid"),
        ({"field": "pubdate", "op": "range", "min": "2021", "max": "2020"}, "filters.clauses[0].min", "range.order"),
        ({"field": "pubdate", "op": "range", "max": "20-1"}, "filters.clauses[0].max", "date.invalid"),
    ],
)
def test_invalid_clauses_return_field_level_errors(clause, path, code):
    result = compile_filters(filters_payload(clause))
    assert result["canonical_query"] == ""
    assert any(
        error["path"] == path and error["code"] == code and error["message"]
        for error in result["errors"]
    ), result["errors"]


def test_filters_payload_errors():
    invalid_json = compile_search_request(filters="{not json")
    assert invalid_json["errors"][0]["path"] == "filters"
    assert invalid_json["errors"][0]["code"] == "filters.invalid_json"

    wrong_type = compile_search_request(filters="[]")
    assert wrong_type["errors"][0]["code"] == "filters.invalid_type"

    unsupported_version = compile_filters(filters_payload(schema_version=2))
    assert unsupported_version["errors"][0]["path"] == "filters.schema_version"

    invalid_match = compile_filters(filters_payload(match="none"))
    assert invalid_match["errors"][0]["path"] == "filters.match"

    empty = compile_filters(filters_payload())
    assert empty["errors"][0]["code"] == "clauses.empty"

    too_many = compile_filters(
        filters_payload(*[{"field": "title", "op": "contains", "value": "x"} for _ in range(MAX_CLAUSES + 1)])
    )
    assert any(error["code"] == "clauses.limit" for error in too_many["errors"])


def test_whitespace_heavy_raw_query_stays_fast():
    query = "(" + " " * (MAX_RAW_LENGTH - 3) + "a)"
    started = time.monotonic()
    result = compile_search_request(name=query)
    assert result["errors"] == []
    assert result["canonical_query"] == "(a)"
    assert time.monotonic() - started < 1.0


def test_invalid_sort_and_order_errors():
    result = compile_filters(
        filters_payload({"field": "title", "op": "contains", "value": "x"}), sort="unknown"
    )
    assert result["errors"][0]["path"] == "sort"
    assert result["errors"][0]["code"] == "sort.unsupported"

    bad_order = compile_filters(
        filters_payload({"field": "title", "op": "contains", "value": "x"}), sort="title", order="up"
    )
    assert bad_order["errors"][0]["path"] == "order"
    assert bad_order["errors"][0]["code"] == "order.invalid"

    order_without_sort = compile_filters(
        filters_payload({"field": "title", "op": "contains", "value": "x"}), order="desc"
    )
    assert order_without_sort["errors"][0]["code"] == "sort.required"


def test_raw_query_keeps_nesting_and_regex_while_normalizing_operators():
    result = compile_search_request(name='(title:"~童.*" OR author:"=安徒生") AND NOT tags:小说')
    assert result["errors"] == []
    assert result["mode"] == "raw"
    assert result["canonical_query"] == '(title:"~童.*" or author:"=安徒生") and not tags:小说'
    assert result["raw_query"] == result["canonical_query"]
    assert result["clauses"][0]["kind"] == "raw"


def test_raw_query_tightens_parentheses_and_preserves_quoted_spaces():
    result = compile_search_request(name="  (  title:a  )   ( author:b )")
    assert result["errors"] == []
    assert result["canonical_query"] == "(title:a) (author:b)"

    quoted = compile_search_request(name='title:"a ) b"')
    assert quoted["errors"] == []
    assert quoted["canonical_query"] == 'title:"a ) b"'


def test_raw_query_rejects_unknown_field_and_malformed_syntax():
    unknown = compile_search_request(name="hack:1")
    assert unknown["errors"][0]["field"] == "hack"
    assert unknown["errors"][0]["code"] == "field.unsupported"
    assert unknown["errors"][0]["path"] == "name"

    allowed = compile_search_request(name="isbn:123")
    assert allowed["errors"] == []

    unbalanced = compile_search_request(name='title:"oops')
    assert unbalanced["errors"][0]["code"] == "raw.quote"

    parens = compile_search_request(name="(title:a")
    assert parens["errors"][0]["code"] == "raw.parentheses"

    too_long = compile_search_request(name="a" * (MAX_RAW_LENGTH + 1))
    assert too_long["errors"][0]["code"] == "raw.too_long"

    too_deep = compile_search_request(name="(" * (MAX_RAW_DEPTH + 1) + "title:a" + ")" * (MAX_RAW_DEPTH + 1))
    assert any(error["code"] == "raw.too_deep" for error in too_deep["errors"])

    missing_value = compile_search_request(name="title:")
    assert missing_value["errors"][0]["code"] == "value.required"


def test_raw_query_keeps_escaped_quotes_backslashes_and_trailing_quotes():
    for query in (
        'title:"=a\\"b"',
        'title:"=a\\\\b"',
        'title:"=abc\\""',
    ):
        result = compile_search_request(name=query)
        assert result["errors"] == [], (query, result["errors"])
        assert result["canonical_query"] == query


def test_search_suggestion_queries_compile_as_valid_raw_queries():
    for value in ('a"b', 'a\\b', 'a"b\\c"'):
        query = _suggestion_query(value, "title", "title")
        result = compile_search_request(name=query)
        assert result["errors"] == [], (query, result["errors"])
        assert result["canonical_query"] == query


def test_structured_literals_neutralize_calibre_value_modifiers():
    for value in ("~.*", "=abc", "^abc", "<abc", ">abc", "\\abc"):
        result = compile_filters(
            filters_payload({"field": "title", "op": "contains", "value": value})
        )
        assert result["errors"] == [], (value, result["errors"])
        assert result["canonical_query"].startswith('title:"\\\\'), result["canonical_query"]
        replay = compile_search_request(name=result["canonical_query"])
        assert replay["errors"] == [], replay["errors"]
        assert replay["canonical_query"] == result["canonical_query"]

    exact = compile_filters(
        filters_payload({"field": "title", "op": "exact", "value": "~abc"})
    )
    assert exact["errors"] == []
    assert exact["canonical_query"] == 'title:"=~abc"'

    keyword = compile_filters(
        filters_payload({"field": "title", "op": "contains", "value": "童话"}),
        name="~.*",
    )
    assert keyword["errors"] == []
    assert keyword["canonical_query"].startswith('("\\\\~.*") and ')
    replay = compile_search_request(name=keyword["canonical_query"])
    assert replay["errors"] == []
    assert replay["canonical_query"] == keyword["canonical_query"]


def test_empty_request_is_rejected():
    result = compile_search_request()
    assert result["errors"][0]["code"] == "query.empty"
