# -*- coding: utf-8 -*-
"""格式精简管理接口（仅管理员）。"""

import logging

import tornado.escape

from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.i18n import _
from webserver.plugins.tool.format_pruning.provider import (
    FORMAT_GROUP_KEYS,
    FormatPruningError,
    list_format_groups,
    normalize_groups,
)
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.format_pruning import FormatPruningService
from webserver.services.plugin_runtime import PluginRuntime


def _error_code(value):
    return str(value or "").lower()


class AdminBookFormatPruning(BaseHandler):
    """GET 查看格式组与任务状态；POST 启动检查/清理后台任务。"""

    @js
    @is_admin
    def get(self):
        return {
            "err": "ok",
            "groups": list_format_groups(),
            "status": FormatPruningService().status(),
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

        groups = req.get("groups")
        if not isinstance(groups, (list, tuple)) or not groups:
            return {"err": "params.groups.empty", "msg": _("请至少选择一个要清理的格式组")}
        try:
            normalized = normalize_groups(groups)
        except FormatPruningError as err:
            all_selected = {_error_code(g) for g in groups} >= set(FORMAT_GROUP_KEYS)
            return {"err": "params.groups.all" if all_selected else "params.groups.invalid", "msg": str(err)}

        idlist = req.get("idlist")
        if "idlist" in req:
            if not isinstance(idlist, list) or any(type(item) is not int or item <= 0 for item in idlist):
                return {"err": "params.error.idlist", "msg": _("参数错误, 指定了无效的书籍id列表")}

        dry_run = req.get("dry_run", False)
        if not isinstance(dry_run, bool):
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        providers = PluginRuntime(self.session, self.settings).enabled_providers()
        if not any(provider.manifest["id"] == "talebook.tool.format-pruning" for provider in providers):
            return {"err": "plugin.disabled", "msg": _("格式精简插件未启用")}
        service = FormatPruningService()
        try:
            service.start(self.current_user.id, normalized, idlist, dry_run)
        except FormatPruningError as err:
            if service.status()["is_running"]:
                return {"err": "task.running", "msg": str(err)}
            return {"err": "params.groups.invalid", "msg": str(err)}
        except RuntimeError as err:
            logging.warning("[format_pruning] failed to start task: %s", err)
            return {"err": "task.unavailable", "msg": _("后台任务暂时不可用，请稍后再试")}

        status = service.status()
        label = _("检查") if dry_run else _("清理")
        return {
            "err": "ok",
            "msg": _("格式精简%s任务已启动，右上角可以查看进度") % label,
            "task_id": status.get("task_id"),
            "status": status,
        }


class AdminBookFormatPruningCancel(BaseHandler):
    """取消运行中的格式精简任务。"""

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
            service = FormatPruningService()
            task_id = service.status().get("task_id")
            if task_id is None:
                for task in background.get_running_tasks(limit=50):
                    if task.get("service_type") == BackgroundTask.SERVICE_TYPE_FORMAT_PRUNE:
                        task_id = task.get("id")
                        break
        task = background.get_task(task_id) if task_id else None
        if not task or task.get("service_type") != BackgroundTask.SERVICE_TYPE_FORMAT_PRUNE:
            return {"err": "task.not_found", "msg": _("格式精简任务不存在")}
        if task.get("status") != BackgroundTask.STATUS_RUNNING:
            return {"err": "task.not_running", "msg": _("任务已结束，无需取消")}
        background.cancel_task(task_id)
        logging.info("[format_pruning] cancel requested for task %s", task_id)
        return {"err": "ok", "msg": _("已请求取消格式精简任务"), "task_id": task_id}


def routes():
    return [
        (r"/api/admin/book/format-pruning", AdminBookFormatPruning),
        (r"/api/admin/book/format-pruning/cancel", AdminBookFormatPruningCancel),
    ]
