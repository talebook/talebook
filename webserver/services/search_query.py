#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Compile structured and raw search requests into canonical Calibre queries."""

import calendar
import datetime
import json
import re

from webserver.i18n import _


SCHEMA_VERSION = 1
MAX_CLAUSES = 20
MAX_TEXT_LENGTH = 200
MAX_RAW_LENGTH = 500
MAX_RAW_DEPTH = 8
MAX_RATING = 5

TEXT_FIELDS = ("title", "author", "tag", "publisher", "series", "format")
RANGE_FIELDS = ("rating", "pubdate")

FIELD_DEFINITIONS = {
    "title": {"type": "text", "calibre": "title", "label": _("书名")},
    "author": {"type": "text", "calibre": "authors", "label": _("作者")},
    "tag": {"type": "text", "calibre": "tags", "label": _("标签")},
    "publisher": {"type": "text", "calibre": "publisher", "label": _("出版社")},
    "series": {"type": "text", "calibre": "series", "label": _("丛书")},
    "format": {"type": "text", "calibre": "formats", "label": _("格式")},
    "rating": {"type": "rating", "calibre": "rating", "label": _("评分")},
    "pubdate": {"type": "date", "calibre": "pubdate", "label": _("出版日期")},
}

TEXT_OPS = ("contains", "exact")
SORT_FIELDS = {
    "title": {"calibre": "title", "label": _("书名")},
    "author": {"calibre": "authors", "label": _("作者")},
    "tag": {"calibre": "tags", "label": _("标签")},
    "publisher": {"calibre": "publisher", "label": _("出版社")},
    "series": {"calibre": "series", "label": _("丛书")},
    "format": {"calibre": "formats", "label": _("格式")},
    "rating": {"calibre": "rating", "label": _("评分")},
    "pubdate": {"calibre": "pubdate", "label": _("出版日期")},
    "timestamp": {"calibre": "timestamp", "label": _("入库时间")},
    "id": {"calibre": "id", "label": _("编号")},
}
SORT_ORDERS = ("asc", "desc")

RAW_FIELD_WHITELIST = {
    "title": "title",
    "authors": "authors",
    "author": "authors",
    "tags": "tags",
    "tag": "tags",
    "publisher": "publisher",
    "series": "series",
    "formats": "formats",
    "format": "formats",
    "rating": "rating",
    "pubdate": "pubdate",
    "timestamp": "timestamp",
    "isbn": "isbn",
    "language": "language",
    "languages": "languages",
    "comments": "comments",
    "identifiers": "identifiers",
    "id": "id",
    "title_sort": "title_sort",
    "author_sort": "author_sort",
    "series_index": "series_index",
}

FIELD_TOKEN_RE = re.compile(r"^(?P<field>[A-Za-z_][A-Za-z0-9_]*):(?P<value>.*)$", re.DOTALL)
DATE_RE = re.compile(r"^(?P<year>\d{4})(?:-(?P<month>\d{2})(?:-(?P<day>\d{2}))?)?$")
FORMAT_RE = re.compile(r"^[A-Za-z0-9]{1,16}$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _error(path, code, message, *, field=None, clause_index=None):
    item = {"path": path, "code": code, "message": message}
    if field is not None:
        item["field"] = field
    if clause_index is not None:
        item["clause_index"] = clause_index
    return item


def _escape_quoted(value):
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _quote_value(value):
    return '"' + _escape_quoted(value) + '"'


def _quote_literal(value):
    # Calibre treats a leading =, ~ or ^ inside a quoted value as an operator.
    # Prefixing the parsed value with a backslash makes it literal; _matchkind()
    # strips exactly one leading backslash before matching.
    return '"' + _escape_quoted("\\" + value) + '"'


def _human_value(value):
    return "“%s”" % value


def _field_label(field):
    return FIELD_DEFINITIONS[field]["label"]


def describe_fields():
    fields = []
    for name, definition in FIELD_DEFINITIONS.items():
        item = {
            "name": name,
            "label": definition["label"],
            "type": definition["type"],
            "calibre_field": definition["calibre"],
            "negate": True,
        }
        if definition["type"] == "text":
            item["ops"] = list(TEXT_OPS)
        elif definition["type"] == "rating":
            item["ops"] = ["range"]
            item["min"] = 0
            item["max"] = MAX_RATING
        else:
            item["ops"] = ["range"]
            item["format"] = "YYYY, YYYY-MM or YYYY-MM-DD"
        fields.append(item)
    sort_fields = [{"name": name, "label": definition["label"]} for name, definition in SORT_FIELDS.items()]
    return {
        "err": "ok",
        "schema_version": SCHEMA_VERSION,
        "fields": fields,
        "text_ops": list(TEXT_OPS),
        "range_ops": ["range"],
        "sort": {"fields": sort_fields, "orders": list(SORT_ORDERS), "default": "relevance"},
        "limits": {
            "max_clauses": MAX_CLAUSES,
            "max_text_length": MAX_TEXT_LENGTH,
            "max_raw_length": MAX_RAW_LENGTH,
            "max_raw_depth": MAX_RAW_DEPTH,
            "max_rating": MAX_RATING,
        },
        "raw": {
            "enabled": True,
            "max_length": MAX_RAW_LENGTH,
            "max_depth": MAX_RAW_DEPTH,
            "fields": sorted(RAW_FIELD_WHITELIST),
            "examples": ['title:"三体"', "(title:三体 or author:刘慈欣) and formats:EPUB", 'title:"~童.*"'],
        },
    }


def _validate_text_value(value, path, field, clause_index, errors):
    if not isinstance(value, str):
        errors.append(_error(path, "value.type", _("筛选值必须是文本"), field=field, clause_index=clause_index))
        return None
    value = value.strip()
    if not value:
        errors.append(_error(path, "value.required", _("请输入筛选值"), field=field, clause_index=clause_index))
        return None
    if len(value) > MAX_TEXT_LENGTH:
        errors.append(
            _error(
                path,
                "value.too_long",
                _("筛选值过长（最多 %(max)d 个字符）") % {"max": MAX_TEXT_LENGTH},
                field=field,
                clause_index=clause_index,
            )
        )
        return None
    if CONTROL_RE.search(value):
        errors.append(_error(path, "value.control", _("筛选值包含无效的控制字符"), field=field, clause_index=clause_index))
        return None
    if field == "format":
        if not FORMAT_RE.match(value):
            errors.append(
                _error(path, "format.invalid", _("格式值只能包含字母和数字"), field=field, clause_index=clause_index)
            )
            return None
        value = value.upper()
    return value


def _parse_rating_bound(value, path, field, clause_index, errors):
    if isinstance(value, bool):
        errors.append(
            _error(
                path,
                "rating.invalid",
                _("评分必须是 0–%(max)d 的整数") % {"max": MAX_RATING},
                field=field,
                clause_index=clause_index,
            )
        )
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, (int, float)) or isinstance(value, bool) or int(value) != value:
        errors.append(
            _error(
                path,
                "rating.invalid",
                _("评分必须是 0–%(max)d 的整数") % {"max": MAX_RATING},
                field=field,
                clause_index=clause_index,
            )
        )
        return None
    value = int(value)
    if value < 0 or value > MAX_RATING:
        errors.append(
            _error(
                path,
                "rating.range",
                _("评分必须在 0–%(max)d 之间") % {"max": MAX_RATING},
                field=field,
                clause_index=clause_index,
            )
        )
        return None
    return value


def _date_bound(value, path, field, clause_index, errors):
    if not isinstance(value, str):
        errors.append(
            _error(path, "date.invalid", _("日期格式应为 YYYY、YYYY-MM 或 YYYY-MM-DD"), field=field, clause_index=clause_index)
        )
        return None
    value = value.strip()
    match = DATE_RE.match(value)
    if not match:
        errors.append(
            _error(path, "date.invalid", _("日期格式应为 YYYY、YYYY-MM 或 YYYY-MM-DD"), field=field, clause_index=clause_index)
        )
        return None
    year = int(match.group("year"))
    month = int(match.group("month")) if match.group("month") else None
    day = int(match.group("day")) if match.group("day") else None
    try:
        if month is None:
            start = datetime.date(year, 1, 1)
            end = datetime.date(year, 12, 31)
        elif day is None:
            last_day = calendar.monthrange(year, month)[1]
            start = datetime.date(year, month, 1)
            end = datetime.date(year, month, last_day)
        else:
            start = end = datetime.date(year, month, day)
    except ValueError:
        errors.append(_error(path, "date.invalid", _("日期不存在，请检查年月日"), field=field, clause_index=clause_index))
        return None
    return {"input": value, "start": start.isoformat(), "end": end.isoformat()}


def _compile_text_clause(clause, index, field, errors):
    path = "filters.clauses[%d]" % index
    op = clause.get("op", "contains")
    if op not in TEXT_OPS:
        errors.append(
            _error(path + ".op", "op.unsupported", _("不支持的运算符：%(op)s") % {"op": op}, field=field, clause_index=index)
        )
        return None
    value = _validate_text_value(clause.get("value"), path + ".value", field, index, errors)
    negate = clause.get("negate", False)
    if not isinstance(negate, bool):
        errors.append(_error(path + ".negate", "negate.invalid", _("排除选项必须是布尔值"), field=field, clause_index=index))
        return None
    if value is None:
        return None
    if op == "exact":
        expression = '%s:"=%s"' % (FIELD_DEFINITIONS[field]["calibre"], _escape_quoted(value))
    else:
        expression = "%s:%s" % (FIELD_DEFINITIONS[field]["calibre"], _quote_literal(value))
    if negate:
        expression = "not (%s)" % expression
    label = _field_label(field)
    if field == "format":
        text = _("格式%(op)s%(value)s") % {"op": _("为") if op == "exact" else _("包含"), "value": _human_value(value)}
    elif op == "exact":
        text = _("%(field)s等于%(value)s") % {"field": label, "value": _human_value(value)}
    else:
        text = _("%(field)s包含%(value)s") % {"field": label, "value": _human_value(value)}
    if negate:
        text = _("排除：%(condition)s") % {"condition": text}
    normalized = {"field": field, "op": op, "value": value, "negate": negate}
    return {"canonical": expression, "text": text, "normalized": normalized}


def _compile_range_clause(clause, index, field, errors):
    path = "filters.clauses[%d]" % index
    op = clause.get("op", "range")
    if op != "range":
        errors.append(
            _error(path + ".op", "op.unsupported", _("不支持的运算符：%(op)s") % {"op": op}, field=field, clause_index=index)
        )
        return None
    negate = clause.get("negate", False)
    if not isinstance(negate, bool):
        errors.append(_error(path + ".negate", "negate.invalid", _("排除选项必须是布尔值"), field=field, clause_index=index))
        return None
    raw_min = clause.get("min")
    raw_max = clause.get("max")
    if raw_min in (None, "") and raw_max in (None, ""):
        errors.append(_error(path + ".min", "range.required", _("请至少填写范围的一个端点"), field=field, clause_index=index))
        return None
    if field == "rating":
        minimum = None if raw_min in (None, "") else _parse_rating_bound(raw_min, path + ".min", field, index, errors)
        maximum = None if raw_max in (None, "") else _parse_rating_bound(raw_max, path + ".max", field, index, errors)
        if raw_min not in (None, "") and minimum is None:
            return None
        if raw_max not in (None, "") and maximum is None:
            return None
        if minimum is not None and maximum is not None and minimum > maximum:
            errors.append(_error(path + ".min", "range.order", _("范围起点不能大于终点"), field=field, clause_index=index))
            return None
        parts = []
        if minimum is not None:
            parts.append("rating:>=%d" % minimum)
        if maximum is not None:
            parts.append("rating:<=%d" % maximum)
        expression = " and ".join(parts)
        label = _field_label(field)
        if minimum is not None and maximum is not None:
            text = _("%(field)s在 %(min)s 至 %(max)s 之间") % {"field": label, "min": minimum, "max": maximum}
        elif minimum is not None:
            text = _("%(field)s不低于 %(min)s") % {"field": label, "min": minimum}
        else:
            text = _("%(field)s不高于 %(max)s") % {"field": label, "max": maximum}
        normalized = {"field": field, "op": "range", "min": minimum, "max": maximum, "negate": negate}
    else:
        minimum = None if raw_min in (None, "") else _date_bound(raw_min, path + ".min", field, index, errors)
        maximum = None if raw_max in (None, "") else _date_bound(raw_max, path + ".max", field, index, errors)
        if raw_min not in (None, "") and minimum is None:
            return None
        if raw_max not in (None, "") and maximum is None:
            return None
        if minimum is not None and maximum is not None and minimum["start"] > maximum["end"]:
            errors.append(_error(path + ".min", "range.order", _("范围起点不能晚于终点"), field=field, clause_index=index))
            return None
        parts = []
        if minimum is not None:
            parts.append("pubdate:>=%s" % minimum["start"])
        if maximum is not None:
            parts.append("pubdate:<=%s" % maximum["end"])
        expression = " and ".join(parts)
        label = _field_label(field)
        display_min = minimum["input"] if minimum else None
        display_max = maximum["input"] if maximum else None
        if display_min and display_max:
            text = _("%(field)s在 %(min)s 至 %(max)s 之间") % {"field": label, "min": display_min, "max": display_max}
        elif display_min:
            text = _("%(field)s不早于 %(min)s") % {"field": label, "min": display_min}
        else:
            text = _("%(field)s不晚于 %(max)s") % {"field": label, "max": display_max}
        normalized = {"field": field, "op": "range", "min": display_min, "max": display_max, "negate": negate}
    if len([part for part in expression.split(" and ")]) > 1:
        expression = "(%s)" % expression
    if negate:
        expression = "not (%s)" % expression
        text = _("排除：%(condition)s") % {"condition": text}
    return {"canonical": expression, "text": text, "normalized": normalized}


def _parse_filters(filters_value, errors):
    if isinstance(filters_value, str):
        try:
            filters_value = json.loads(filters_value)
        except (TypeError, ValueError):
            errors.append(_error("filters", "filters.invalid_json", _("筛选条件不是有效的 JSON")))
            return None
    if not isinstance(filters_value, dict):
        errors.append(_error("filters", "filters.invalid_type", _("筛选条件必须是对象")))
        return None
    schema_version = filters_value.get("schema_version", SCHEMA_VERSION)
    if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        errors.append(_error("filters.schema_version", "filters.schema_version", _("不支持的筛选条件版本")))
    match = filters_value.get("match", "all")
    if match not in ("all", "any"):
        errors.append(_error("filters.match", "match.invalid", _("顶层组合只能是全部满足或任一满足")))
    clauses = filters_value.get("clauses")
    if not isinstance(clauses, list):
        errors.append(_error("filters.clauses", "clauses.invalid", _("筛选条件列表必须是数组")))
        return None, match
    if not clauses:
        errors.append(_error("filters.clauses", "clauses.empty", _("请至少添加一个筛选条件")))
    if len(clauses) > MAX_CLAUSES:
        errors.append(
            _error(
                "filters.clauses",
                "clauses.limit",
                _("筛选条件最多 %(max)d 条") % {"max": MAX_CLAUSES},
            )
        )
    return clauses, match


def _compile_structured(name, filters_value, errors):
    parsed = _parse_filters(filters_value, errors)
    if parsed is None or parsed[0] is None:
        return None
    clauses_input, match = parsed
    keyword = name.strip() if name else ""
    keyword_expression = None
    keyword_clause = None
    if keyword:
        value = _validate_text_value(keyword, "name", None, None, errors)
        if value is None:
            keyword_expression = None
        else:
            escaped = _quote_literal(value)
            keyword_expression = escaped
            keyword_clause = {
                "index": 0,
                "kind": "keyword",
                "op": "contains",
                "value": value,
                "text": _("关键词%(value)s") % {"value": _human_value(value)},
                "canonical": escaped,
            }
    compiled = []
    normalized_clauses = []
    for index, clause in enumerate(clauses_input[:MAX_CLAUSES]):
        path = "filters.clauses[%d]" % index
        if not isinstance(clause, dict):
            errors.append(_error(path, "clause.invalid_type", _("每个筛选条件必须是对象"), clause_index=index))
            continue
        field = clause.get("field")
        if not isinstance(field, str) or field not in FIELD_DEFINITIONS:
            errors.append(
                _error(
                    path + ".field",
                    "field.unsupported",
                    _("不支持的筛选字段：%(field)s") % {"field": field},
                    field=field if isinstance(field, str) else None,
                    clause_index=index,
                )
            )
            continue
        definition = FIELD_DEFINITIONS[field]
        if definition["type"] == "text":
            item = _compile_text_clause(clause, index, field, errors)
        else:
            item = _compile_range_clause(clause, index, field, errors)
        if item is None:
            continue
        compiled.append(item)
        normalized_clauses.append(item["normalized"])
    if errors:
        return None
    if not compiled:
        errors.append(_error("filters.clauses", "clauses.empty", _("请至少添加一个筛选条件")))
        return None
    expressions = [item["canonical"] for item in compiled]
    connector = " and " if match == "all" else " or "
    filter_expression = connector.join(expressions)
    filter_human = (_("全部满足：%(conditions)s") if match == "all" else _("任一满足：%(conditions)s")) % {
        "conditions": (" 且 " if match == "all" else " 或 ").join(item["text"] for item in compiled)
    }
    canonical = filter_expression
    human_readable = filter_human
    response_clauses = []
    if keyword is not None and keyword_clause is not None:
        response_clauses.append(keyword_clause)
        if filter_expression:
            canonical = "(%s) and (%s)" % (keyword_expression, filter_expression)
        else:
            canonical = keyword_expression
        human_readable = "%s；%s" % (keyword_clause["text"], filter_human)
    for index, item in enumerate(compiled):
        entry = {
            "index": index,
            "kind": "filter",
            "field": item["normalized"]["field"],
            "op": item["normalized"]["op"],
            "negate": item["normalized"]["negate"],
            "text": item["text"],
            "canonical": item["canonical"],
        }
        if item["normalized"]["op"] == "range":
            entry["min"] = item["normalized"]["min"]
            entry["max"] = item["normalized"]["max"]
        else:
            entry["value"] = item["normalized"]["value"]
        response_clauses.append(entry)
    return {
        "mode": "structured",
        "canonical_query": canonical,
        "raw_query": None,
        "human_readable": human_readable,
        "match": match,
        "keyword": keyword,
        "clauses": response_clauses,
        "filters": {"schema_version": SCHEMA_VERSION, "match": match, "clauses": normalized_clauses},
    }


def _tokenize_raw(raw, errors):
    tokens = []
    index = 0
    length = len(raw)
    depth = 0
    max_depth_seen = 0
    while index < length:
        char = raw[index]
        if char.isspace():
            index += 1
            continue
        if char in "()":
            if char == "(":
                depth += 1
                max_depth_seen = max(max_depth_seen, depth)
            else:
                depth -= 1
                if depth < 0:
                    errors.append(_error("name", "raw.parentheses", _("查询中的括号不匹配")))
                    depth = 0
            tokens.append(char)
            index += 1
            continue
        start = index
        quoted = False
        escaped = False
        while index < length:
            char = raw[index]
            if escaped:
                escaped = False
                index += 1
                continue
            if char == '"':
                quoted = not quoted
                index += 1
                continue
            if quoted and char == "\\":
                escaped = True
                index += 1
                continue
            if not quoted and (char.isspace() or char in "()"):
                break
            index += 1
        if quoted:
            errors.append(_error("name", "raw.quote", _("查询中的引号不匹配")))
        token = raw[start:index]
        if token:
            tokens.append(token)
    if depth > 0:
        errors.append(_error("name", "raw.parentheses", _("查询中的括号不匹配")))
    if max_depth_seen > MAX_RAW_DEPTH:
        errors.append(_error("name", "raw.too_deep", _("查询括号嵌套过深（最多 %(max)d 层）") % {"max": MAX_RAW_DEPTH}))
    return tokens


def _compile_raw(raw, errors):
    if len(raw) > MAX_RAW_LENGTH:
        errors.append(
            _error(
                "name",
                "raw.too_long",
                _("查询过长（最多 %(max)d 个字符）") % {"max": MAX_RAW_LENGTH},
            )
        )
        return None
    if CONTROL_RE.search(raw):
        errors.append(_error("name", "raw.control", _("查询包含无效的控制字符")))
        return None
    tokens = _tokenize_raw(raw, errors)
    if errors:
        return None
    normalized_tokens = []
    for token in tokens:
        if token in ("(", ")"):
            normalized_tokens.append(token)
            continue
        lowered = token.casefold()
        if lowered in ("and", "or", "not"):
            normalized_tokens.append(lowered)
            continue
        match = FIELD_TOKEN_RE.match(token)
        if match:
            raw_field = match.group("field")
            if raw_field.casefold() not in RAW_FIELD_WHITELIST:
                errors.append(
                    _error(
                        "name",
                        "field.unsupported",
                        _("不支持的搜索字段：%(field)s") % {"field": raw_field},
                        field=raw_field,
                    )
                )
                continue
            if not match.group("value"):
                errors.append(
                    _error(
                        "name",
                        "value.required",
                        _("字段 %(field)s 缺少筛选值") % {"field": raw_field},
                        field=raw_field,
                    )
                )
                continue
        normalized_tokens.append(token)
    if errors:
        return None
    # Join tokens while keeping parentheses tight, without regexes that can
    # backtrack on long runs of whitespace from user input.
    parts = []
    previous = None
    for token in normalized_tokens:
        if token == ")":
            parts.append(token)
        else:
            if previous is not None and previous != "(":
                parts.append(" ")
            parts.append(token)
        previous = token
    return "".join(parts)


def compile_search_request(name="", filters="", sort="", order=""):
    """Validate and compile a search request into a canonical query description."""
    errors = []
    name = name.strip() if isinstance(name, str) else ""
    filters_present = filters is not None and not (isinstance(filters, str) and not filters.strip())
    if not name and not filters_present:
        errors.append(_error("name", "query.empty", _("请输入搜索关键字")))
        return {
            "errors": errors,
            "mode": "raw",
            "canonical_query": "",
            "raw_query": None,
            "human_readable": "",
            "match": None,
            "keyword": "",
            "clauses": [],
            "filters": None,
            "sort": None,
            "order": None,
        }

    sort_value = sort.strip() if isinstance(sort, str) else ""
    order_value = order.strip().lower() if isinstance(order, str) else ""
    normalized_sort = None
    normalized_order = None
    if sort_value:
        if sort_value not in SORT_FIELDS:
            errors.append(
                _error("sort", "sort.unsupported", _("不支持的排序字段：%(field)s") % {"field": sort_value}, field=sort_value)
            )
        else:
            normalized_sort = sort_value
            if order_value and order_value not in SORT_ORDERS:
                errors.append(_error("order", "order.invalid", _("排序方向只能是升序或降序")))
            else:
                normalized_order = order_value or "asc"
    elif order_value:
        errors.append(_error("order", "sort.required", _("指定排序方向前需要先指定排序字段")))

    if filters_present:
        structured = _compile_structured(name, filters, errors)
        if errors or structured is None:
            return {
                "errors": errors,
                "mode": "structured",
                "canonical_query": "",
                "raw_query": None,
                "human_readable": "",
                "match": None,
                "keyword": name,
                "clauses": [],
                "filters": None,
                "sort": normalized_sort,
                "order": normalized_order,
            }
        structured["errors"] = []
        structured["sort"] = normalized_sort
        structured["order"] = normalized_order
        return structured

    canonical = _compile_raw(name, errors)
    if errors or canonical is None:
        return {
            "errors": errors,
            "mode": "raw",
            "canonical_query": "",
            "raw_query": None,
            "human_readable": "",
            "match": None,
            "keyword": "",
            "clauses": [],
            "filters": None,
            "sort": normalized_sort,
            "order": normalized_order,
        }
    clause = {
        "index": 0,
        "kind": "raw",
        "text": _("原始查询：%(query)s") % {"query": canonical},
        "canonical": canonical,
    }
    return {
        "errors": [],
        "mode": "raw",
        "canonical_query": canonical,
        "raw_query": canonical,
        "human_readable": clause["text"],
        "match": None,
        "keyword": "",
        "clauses": [clause],
        "filters": None,
        "sort": normalized_sort,
        "order": normalized_order,
    }
