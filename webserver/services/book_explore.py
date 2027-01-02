#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""图书探索：沿当前书籍的元数据维度查找相关书籍。

只读实现。所有候选书都会再用书库缓存核对一次字段值，确保「维度值严格取自当前书」
的匹配语义不受 calibre 搜索语法影响；调用方负责逐本按可见性口径过滤。
"""

import logging

from webserver.i18n import _


MAX_VALUE_LENGTH = 200
DEFAULT_PAGE_SIZE = 12
MAX_PAGE_SIZE = 60
MAX_VALUES_PER_DIMENSION = 30
MAX_VALUES_SCANNED = 60

DIMENSIONS = (
    {"key": "author", "field": "authors", "label": _("作者")},
    {"key": "publisher", "field": "publisher", "label": _("出版社")},
    {"key": "tag", "field": "tags", "label": _("标签")},
    {"key": "series", "field": "series", "label": _("丛书")},
)

DIMENSION_BY_KEY = {dimension["key"]: dimension for dimension in DIMENSIONS}


def _escape_search_value(value):
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _field_values(field_value):
    """把字段值统一成名称列表。

    ``authors`` 和 ``tags`` 是名称元组，``publisher`` 和 ``series`` 是单个名称。
    """
    if field_value is None:
        return []
    if isinstance(field_value, str):
        value = field_value.strip()
        return [value] if value else []
    try:
        values = []
        for item in field_value:
            text = str(item).strip()
            if text:
                values.append(text)
        return values
    except TypeError:
        text = str(field_value).strip()
        return [text] if text else []


def _matches(field_value, value):
    folded = value.casefold()
    return any(candidate.casefold() == folded for candidate in _field_values(field_value))


class BookExploreService:
    """按维度查询与某本书相关的书库条目编号。

    ``hidden_ids`` 是当前访问者不可见的书籍编号（他人私藏、访客不可见的私藏书），
    由调用方用统一的可见性口径算好传入。
    """

    def __init__(self, cache, db, hidden_ids=None):
        self.cache = cache
        self.db = db
        self.hidden_ids = set(hidden_ids or ())

    def book_values(self, dimension, book_id):
        return _field_values(self.cache.field_for(dimension["field"], book_id))

    def resolve_value(self, book_id, dimension_key, value):
        """把请求里的维度值映射成当前书的规范值，取不到时返回 None。"""
        dimension = DIMENSION_BY_KEY.get(dimension_key)
        if dimension is None or not isinstance(value, str):
            return None
        values = self.book_values(dimension, book_id)
        if value in values:
            return value
        folded = value.casefold()
        for candidate in values:
            if candidate.casefold() == folded:
                return candidate
        return None

    def related_ids(self, book_id, dimension_key, value):
        """返回同维度的其它可见书籍编号，按入库时间倒序。"""
        dimension = DIMENSION_BY_KEY.get(dimension_key)
        if dimension is None:
            return []
        ids = self._search(dimension, value)
        ids = [candidate for candidate in ids if candidate != book_id]
        return self._sort_by_recency(ids)

    def dimensions(self, book_id):
        """返回当前书的可探索维度及其可见相关书数量。"""
        result = []
        for dimension in DIMENSIONS:
            try:
                values = self.book_values(dimension, book_id)
            except Exception:  # 书已从书库消失时按无维度处理
                logging.warning("读取探索维度失败: book_id=%s field=%s", book_id, dimension["field"], exc_info=True)
                values = []

            items = []
            union = set()
            for value in values[:MAX_VALUES_SCANNED]:
                if len(value) > MAX_VALUE_LENGTH:
                    continue
                ids = [candidate for candidate in self._search(dimension, value) if candidate != book_id]
                union.update(ids)
                items.append({"value": value, "count": len(ids)})

            items.sort(key=lambda item: (-item["count"], item["value"].casefold()))
            result.append(
                {
                    "key": dimension["key"],
                    "field": dimension["field"],
                    "label": dimension["label"],
                    "values": items[:MAX_VALUES_PER_DIMENSION],
                    "value_count": len(items),
                    "total": len(union),
                }
            )
        return result

    def _search(self, dimension, value):
        query = '%s:"=%s"' % (dimension["field"], _escape_search_value(value))
        try:
            candidates = self.db.search_getting_ids(query, "", sort_results=False, use_virtual_library=False)
        except Exception:
            logging.warning("探索维度查询失败: query=%s", query, exc_info=True)
            return []

        matched = []
        seen = set()
        for candidate in candidates or ():
            try:
                candidate = int(candidate)
            except (TypeError, ValueError):
                continue
            if candidate in seen or candidate in self.hidden_ids:
                continue
            seen.add(candidate)
            try:
                field_value = self.cache.field_for(dimension["field"], candidate)
            except Exception:
                # 书库条目在查询后已被删除，或缓存中不存在。
                continue
            if _matches(field_value, value):
                matched.append(candidate)
        return matched

    def _sort_by_recency(self, ids):
        def key(book_id):
            try:
                timestamp = self.cache.field_for("timestamp", book_id)
            except Exception:
                timestamp = None
            # 缺少时间戳的条目排在最后，同一时间按编号倒序保证分页稳定。
            return (timestamp is None, -(timestamp.timestamp() if timestamp is not None else 0), -book_id)

        return sorted(ids, key=key)
