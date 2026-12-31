# -*- coding: UTF-8 -*-
"""推送历史与下载计数的共享写入，供页面推送与站内 AI 助手共用。"""

import datetime
import time

from webserver import demo_mode
from webserver.models import Item


def record_push_history(session, settings, user, book):
    """把书加入读者的推送历史；游客与演示只读账号不写入。"""
    if session is None or user is None:
        return
    if demo_mode.is_demo_restricted(settings or {}, user):
        return
    extra = dict(user.extra or {})
    history = list(extra.get("push_history") or [])
    for value in history[:12]:
        if value.get("id") == book["id"]:
            return
    history.insert(
        0,
        {
            "id": book["id"],
            "title": book.get("title") or "",
            "timestamp": int(time.time()),
        },
    )
    # 一条历史约 100 字节，SQLite 最大 32KB；5 类历史各保留 60 条。
    extra["push_history"] = history[:60]
    if user.extra is None:
        user.extra = extra
    else:
        user.extra.update(extra)
    user.save()


def count_download_increase(session, settings, user, cache, book_id, count_download=1):
    """增加书籍的下载/推送计数；演示只读账号不写入。"""
    if session is None:
        return
    if demo_mode.is_demo_restricted(settings or {}, user):
        return
    try:
        item = session.query(Item).filter(Item.book_id == book_id).one()
    except Exception:  # noqa: BLE001 - 缺少计数记录时新建
        item = Item()
        item.book_id = book_id
        try:
            item.create_time = cache.field_for("timestamp", book_id)
        except Exception:  # noqa: BLE001
            item.create_time = datetime.datetime.now()
    item.count_download += count_download
    item.save()


def record_book_push(session, settings, user, cache, book, count_download=1):
    """记录一次推送：写入推送历史并增加书籍下载/推送统计。"""
    record_push_history(session, settings, user, book)
    count_download_increase(session, settings, user, cache, book["id"], count_download)
