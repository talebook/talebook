#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Rule-driven smart shelves backed by the TB-153 search query compiler."""

import datetime
import json

from webserver.i18n import _
from webserver.models import BOOK_LIST_NAME_MAX_LENGTH
from webserver.services.search_query import compile_search_request


def _iso(value):
    return value.isoformat() if value else None


def _json_filters(filters):
    if not filters:
        return ""
    if isinstance(filters, str):
        return filters
    return json.dumps(filters, ensure_ascii=False)


def compile_shelf(query="", filters=None, sort="", order=""):
    """Compile saved criteria with the same validation rules as /api/search."""
    return compile_search_request(
        name=query if isinstance(query, str) else "",
        filters=_json_filters(filters),
        sort=sort if isinstance(sort, str) else "",
        order=order if isinstance(order, str) else "",
    )


def _clean_name(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > BOOK_LIST_NAME_MAX_LENGTH:
        return None
    return value


def validate_shelf_payload(data, existing=None):
    """Validate create/update payload and return (values, error)."""
    if not isinstance(data, dict):
        return None, {"err": "params.invalid", "msg": _("请求参数格式错误")}

    name = _clean_name(data.get("name")) if "name" in data or existing is None else existing.name
    if name is None:
        return None, {"err": "params.name.invalid", "msg": _("请输入 1 到 100 个字符的智能书架名称")}

    if "query" in data:
        query = data.get("query")
    elif existing is not None:
        query = existing.query
    else:
        query = ""
    if query is None:
        query = ""
    if not isinstance(query, str):
        return None, {"err": "params.invalid", "msg": _("请求参数格式错误")}

    if "filters" in data:
        filters = data.get("filters")
    elif existing is not None:
        filters = dict(existing.filters or {})
    else:
        filters = {}
    if filters is None or filters == "":
        filters = {}
    if not isinstance(filters, (dict, str)):
        return None, {"err": "params.invalid", "msg": _("请求参数格式错误")}
    if isinstance(filters, str):
        try:
            filters = json.loads(filters) if filters.strip() else {}
        except ValueError:
            return None, {"err": "params.search.invalid", "msg": _("搜索条件有误"), "errors": []}
        if not isinstance(filters, dict):
            return None, {"err": "params.search.invalid", "msg": _("搜索条件有误"), "errors": []}

    sort = data.get("sort", existing.sort if existing is not None else "")
    order = data.get("order", existing.order if existing is not None else "")
    sort = "" if sort is None else sort
    order = "" if order is None else order
    if not isinstance(sort, str) or not isinstance(order, str):
        return None, {"err": "params.invalid", "msg": _("请求参数格式错误")}

    compiled = compile_shelf(query.strip(), filters, sort.strip(), order.strip().lower())
    if compiled["errors"]:
        return None, {
            "err": "params.search.invalid",
            "msg": _("搜索条件有误"),
            "errors": compiled["errors"],
        }
    return {
        "name": name,
        "query": query.strip(),
        "filters": filters,
        "sort": sort.strip(),
        "order": order.strip().lower(),
        "compiled": compiled,
    }, None


def serialize_shelf(shelf):
    compiled = compile_shelf(shelf.query or "", dict(shelf.filters or {}), shelf.sort or "", shelf.order or "")
    return {
        "id": shelf.id,
        "name": shelf.name,
        "query": shelf.query or "",
        "filters": dict(shelf.filters or {}),
        "sort": shelf.sort or "",
        "order": shelf.order or "",
        "canonical_query": compiled["canonical_query"],
        "human_readable": compiled["human_readable"],
        "create_time": _iso(shelf.create_time),
        "update_time": _iso(shelf.update_time),
    }


def touch_shelf(shelf, values):
    shelf.name = values["name"]
    shelf.query = values["query"]
    shelf.filters = values["filters"]
    shelf.sort = values["sort"]
    shelf.order = values["order"]
    shelf.update_time = datetime.datetime.now()
    return shelf
