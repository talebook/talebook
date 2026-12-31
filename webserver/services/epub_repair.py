#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""EPUB 结构修复后台任务：批量检测/修复，带进度、取消、通知、备份与失败回滚。"""

import logging
import os
import shutil
import tempfile
import threading
import time

from webserver.i18n import _
from webserver.plugins.tool.epub_repair.repair_lib import (
    EpubRepairError,
    inspect_epub,
    repair_epub,
)
from webserver.services import AsyncService
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.booktools import import_as_new_book, overwrite_format


MAX_ERROR_ITEMS = 50
TASK_RUNNING_MESSAGE = "已有 EPUB 结构修复任务正在运行中，请稍后再试"
VALID_MODES = ("detect", "repair")
VALID_SAVE_MODES = ("overwrite", "new")


class EpubRepairService(AsyncService):
    """批量检测/修复 EPUB 的后台服务。"""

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
        self.mode = "detect"
        self.save_mode = "overwrite"
        self.force_reconvert = False
        self.total = 0
        self.checked = 0
        self.repaired = 0
        self.skipped = 0
        self.clean = 0
        self.detected = 0
        self.failed = 0
        self.rejected = 0
        self.issues = 0
        self.errors = []
        self.backups = []
        self.new_book_ids = []
        self.last_message = ""
        self.task_id = None
        self._initialized = True
        AsyncService.__init__(self)

    def status(self):
        with self._state_lock:
            task = BackgroundService().get_task(self.task_id) if self.task_id else None
            return {
                "is_running": bool(self.is_running),
                "task_id": self.task_id,
                "mode": self.mode,
                "save_mode": self.save_mode,
                "force_reconvert": bool(self.force_reconvert),
                "total": self.total,
                "checked": self.checked,
                "repaired": self.repaired,
                "skipped": self.skipped,
                "clean": self.clean,
                "detected": self.detected,
                "failed": self.failed,
                "rejected": self.rejected,
                "issues": self.issues,
                "errors": list(self.errors),
                "backups": list(self.backups),
                "new_book_ids": list(self.new_book_ids),
                "last_message": self.last_message,
                "task": task,
            }

    def start(self, user_id, mode="detect", idlist=None, save_mode="overwrite", force_reconvert=False):
        mode = str(mode or "detect").strip().lower()
        save_mode = str(save_mode or "overwrite").strip().lower()
        if mode not in VALID_MODES:
            raise EpubRepairError("参数错误：mode 必须为 detect 或 repair", code="params.mode.invalid")
        if save_mode not in VALID_SAVE_MODES:
            raise EpubRepairError("参数错误：save_mode 必须为 overwrite 或 new", code="params.save_mode.invalid")
        if idlist is not None:
            if not isinstance(idlist, (list, tuple)) or any(type(item) is not int or item <= 0 for item in idlist):
                raise EpubRepairError("参数错误, 指定了无效的书籍id列表", code="params.error.idlist")
            idlist = [int(item) for item in idlist]
        with self._state_lock:
            if self.is_running:
                raise EpubRepairError(TASK_RUNNING_MESSAGE, code="task.running")
            self.is_running = True
            self.mode = mode
            self.save_mode = save_mode
            self.force_reconvert = bool(force_reconvert)
            self.total = 0
            self.checked = 0
            self.repaired = 0
            self.skipped = 0
            self.clean = 0
            self.detected = 0
            self.failed = 0
            self.rejected = 0
            self.issues = 0
            self.errors = []
            self.backups = []
            self.new_book_ids = []
            self.last_message = ""
            self.task_id = None
        try:
            label = _("EPUB 结构检测") if mode == "detect" else _("EPUB 结构修复")
            task = BackgroundService().update_task(
                service_type=BackgroundTask.SERVICE_TYPE_EPUB_REPAIR,
                service_item=label,
                progress=0,
                progress_data=self._progress_data(),
            )
            self.task_id = task.id
            self.process(user_id, self.task_id, mode, idlist if idlist else None, save_mode, bool(force_reconvert))
        except Exception as err:
            message = _("EPUB 结构修复任务启动失败：%s") % err
            with self._state_lock:
                self.is_running = False
                self.last_message = message
                task_id = self.task_id
            if task_id:
                task = BackgroundService().get_task(task_id)
                if task and task.get("status") == BackgroundTask.STATUS_RUNNING:
                    BackgroundService().complete_task(task_id, error_message=message)
            raise
        return self.task_id

    def _progress_data(self):
        return {
            "total": self.total,
            "processed": self.checked,
            "checked": self.checked,
            "repaired": self.repaired,
            "skipped": self.skipped,
            "clean": self.clean,
            "detected": self.detected,
            "failed": self.failed,
            "rejected": self.rejected,
            "issues": self.issues,
            "mode": self.mode,
            "save_mode": self.save_mode,
            "force_reconvert": self.force_reconvert,
        }

    def _update_task(self, done_book_id=None, progress=None):
        if not self.task_id:
            return
        if progress is None:
            progress = int(self.checked * 100 / self.total) if self.total else 100
        data = self._progress_data()
        if done_book_id is not None:
            data["current_book_id"] = done_book_id
        BackgroundService().update_progress(self.task_id, progress, data)

    def _cancelled(self):
        task = BackgroundService().get_task(self.task_id) if self.task_id else None
        return bool(task and task.get("status") == BackgroundTask.STATUS_CANCELLED)

    def _record_error(self, book_id, error, code=""):
        if len(self.errors) < MAX_ERROR_ITEMS:
            self.errors.append({"book_id": book_id, "error": str(error)[:300], "code": code})

    def _backup_dir(self):
        try:
            from webserver import loader

            convert_path = loader.get_settings().get("convert_path") or tempfile.gettempdir()
        except Exception:
            convert_path = tempfile.gettempdir()
        path = os.path.join(str(convert_path), "epub-repair-backups")
        os.makedirs(path, exist_ok=True)
        return path

    def _restore_backup(self, book_id, backup_state):
        backup_path = (backup_state or {}).get("backup_path")
        if not backup_path or not os.path.isfile(backup_path):
            return False
        with open(backup_path, "rb") as handle:
            self.db.add_format(book_id, "EPUB", handle, index_is_id=True)
        return True

    @AsyncService.register_service
    def process(self, user_id, task_id, mode="detect", idlist=None, save_mode="overwrite", force_reconvert=False):
        label = _("EPUB 结构检测") if mode == "detect" else _("EPUB 结构修复")
        try:
            self.task_id = task_id or self.task_id
            book_ids = list(idlist) if idlist else list(self.db.all_book_ids())
            self.total = len(book_ids)
            start_time = time.time()
            self._update_task(progress=0)
            self.add_msg(user_id, "success", _("%s任务已启动") % label)
        except Exception as err:
            logging.exception("[epub_repair] failed to initialize task: %s", err)
            self.last_message = _("%s任务失败：%s") % (label, err)
            if self.task_id and not self._cancelled():
                BackgroundService().complete_task(self.task_id, error_message=self.last_message)
            self.add_msg(user_id, "danger", self.last_message)
            with self._state_lock:
                self.is_running = False
            self.close_session()
            return

        cancelled = False
        try:
            for index, book_id in enumerate(book_ids, start=1):
                if self._cancelled():
                    cancelled = True
                    break
                self._process_book(book_id, mode, save_mode, force_reconvert, user_id)
                self.checked = index
                self._update_task(book_id)
            if not cancelled and self._cancelled():
                cancelled = True
            if cancelled:
                if self.task_id:
                    BackgroundService().cancel_task(self.task_id)
                self.last_message = _("EPUB 结构修复任务已取消，已检查 %d 本书") % self.checked
                self.add_msg(user_id, "warning", self.last_message)
            else:
                self._update_task(progress=100)
                if self.task_id:
                    BackgroundService().complete_task(self.task_id)
                self._notify_summary(user_id, mode, start_time)
        except Exception as err:
            logging.exception("[epub_repair] task failed: %s", err)
            self.last_message = _("EPUB 结构修复任务失败：%s") % err
            if self.task_id and not self._cancelled():
                BackgroundService().complete_task(self.task_id, error_message=self.last_message)
            self.add_msg(user_id, "danger", self.last_message)
        finally:
            with self._state_lock:
                self.is_running = False
            self.close_session()

    def _process_book(self, book_id, mode, save_mode, force_reconvert, user_id):
        try:
            if not self.db.has_id(int(book_id)):
                raise RuntimeError("书籍不存在")
            mi = self.db.get_metadata(book_id, index_is_id=True)
            if mi is None:
                raise RuntimeError("书籍不存在")
            formats = [str(fmt).upper() for fmt in (mi.formats or [])]
            if "EPUB" not in formats:
                self.skipped += 1
                return
            src = self.db.format_abspath(book_id, "EPUB", index_is_id=True)
            if not src or not os.path.isfile(src):
                raise RuntimeError("EPUB 文件不存在或无法读取")

            if mode == "detect":
                report = inspect_epub(src)
                if report.get("rejected"):
                    self.rejected += 1
                    self._record_error(
                        book_id, report.get("message") or "EPUB 无法修复", report.get("reject_code") or "rejected"
                    )
                    return
                issue_count = len(report.get("issues") or [])
                self.issues += issue_count
                if report.get("needs_reconvert") or issue_count:
                    self.detected += 1
                else:
                    self.clean += 1
                return

            report = inspect_epub(src)
            if report.get("rejected"):
                self.rejected += 1
                self._record_error(book_id, report.get("message") or "EPUB 无法修复", report.get("reject_code") or "rejected")
                return
            if not report.get("issues") and not report.get("needs_reconvert"):
                self.clean += 1
                return

            work_dir = tempfile.mkdtemp(prefix="talebook-epub-repair-")
            out_path = os.path.join(work_dir, "repaired.epub")
            try:
                repaired = repair_epub(src, out_path, force_reconvert=force_reconvert)
                self.issues += len(repaired.get("issues_before") or [])
                if save_mode == "new":
                    new_id = import_as_new_book(
                        self.db,
                        self.session,
                        book_id,
                        out_path,
                        title_suffix="（结构修复版）",
                        collector_id=user_id,
                    )
                    self.new_book_ids.append(new_id)
                    self.repaired += 1
                    return
                backup_state = {}
                try:
                    overwrite_format(
                        self.db,
                        book_id,
                        "EPUB",
                        out_path,
                        backup_dir=self._backup_dir(),
                        backup_state=backup_state,
                    )
                except Exception as write_err:
                    restored = self._restore_backup(book_id, backup_state)
                    suffix = "，已回滚原文件" if restored else "，回滚失败，请从备份目录恢复"
                    raise RuntimeError("写回原书失败%s：%s" % (suffix, write_err)) from write_err
                backup_path = backup_state.get("backup_path") or ""
                if backup_path:
                    self.backups.append({"book_id": book_id, "backup_path": backup_path})
                self.repaired += 1
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)
        except EpubRepairError as err:
            self.failed += 1
            self._record_error(book_id, err, getattr(err, "code", ""))
            logging.warning("[epub_repair] book_id=%s failed: %s", book_id, err)
        except Exception as err:
            self.failed += 1
            self._record_error(book_id, err)
            logging.warning("[epub_repair] book_id=%s failed: %s", book_id, err)

    def _notify_summary(self, user_id, mode, start_time):
        elapsed = int(time.time() - start_time)
        if mode == "detect":
            self.last_message = _(
                "EPUB 结构检测完成：检查 %d 本书，发现 %d 本有问题，共 %d 个问题，正常 %d 本，跳过 %d 本，拒绝 %d 本，失败 %d 本，耗时 %d 秒"
            ) % (self.checked, self.detected, self.issues, self.clean, self.skipped, self.rejected, self.failed, elapsed)
        else:
            self.last_message = _(
                "EPUB 结构修复完成：检查 %d 本书，修复 %d 本，无需处理 %d 本，跳过 %d 本，拒绝 %d 本，失败 %d 本，耗时 %d 秒"
            ) % (self.checked, self.repaired, self.clean, self.skipped, self.rejected, self.failed, elapsed)
        status = "warning" if self.failed or self.rejected or self.errors else "success"
        self.add_msg(user_id, status, self.last_message)
