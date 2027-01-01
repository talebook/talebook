#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
import datetime
import functools
import logging

from tornado.ioloop import IOLoop

from webserver.handlers.base import BaseHandler, auth, js
from webserver.i18n import _
from webserver.services.data_export import collect_export_data, render_export

EXPORT_FORMATS = ("xlsx", "csv")


class AdminExport(BaseHandler):
    @js
    @auth
    async def get(self):
        if not self.admin_user:
            return {"err": "permission.not_admin", "msg": _("当前用户非管理员")}
        fmt = self.get_argument("format", None)
        if fmt is None or fmt not in EXPORT_FORMATS:
            return {"err": "params.invalid", "msg": _("导出格式无效")}
        try:
            # 数据读取与导出文件生成放入线程池执行，不阻塞事件循环。
            data = await IOLoop.current().run_in_executor(None, functools.partial(collect_export_data, self))
            payload = render_export(fmt, data)
        except Exception:
            logging.exception("admin data export failed")
            return {"err": "export.failed", "msg": _("导出失败")}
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
