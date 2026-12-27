#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""丛书卷序的解析、排序与异常提示。

Calibre 以 ``books.series_index`` 保存一本书在丛书内的位置，允许整数和
小数（例如 0.5、2.5）。这里集中处理 API 输入校验与读取路径的归一化，
避免格式化、编辑和丛书详情各自维护一套规则。
"""

import datetime
import math


SERIES_INDEX_DEFAULT = 1.0
SERIES_SORT_MODES = ("series_index", "title", "pubdate")


class InvalidSeriesIndex(ValueError):
    """卷序参数不是合法的非负有限数字。"""


def parse_series_index(value):
    """解析编辑接口传入的卷序。

    返回 ``None`` 表示调用方提交了空值或删除标记，由编辑接口恢复 Calibre
    默认值；返回 ``float`` 表示显式卷序。非法值抛出 ``InvalidSeriesIndex``。
    """
    if isinstance(value, bool):
        raise InvalidSeriesIndex(value)
    if value is None:
        return None
    if isinstance(value, list):
        if value == ["__DELETE__"]:
            return None
        raise InvalidSeriesIndex(value)
    if isinstance(value, str):
        text = value.strip()
        if text in ("", "__DELETE__"):
            return None
        try:
            number = float(text)
        except ValueError as exc:
            raise InvalidSeriesIndex(value) from exc
    elif isinstance(value, (int, float)):
        try:
            number = float(value)
        except OverflowError as exc:
            raise InvalidSeriesIndex(value) from exc
    else:
        raise InvalidSeriesIndex(value)
    if not math.isfinite(number) or number < 0:
        raise InvalidSeriesIndex(value)
    return number


def book_series_index(book):
    """读取一本书当前有效的卷序；没有丛书或值非法时返回 ``None``。"""
    if not str(book.get("series") or "").strip():
        return None
    value = book.get("series_index")
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _title_key(book):
    return (str(book.get("title") or "").casefold(), int(book.get("id") or 0))


def _index_key(book):
    index = book_series_index(book)
    return (0, index) if index is not None else (1, 0.0)


def _pubdate_key(book):
    value = book.get("pubdate")
    if isinstance(value, datetime.datetime):
        return (0, -value.timestamp())
    if isinstance(value, datetime.date):
        return (0, -datetime.datetime(value.year, value.month, value.day).timestamp())
    if value:
        try:
            return (0, -datetime.datetime.fromisoformat(str(value)).timestamp())
        except ValueError:
            pass
    return (1, 0.0)


def sort_series_books(books, mode="series_index"):
    """返回按指定方式排序后的丛书书籍列表。

    默认按卷序升序，缺失或非法卷序排在最后；同卷序用书名和 ID 保证顺序
    稳定。也支持按书名或出版日期排序，非法 mode 回退到卷序排序。
    """
    mode = mode if mode in SERIES_SORT_MODES else "series_index"

    def sort_key(book):
        if mode == "title":
            return (_title_key(book), _index_key(book))
        if mode == "pubdate":
            return (_pubdate_key(book), _title_key(book), _index_key(book))
        return (_index_key(book), _title_key(book))

    return sorted(books, key=sort_key)


def series_index_warnings(books):
    """统计可见书籍中缺失卷序与重复卷序，供丛书详情非阻断提示。"""
    missing = []
    positions = {}
    for book in books:
        index = book_series_index(book)
        if index is None:
            missing.append(book.get("id"))
            continue
        positions.setdefault(index, []).append(book.get("id"))
    duplicates = [
        {"index": index, "book_ids": sorted(book_ids)} for index, book_ids in sorted(positions.items()) if len(book_ids) > 1
    ]
    return {"missing": missing, "duplicates": duplicates}
