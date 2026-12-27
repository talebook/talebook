#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""格式精简后台任务：只删除书籍仍保留其他格式时的目标格式。"""

import logging
import threading
import time

from webserver.i18n import _
from webserver.plugins.tool.format_pruning.provider import (
    FormatPruningError,
    expand_formats,
    list_format_groups,
    normalize_groups,
)
from webserver.services import AsyncService
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.external_index import remove_formats_preserving_external_files


MAX_ERROR_ITEMS = 50
TASK_RUNNING_MESSAGE = "有格式精简任务正在运行中，请稍后再试"


class FormatPruningService(AsyncService):
    """按格式组批量清理书库格式，带后台任务进度、取消与站内通知。"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._state_lock = threading.Lock()
        self.is_running = False
        self.dry_run = False
        self.groups = []
        self.checked = 0
        self.cleaned = 0
        self.deleted_formats = 0
        self.protected = 0
        self.skipped = 0
        self.failed = 0
        self.errors = []
        self.last_message = ""
        self.task_id = None
        self._total = 0
        self._initialized = True
        AsyncService.__init__(self)

    def _active_task(self):
        service = BackgroundService()
        if self.task_id:
            task = service.get_task(self.task_id)
            if task:
                return task
        self._refresh_task_id()
        return service.get_task(self.task_id) if self.task_id else None

    def _refresh_task_id(self):
        if self.task_id:
            return
        for task in BackgroundService().get_running_tasks(limit=50):
            if task.get("service_type") == BackgroundTask.SERVICE_TYPE_FORMAT_PRUNE:
                self.task_id = task.get("id")
                return

    def status(self):
        with self._state_lock:
            task = self._active_task()
            return {
                "is_running": bool(self.is_running),
                "task_id": self.task_id,
                "dry_run": self.dry_run,
                "groups": list(self.groups),
                "total": self._total,
                "checked": self.checked,
                "cleaned": self.cleaned,
                "deleted_formats": self.deleted_formats,
                "protected": self.protected,
                "skipped": self.skipped,
                "failed": self.failed,
                "errors": list(self.errors),
                "last_message": self.last_message,
                "task": task,
            }

    def start(self, user_id, groups, idlist=None, dry_run=False):
        """同步校验并占位，再把实际清理排入后台线程队列。

        请求线程只做参数校验，不在请求线程里执行书库清理；
        占位在锁内完成，避免两个并发请求同时启动任务。
        """
        selected = normalize_groups(groups)
        with self._state_lock:
            if self.is_running:
                raise FormatPruningError(TASK_RUNNING_MESSAGE)
            self.is_running = True
            self.dry_run = bool(dry_run)
            self.groups = list(selected)
            self.checked = 0
            self.cleaned = 0
            self.deleted_formats = 0
            self.protected = 0
            self.skipped = 0
            self.failed = 0
            self.errors = []
            self.last_message = ""
            self.task_id = None
            self._total = 0
        try:
            self.prune(user_id, selected, list(idlist) if idlist else None, bool(dry_run))
        except Exception:
            with self._state_lock:
                self.is_running = False
            raise

    def _cancelled(self):
        task = BackgroundService().get_task(self.task_id) if self.task_id else None
        return bool(task and task.get("status") == BackgroundTask.STATUS_CANCELLED)

    def _progress_data(self):
        return {
            "total": self._total,
            "processed": self.checked,
            "checked": self.checked,
            "cleaned": self.cleaned,
            "deleted_formats": self.deleted_formats,
            "protected": self.protected,
            "skipped": self.skipped,
            "failed": self.failed,
            "dry_run": self.dry_run,
        }

    def _update_task(self, done_book_id=None, progress=None):
        if not self.task_id:
            return
        if progress is None:
            progress = int(self.checked * 100 / self._total) if self._total else 100
        data = self._progress_data()
        if done_book_id is not None:
            data["current_book_id"] = done_book_id
        BackgroundService().update_progress(self.task_id, progress, data)

    def _record_error(self, book_id, error):
        self.failed += 1
        if len(self.errors) < MAX_ERROR_ITEMS:
            self.errors.append({"book_id": book_id, "error": str(error)[:300]})

    @AsyncService.register_service
    def prune(self, user_id, groups=(), idlist=None, dry_run=False):
        try:
            selected = list(groups) if groups else normalize_groups(groups)
            target_formats = set(expand_formats(selected))
        except FormatPruningError as err:
            self.last_message = _("格式精简失败：%s") % err
            self.add_msg(user_id, "danger", self.last_message)
            with self._state_lock:
                self.is_running = False
            return

        book_ids = list(idlist) if idlist else list(self.db.all_book_ids())
        self._total = len(book_ids)
        start_time = time.time()
        label = _("格式精简检查") if dry_run else _("格式精简")
        self.add_msg(user_id, "success", _("%s任务已启动") % label)
        try:
            task = BackgroundService().update_task(
                service_type=BackgroundTask.SERVICE_TYPE_FORMAT_PRUNE,
                service_item=label,
                progress=0,
                progress_data=self._progress_data(),
            )
            self.task_id = task.id
            self._update_task(progress=0)
        except Exception as err:
            logging.warning("[format_pruning] failed to create background task: %s", err)
            self.task_id = None

        cancelled = False
        try:
            for index, book_id in enumerate(book_ids, start=1):
                if self._cancelled():
                    cancelled = True
                    break
                self._process_book(book_id, target_formats)
                self.checked = index
                self._update_task(book_id)
            if not cancelled and self._cancelled():
                # 管理员可能在最后一本书处理期间取消任务，循环结束后仍需按取消处理，
                # 避免 complete_task 把已取消的任务覆盖回 completed。
                cancelled = True
            if cancelled:
                if self.task_id:
                    task = BackgroundService().get_task(self.task_id)
                    if task and task.get("status") == BackgroundTask.STATUS_RUNNING:
                        BackgroundService().cancel_task(self.task_id)
                self.last_message = _("格式精简任务已取消，已检查 %d 本书") % self.checked
                self.add_msg(user_id, "warning", self.last_message)
            else:
                self._update_task(progress=100)
                if self.task_id:
                    BackgroundService().complete_task(self.task_id)
                self._notify_summary(user_id, start_time)
        except Exception as err:
            logging.exception("[format_pruning] task failed: %s", err)
            self.last_message = _("格式精简任务失败：%s") % err
            if self.task_id:
                BackgroundService().complete_task(self.task_id, error_message=self.last_message)
            self.add_msg(user_id, "danger", self.last_message)
        finally:
            with self._state_lock:
                self.is_running = False
            # 同步模式（测试或被内联执行）下释放服务线程本地 session。
            self.close_session()

    def _process_book(self, book_id, target_formats):
        try:
            if not self.db.has_id(int(book_id)):
                self._record_error(book_id, "书籍不存在")
                return
            mi = self.db.get_metadata(book_id, index_is_id=True)
            if mi is None:
                self._record_error(book_id, "书籍不存在")
                return
            formats = [str(fmt).upper() for fmt in (mi.formats or [])]
            existing = [fmt for fmt in formats if fmt in target_formats]
            if not existing:
                self.skipped += 1
                return
            remaining = [fmt for fmt in formats if fmt not in existing]
            if not remaining:
                # 只删除仍保留至少一个其他格式的书籍的目标格式。
                self.protected += 1
                return
            if self.dry_run:
                self.deleted_formats += len(existing)
                self.cleaned += 1
                return
            remove_formats_preserving_external_files(self.db, self.session, int(book_id), existing)
            self.deleted_formats += len(existing)
            self.cleaned += 1
        except Exception as err:
            logging.warning("[format_pruning] book_id=%s failed: %s", book_id, err)
            self._record_error(book_id, err)

    def _notify_summary(self, user_id, start_time):
        elapsed = int(time.time() - start_time)
        verb = _("检查") if self.dry_run else _("清理")
        self.last_message = _(
            "格式精简任务已完成：%s %d 本书，删除 %d 个格式，跳过 %d 本，保留 %d 本，失败 %d 本，耗时 %d 秒"
        ) % (
            verb,
            self.cleaned,
            self.deleted_formats,
            self.skipped,
            self.protected,
            self.failed,
            elapsed,
        )
        status = "warning" if self.failed or self.protected else "success"
        self.add_msg(user_id, status, self.last_message)


def format_pruning_groups():
    return list_format_groups()
