#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
import datetime
import functools
import logging

from tornado.ioloop import IOLoop

from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.i18n import _
from webserver.services.data_export import (
    EXPORT_FORMATS,
    collect_export_data,
    release_export,
    render_export,
    try_acquire_export,
)


def _collect_in_thread(settings, db):
    """在线程池中读取数据：使用独立 session，Calibre 读取加 BaseHandler._db_lock。"""
    session = settings["SessionMaker"]()
    try:
        return collect_export_data(session, db, lock=BaseHandler._db_lock)
    finally:
        session.close()


class AdminExport(BaseHandler):
    @js
    @is_admin
    async def get(self):
        fmt = self.get_argument("format", None)
        if fmt is None or fmt not in EXPORT_FORMATS:
            return {"err": "params.invalid", "msg": _("导出格式无效")}
        if not try_acquire_export():
            return {"err": "export.busy", "msg": _("已有导出任务正在进行，请稍后重试")}
        try:
            loop = IOLoop.current()
            # 数据读取与工作簿/压缩生成都放入线程池执行，不阻塞事件循环。
            data, columns = await loop.run_in_executor(None, functools.partial(_collect_in_thread, self.settings, self.db))
            payload = await loop.run_in_executor(None, functools.partial(render_export, fmt, data, columns))
        except Exception:
            logging.exception("admin data export failed")
            return {"err": "export.failed", "msg": _("导出失败")}
        finally:
            release_export()
        timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        ext = "xlsx" if fmt == "xlsx" else "zip"
        filename = "talebook-export-%s.%s" % (timestamp, ext)
        self.set_header("Cache-Control", "no-store")
        if fmt == "xlsx":
            self.set_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        else:
            self.set_header("Content-Type", "application/zip")
        self.set_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        # 文件响应沿用 JSON 接口的 CORS 规则（仅同站来源）。
        BaseHandler.set_cors_headers(self)
        self.write(payload)
        self.finish()
        return None


def routes():
    return [(r"/api/admin/export", AdminExport)]
