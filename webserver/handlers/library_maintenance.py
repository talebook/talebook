#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Admin read-only maintenance APIs: integrity, storage, duplicates, tags and diagnostics."""

import json

from webserver.base.trash_manager import TrashManager
from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.i18n import _
from webserver.services.diagnostics import build_diagnostics, export_json
from webserver.services.duplicate_review import review as review_duplicates
from webserver.services.library_integrity import capture_baseline
from webserver.services.library_integrity import scan as scan_integrity
from webserver.services.storage_attribution import summarize as summarize_storage
from webserver.services.tag_governance import (
    TagGovernanceError,
    apply_rename,
    serialize_snapshot,
    undo_rename,
)
from webserver.services.tag_governance import history as rename_history
from webserver.services.tag_governance import preview as preview_rename


def _json_body(handler):
    try:
        data = json.loads(handler.request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _flag(value, default=True):
    if value is None or value == "":
        return default
    return str(value).strip().lower() not in ("0", "false", "no", "off")


class AdminLibraryIntegrity(BaseHandler):
    @js
    @is_admin
    def get(self):
        try:
            page = int(self.get_argument("page", 1))
            page_size = int(self.get_argument("page_size", 50))
        except (TypeError, ValueError):
            return {"err": "params.pagination.invalid", "msg": _("分页参数无效")}
        if page < 1 or page_size < 1 or page_size > 200:
            return {"err": "params.pagination.invalid", "msg": _("分页参数无效")}
        hash_check = _flag(self.get_argument("hash_check", None), default=True)
        return scan_integrity(self.cache, self.session, page=page, page_size=page_size, hash_check=hash_check)


class AdminLibraryIntegrityBaseline(BaseHandler):
    @js
    @is_admin
    def post(self):
        result = capture_baseline(self.session, self.cache)
        return {"err": "ok", **result, "msg": _("已更新文件完整性基线")}


class AdminStorageAttribution(BaseHandler):
    @js
    @is_admin
    def get(self):
        try:
            top = int(self.get_argument("top", 10))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("参数错误")}
        if top < 1 or top > 50:
            return {"err": "params.invalid", "msg": _("参数错误")}
        include_duplicates = _flag(self.get_argument("duplicates", None), default=True)
        return summarize_storage(self.cache, top=top, include_duplicates=include_duplicates)


class AdminStorageReclaim(BaseHandler):
    @js
    @is_admin
    def post(self):
        data = _json_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        if data.get("confirm") is not True:
            return {"err": "params.confirm", "msg": _("请确认清理回收站与上传暂存")}
        scope = str(data.get("scope") or "all").strip().lower()
        if scope != "all":
            return {"err": "params.scope.invalid", "msg": _("仅支持清理全部可回收暂存")}
        errors = TrashManager.clear_trashs()
        if errors:
            return {"err": "storage.reclaim.failed", "msg": _("清理失败：%s") % "; ".join(errors)}
        try:
            sizes = TrashManager.get_trash_sizes()
        except Exception:
            sizes = {"trash": 0, "upload": 0}
        return {"err": "ok", "msg": _("已清理 Calibre 回收站及上传暂存"), "sizes": sizes}


class AdminDuplicateReview(BaseHandler):
    @js
    @is_admin
    def get(self):
        try:
            page = int(self.get_argument("page", 1))
            page_size = int(self.get_argument("page_size", 20))
        except (TypeError, ValueError):
            return {"err": "params.pagination.invalid", "msg": _("分页参数无效")}
        if page < 1 or page_size < 1 or page_size > 100:
            return {"err": "params.pagination.invalid", "msg": _("分页参数无效")}
        reason = self.get_argument("reason", "").strip() or None
        if reason is not None and reason not in ("title_author", "isbn"):
            return {"err": "params.reason.invalid", "msg": _("重复原因参数无效")}
        return review_duplicates(self.cache, page=page, page_size=page_size, reason=reason)


class AdminDiagnostics(BaseHandler):
    @js
    @is_admin
    def get(self):
        self.set_header("Cache-Control", "private, no-store")
        return {"err": "ok", "diagnostics": build_diagnostics(cache=self.cache)}


class AdminDiagnosticsExport(BaseHandler):
    def get(self):
        self.set_header("Cache-Control", "private, no-store")
        if not self.current_user:
            self.set_status(403)
            if getattr(self, "inactive_user", None) is not None:
                self.finish({"err": "user.activation_required", "msg": _("账号尚未激活")})
            else:
                self.finish({"err": "user.need_login", "msg": _("请先登录")})
            return
        if not self.admin_user:
            self.set_status(403)
            self.finish({"err": "permission.not_admin", "msg": _("当前用户非管理员")})
            return
        payload = export_json(build_diagnostics(cache=self.cache))
        body = payload.encode("utf-8")
        self.set_header("Content-Type", "application/json; charset=utf-8")
        self.set_header("Content-Disposition", 'attachment; filename="talebook-diagnostics.json"')
        self.set_header("Content-Length", str(len(body)))
        self.finish(body)


class AdminTagPreview(BaseHandler):
    @js
    @is_admin
    def get(self):
        old_name = self.get_argument("old_name", "")
        new_name = self.get_argument("new_name", "")
        try:
            return preview_rename(self.cache, old_name, new_name)
        except TagGovernanceError as err:
            return {"err": err.code, "msg": err.message}


class AdminTagRename(BaseHandler):
    @js
    @is_admin
    def post(self):
        data = _json_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        try:
            snapshot = apply_rename(
                self.session,
                self.cache,
                self.db,
                self.current_user.id,
                data.get("old_name"),
                data.get("new_name"),
            )
        except TagGovernanceError as err:
            return {"err": err.code, "msg": err.message}
        return {
            "err": "ok",
            "msg": _("标签重命名成功"),
            "snapshot": serialize_snapshot(snapshot),
        }


class AdminTagUndo(BaseHandler):
    @js
    @is_admin
    def post(self):
        data = _json_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        snapshot_id = data.get("snapshot_id")
        if type(snapshot_id) is not int or snapshot_id <= 0:
            return {"err": "params.snapshot.invalid", "msg": _("快照编号无效")}
        try:
            result = undo_rename(self.session, self.cache, self.db, snapshot_id, self.current_user.id)
        except TagGovernanceError as err:
            return {"err": err.code, "msg": err.message}
        return {"err": "ok", "msg": _("已撤销标签重命名"), **result}


class AdminTagRenameHistory(BaseHandler):
    @js
    @is_admin
    def get(self):
        return {"err": "ok", "history": rename_history(self.session)}


def routes():
    return [
        (r"/api/admin/library/integrity", AdminLibraryIntegrity),
        (r"/api/admin/library/integrity/baseline", AdminLibraryIntegrityBaseline),
        (r"/api/admin/storage/attribution", AdminStorageAttribution),
        (r"/api/admin/storage/reclaim", AdminStorageReclaim),
        (r"/api/admin/duplicate/review", AdminDuplicateReview),
        (r"/api/admin/diagnostics", AdminDiagnostics),
        (r"/api/admin/diagnostics/export", AdminDiagnosticsExport),
        (r"/api/admin/tag/preview", AdminTagPreview),
        (r"/api/admin/tag/rename", AdminTagRename),
        (r"/api/admin/tag/undo", AdminTagUndo),
        (r"/api/admin/tag/rename/history", AdminTagRenameHistory),
    ]
