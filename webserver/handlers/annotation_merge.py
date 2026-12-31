#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""管理员把读者批注与短留言写入 EPUB 派生版的接口。

所有接口都要求管理员权限；原书只读，合并结果始终以新书入库。
"""

import datetime
import logging

import tornado.escape

from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.models import AnnotationMergeRun, BookBottle
from webserver.services.epub_annotation_merge import (
    MergeError,
    add_merge_event,
    bottle_batch_limit,
    bottle_message_limit,
    clean_text,
    create_merge_run,
    enqueue_annotation_merge_run,
    execute_merge_job,
    is_epub_merge_enabled,
    list_merge_events,
    list_merge_runs,
    list_merge_sources,
    request_cancel_merge,
    resolve_origin_book_id,
    rollback_merge_run,
)


logger = logging.getLogger(__name__)


def _json_body(handler):
    if not handler.request.body:
        return {}
    try:
        data = tornado.escape.json_decode(handler.request.body)
    except (TypeError, ValueError):
        raise MergeError("params.invalid", "请求体不是合法 JSON", 400)
    if not isinstance(data, dict):
        raise MergeError("params.invalid", "请求体必须是 JSON 对象", 400)
    return data


def _book_or_error(handler, book_id):
    try:
        book = handler.get_book(book_id, raise_exception=False)
    except Exception:  # noqa: BLE001
        book = None
    if book is None:
        raise MergeError("params.book.invalid", "书籍不存在或无权访问", 404)
    return book


def _error_response(exc):
    data = {"err": exc.code, "msg": exc.message}
    for key, value in (exc.extra or {}).items():
        if key not in ("err", "msg"):
            data[key] = value
    data["msg"] = exc.message
    return data


def _sync_mode():
    from webserver.services.async_service import AsyncService

    try:
        return not bool(AsyncService().async_mode())
    except Exception:  # noqa: BLE001
        return True


class AdminAnnotationMergeSources(BaseHandler):
    @js
    @is_admin
    def get(self, book_id):
        try:
            book_id = int(book_id)
            book = _book_or_error(self, book_id)
            data = list_merge_sources(self.session, book_id, self.user_id(), db=self.db)
            data["err"] = "ok"
            data["book"] = {
                "id": book.get("id") or book_id,
                "title": book.get("title") or "",
                "authors": [str(author) for author in (book.get("authors") or [])],
                "formats": [str(fmt).upper() for fmt in (book.get("available_formats") or [])],
                "has_epub": "EPUB" in {str(fmt).upper() for fmt in (book.get("available_formats") or [])},
            }
            data["enabled"] = bool(is_epub_merge_enabled())
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[annotation-merge] sources failed")
            return {"err": "annotation.merge.failed", "msg": str(exc)}
        return data


class AdminAnnotationMergeRuns(BaseHandler):
    @js
    @is_admin
    def get(self, book_id):
        try:
            book_id = int(book_id)
            _book_or_error(self, book_id)
            try:
                limit = min(100, max(1, int(self.get_argument("limit", "20"))))
            except (TypeError, ValueError):
                limit = 20
            return {"err": "ok", "runs": list_merge_runs(self.session, book_id, limit)}
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[annotation-merge] list runs failed")
            return {"err": "annotation.merge.failed", "msg": str(exc)}

    @js
    @is_admin
    def post(self, book_id):
        run = None
        try:
            if not is_epub_merge_enabled():
                raise MergeError("annotation.merge.disabled", "批注合并功能已关闭", 403)
            book_id = int(book_id)
            _book_or_error(self, book_id)
            payload = _json_body(self)
            run = create_merge_run(self.session, book_id, self.user_id(), payload, db=self.db)
            if _sync_mode():
                execute_merge_job(run.id, db=self.db, session=self.session)
                self.session.expire_all()
                run = self.session.get(AnnotationMergeRun, run.id)
                if run is None:
                    return {"err": "annotation.merge.failed", "msg": "合并任务记录丢失"}
                result = run.to_api_dict(include_report=True, include_params=True)
                if run.status in ("failed", "cancelled", "needs_confirmation"):
                    data = {
                        "err": run.error_code or "annotation.merge.failed",
                        "msg": run.error_message or "生成失败",
                        "run": result,
                    }
                    if run.status == "needs_confirmation":
                        data["requiresConfirmation"] = True
                    return data
                return {"err": "ok", "run": result}
            try:
                enqueue_annotation_merge_run(run.id)
            except Exception as exc:  # noqa: BLE001 - 入队失败需要落为失败任务而不是遗留 queued
                logger.exception("[annotation-merge] enqueue run %s failed", run.id)
                self.session.rollback()
                failed_run = self.session.get(AnnotationMergeRun, run.id)
                if failed_run is not None and failed_run.status == "queued":
                    now = datetime.datetime.now()
                    failed_run.status = "failed"
                    failed_run.progress_stage = "failed"
                    failed_run.finished_at = now
                    failed_run.error_code = "annotation.merge.failed"
                    failed_run.error_message = str(exc)[:1000]
                    add_merge_event(
                        self.session,
                        failed_run,
                        "failed",
                        failed_run.requested_by,
                        failed_run.error_message,
                        {"code": "annotation.merge.failed"},
                    )
                    self.session.commit()
                return {"err": "annotation.merge.failed", "msg": str(exc)}
            return {"err": "ok", "run": run.to_api_dict(include_report=True)}
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[annotation-merge] create run failed")
            return {"err": "annotation.merge.failed", "msg": str(exc)}


class AdminAnnotationMergeRunItem(BaseHandler):
    @js
    @is_admin
    def get(self, run_id):
        try:
            run = self.session.get(AnnotationMergeRun, int(run_id))
            if run is None:
                raise MergeError("annotation.merge.run_missing", "合并任务不存在", 404)
            return {
                "err": "ok",
                "run": run.to_api_dict(include_report=True, include_params=True),
                "events": list_merge_events(self.session, run.id),
            }
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[annotation-merge] run detail failed")
            return {"err": "annotation.merge.failed", "msg": str(exc)}


class AdminAnnotationMergeCancel(BaseHandler):
    @js
    @is_admin
    def post(self, run_id):
        try:
            run = request_cancel_merge(self.session, int(run_id), self.user_id())
            return {"err": "ok", "run": run.to_api_dict(include_report=True)}
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[annotation-merge] cancel failed")
            return {"err": "annotation.merge.failed", "msg": str(exc)}


class AdminAnnotationMergeRollback(BaseHandler):
    @js
    @is_admin
    def post(self, run_id):
        try:
            run = rollback_merge_run(self.db, self.session, int(run_id), self.user_id())
            return {"err": "ok", "run": run.to_api_dict(include_report=True)}
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[annotation-merge] rollback failed")
            return {"err": "annotation.merge.failed", "msg": str(exc)}


def _clean_bottle_payload(payload, partial=False):
    data = {}
    if "message" in payload or not partial:
        raw = payload.get("message")
        if not isinstance(raw, str):
            raise MergeError("bottle.invalid", "留言内容必须是文本", 400)
        message = clean_text(raw)
        if not message:
            raise MergeError("bottle.invalid", "留言内容不能为空", 400)
        limit = bottle_message_limit()
        if len(message) > limit:
            raise MergeError(
                "bottle.too_long",
                "留言长度不能超过 %d 个字符" % limit,
                400,
                maxLength=limit,
            )
        data["message"] = message
    for field, max_length in (("nickname", 100), ("address", 200)):
        if field in payload:
            raw = payload.get(field)
            if raw is not None and not isinstance(raw, str):
                raise MergeError("bottle.invalid", "%s 必须是文本" % field, 400)
            data[field] = clean_text(raw or "", max_length)
    return data


def _bottle_book_id(handler, book_id):
    book_id = int(book_id)
    _book_or_error(handler, book_id)
    origin = resolve_origin_book_id(handler.db, book_id)
    if origin != book_id:
        _book_or_error(handler, origin)
    return origin


class AdminBookBottles(BaseHandler):
    @js
    @is_admin
    def get(self, book_id):
        try:
            book_id = _bottle_book_id(self, book_id)
            rows = self.session.query(BookBottle).filter(BookBottle.book_id == book_id).order_by(BookBottle.id.desc()).all()
            books = [row.to_api_dict() for row in rows]
            return {
                "err": "ok",
                "bottles": books,
                "maxLength": bottle_message_limit(),
                "maxPerWrite": bottle_batch_limit(),
            }
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[annotation-merge] list bottles failed")
            return {"err": "bottle.failed", "msg": str(exc)}

    @js
    @is_admin
    def post(self, book_id):
        try:
            book_id = _bottle_book_id(self, book_id)
            payload = _json_body(self)
            fields = _clean_bottle_payload(payload, partial=False)
            now = datetime.datetime.now()
            bottle = BookBottle(
                book_id=book_id,
                message=fields["message"],
                nickname=fields.get("nickname", ""),
                address=fields.get("address", ""),
                created_by=self.user_id(),
                create_time=now,
                update_time=now,
            )
            self.session.add(bottle)
            self.session.commit()
            return {"err": "ok", "bottle": bottle.to_api_dict(), "maxLength": bottle_message_limit()}
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            self.session.rollback()
            logger.exception("[annotation-merge] create bottle failed")
            return {"err": "bottle.failed", "msg": str(exc)}


class AdminBookBottleItem(BaseHandler):
    def _bottle(self, book_id, bottle_id):
        bottle = self.session.get(BookBottle, int(bottle_id))
        if bottle is None or int(bottle.book_id) != int(book_id):
            raise MergeError("bottle.not_found", "短留言不存在", 404)
        return bottle

    @js
    @is_admin
    def get(self, book_id, bottle_id):
        try:
            book_id = _bottle_book_id(self, book_id)
            bottle = self._bottle(book_id, bottle_id)
            return {"err": "ok", "bottle": bottle.to_api_dict(), "maxLength": bottle_message_limit()}
        except MergeError as exc:
            return _error_response(exc)

    @js
    @is_admin
    def put(self, book_id, bottle_id):
        try:
            book_id = _bottle_book_id(self, book_id)
            bottle = self._bottle(book_id, bottle_id)
            fields = _clean_bottle_payload(_json_body(self), partial=True)
            if not fields:
                raise MergeError("bottle.invalid", "没有可更新的字段", 400)
            for key, value in fields.items():
                setattr(bottle, key, value)
            bottle.update_time = datetime.datetime.now()
            self.session.commit()
            return {"err": "ok", "bottle": bottle.to_api_dict(), "maxLength": bottle_message_limit()}
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            self.session.rollback()
            logger.exception("[annotation-merge] update bottle failed")
            return {"err": "bottle.failed", "msg": str(exc)}

    @js
    @is_admin
    def delete(self, book_id, bottle_id):
        try:
            book_id = _bottle_book_id(self, book_id)
            bottle = self._bottle(book_id, bottle_id)
            self.session.delete(bottle)
            self.session.commit()
            return {"err": "ok", "deleted": int(bottle_id)}
        except MergeError as exc:
            return _error_response(exc)
        except Exception as exc:  # noqa: BLE001
            self.session.rollback()
            logger.exception("[annotation-merge] delete bottle failed")
            return {"err": "bottle.failed", "msg": str(exc)}


def routes():
    return [
        (r"/api/admin/book/([0-9]+)/annotation-merge/sources", AdminAnnotationMergeSources),
        (r"/api/admin/book/([0-9]+)/annotation-merge/runs", AdminAnnotationMergeRuns),
        (r"/api/admin/annotation-merge/runs/([0-9]+)", AdminAnnotationMergeRunItem),
        (r"/api/admin/annotation-merge/runs/([0-9]+)/cancel", AdminAnnotationMergeCancel),
        (r"/api/admin/annotation-merge/runs/([0-9]+)/rollback", AdminAnnotationMergeRollback),
        (r"/api/admin/book/([0-9]+)/bottles", AdminBookBottles),
        (r"/api/admin/book/([0-9]+)/bottles/([0-9]+)", AdminBookBottleItem),
    ]
