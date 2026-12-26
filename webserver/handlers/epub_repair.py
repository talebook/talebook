# -*- coding: utf-8 -*-
"""EPUB 结构修复管理接口（仅管理员）。"""

import logging

import tornado.escape

from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.i18n import _
from webserver.plugins.tool.epub_repair.provider import reconverter_available
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.epub_repair import VALID_MODES, VALID_SAVE_MODES, EpubRepairService


class AdminBookEpubRepair(BaseHandler):
    """GET 查看批量任务状态；POST 启动检测或修复后台任务。"""

    @js
    @is_admin
    def get(self):
        return {
            "err": "ok",
            "status": EpubRepairService().status(),
            "options": {
                "modes": list(VALID_MODES),
                "save_modes": list(VALID_SAVE_MODES),
                "force_reconvert_available": reconverter_available(),
            },
        }

    @js
    @is_admin
    def post(self):
        try:
            req = tornado.escape.json_decode(self.request.body or b"{}")
        except Exception:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        if not isinstance(req, dict):
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}

        mode = str(req.get("mode") or "detect").strip().lower()
        if mode not in VALID_MODES:
            return {"err": "params.mode.invalid", "msg": _("参数错误：mode 必须为 detect 或 repair")}
        save_mode = str(req.get("save_mode") or "overwrite").strip().lower()
        if save_mode not in VALID_SAVE_MODES:
            return {"err": "params.save_mode.invalid", "msg": _("参数错误：save_mode 必须为 overwrite 或 new")}

        idlist = req.get("idlist")
        if idlist is not None:
            if not isinstance(idlist, list) or any(type(item) is not int or item <= 0 for item in idlist):
                return {"err": "params.error.idlist", "msg": _("参数错误, 指定了无效的书籍id列表")}

        force_reconvert = bool(req.get("force_reconvert"))
        service = EpubRepairService()
        try:
            task_id = service.start(self.current_user.id, mode, idlist or None, save_mode, force_reconvert)
        except Exception as err:
            from webserver.plugins.tool.epub_repair.repair_lib import EpubRepairError

            if isinstance(err, EpubRepairError):
                if service.status()["is_running"]:
                    return {"err": "task.running", "msg": str(err)}
                return {"err": err.code or "params.invalid", "msg": str(err)}
            logging.warning("[epub_repair] failed to start task: %s", err)
            return {"err": "task.unavailable", "msg": _("后台任务暂时不可用，请稍后再试")}

        status = service.status()
        label = _("检测") if mode == "detect" else _("修复")
        return {
            "err": "ok",
            "msg": _("EPUB 结构%s任务已启动，右上角可以查看进度") % label,
            "task_id": task_id,
            "status": status,
        }


class AdminBookEpubRepairCancel(BaseHandler):
    """取消运行中的 EPUB 结构修复任务。"""

    @js
    @is_admin
    def post(self):
        try:
            body = self.request.body or b"{}"
            req = tornado.escape.json_decode(body)
            task_id = req.get("task_id") if isinstance(req, dict) else None
            if task_id is not None:
                task_id = int(task_id)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数错误：缺少有效的 task_id")}

        background = BackgroundService()
        if task_id is None:
            service = EpubRepairService()
            task_id = service.status().get("task_id")
            if task_id is None:
                for task in background.get_running_tasks(limit=50):
                    if task.get("service_type") == BackgroundTask.SERVICE_TYPE_EPUB_REPAIR:
                        task_id = task.get("id")
                        break
        task = background.get_task(task_id) if task_id else None
        if not task or task.get("service_type") != BackgroundTask.SERVICE_TYPE_EPUB_REPAIR:
            return {"err": "task.not_found", "msg": _("EPUB 结构修复任务不存在")}
        if task.get("status") != BackgroundTask.STATUS_RUNNING:
            return {"err": "task.not_running", "msg": _("任务已结束，无需取消")}
        background.cancel_task(task_id)
        logging.info("[epub_repair] cancel requested for task %s", task_id)
        return {"err": "ok", "msg": _("已请求取消 EPUB 结构修复任务"), "task_id": task_id}


def routes():
    return [
        (r"/api/admin/book/epub-repair", AdminBookEpubRepair),
        (r"/api/admin/book/epub-repair/cancel", AdminBookEpubRepairCancel),
    ]
