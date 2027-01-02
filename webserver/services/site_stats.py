#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""站点基础统计的共享实现。

统计基于 Calibre 内存缓存与书库 SQLite 聚合查询，并按当前访问者可见的书籍过滤，
供系统信息（/api/user/info）与只读站点统计接口（/api/site/stats）复用。
"""

import json


COUNT_KEYS = ("books", "tags", "authors", "publishers", "series", "formats")


def visible_library_stats(handler):
    """返回当前访问者可见书库的计数与最后修改日期。"""
    db = handler.db
    with handler._db_lock:
        last_modified = db.last_modified()
        mtime = last_modified.strftime("%Y-%m-%d") if last_modified else ""
        if not handler.can_view_books():
            stats = {key: 0 for key in COUNT_KEYS}
        else:
            private_book_ids = handler._get_private_book_ids()
            stats = {"books": len(handler.cache.all_book_ids() - private_book_ids)}
            if private_book_ids:
                # 与分类列表一致：只统计当前访问者可见书籍关联的分类与格式。
                where = " WHERE book NOT IN (SELECT value FROM json_each(?))"
                params = (json.dumps(sorted(private_book_ids)),)
                for key, table, column in (
                    ("tags", "books_tags_link", "tag"),
                    ("authors", "books_authors_link", "author"),
                    ("publishers", "books_publishers_link", "publisher"),
                    ("series", "books_series_link", "series"),
                    ("formats", "data", "format"),
                ):
                    sql = "SELECT COUNT(DISTINCT %s) FROM %s%s" % (column, table, where)
                    stats[key] = handler.cache.backend.conn.get(sql, params)[0][0]
            else:
                stats["formats"] = handler.cache.backend.conn.get("SELECT COUNT(DISTINCT format) FROM data")[0][0]
                stats["tags"] = len(db.all_tags())
                stats["authors"] = len(db.all_authors())
                stats["publishers"] = len(db.all_publishers())
                stats["series"] = len(db.all_series())
        result = {key: stats[key] for key in COUNT_KEYS}
        result["mtime"] = mtime
    return result
