# -*- coding: UTF-8 -*-

import asyncio
import concurrent.futures
import datetime
import functools
import hashlib
import html
import io
import json
import logging
import os
import re
import shutil
import tempfile
import time
import urllib
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path

import tornado.escape
from PIL import Image
from tornado import web

from webserver import demo_mode, loader, utils
from webserver.base_path import BASE_PATH, public_url
from webserver.constants import (
    CALIBRE_ERROR_FLAG,
    MEDIA_TYPE_COMIC,
    MEDIA_TYPE_EBOOK,
)
from webserver.handlers.base import BaseHandler, ListHandler, auth, js
from webserver.handlers.captcha import book_captcha_enabled, require_book_captcha
from webserver.i18n import UI_LANGUAGES, _
from webserver.models import (
    AudiobookEdition,
    BookShare,
    Item,
    ReadingState,
)
from webserver.plugins.meta import baike, biquge, calibre, douban_v2, neodb, qimao, tomato, xhsd, youshu
from webserver.plugins.meta import common as meta_common
from webserver.plugins.meta.ai.api import KEY as AI_KEY
from webserver.plugins.meta.ai.api import AIBookApi
from webserver.plugins.meta.base import to_calibre_metadata
from webserver.plugins.parser.txt import get_content_encoding
from webserver.plugins.push.base import PUSH_CAPABILITY, DeviceAddressBlocked, normalize_device_url
from webserver.plugins.runtime.domains import MetadataQuery
from webserver.plugins.runtime.protocol import UpstreamError
from webserver.plugins.runtime.triggers import TRIGGER_AUTO, trigger_of
from webserver.services.aliases import AliasService, clean_aliases, find_simplified_alias_matches
from webserver.services.async_service import AsyncService
from webserver.services.autofill import AutoFillService
from webserver.services.background_service import BackgroundService
from webserver.services.book_access_service import BookAccessService
from webserver.services.book_merge import BookMergeError, merge_books, retry_merge_cleanup, unsupported_merge_book_ids
from webserver.services.book_push import record_book_push
from webserver.services.book_reviews import BookReviewService, serialize_review
from webserver.services.book_share_service import BookShareService
from webserver.services.booksource.metadata import (
    KEY as BOOKSOURCE_KEY,
)
from webserver.services.booksource.metadata import (
    BookSourceMetadataService,
    MetadataSearchResult,
    collect_metadata_sources,
    metadata_to_evidence,
)
from webserver.services.convert import CONVERSION_TARGETS, ConvertService
from webserver.services.download_quota import (
    DownloadQuotaService,
    GuestDownloadQuotaService,
)
from webserver.services.external_index import (
    delete_external_index_book_record,
    is_external_index_book,
    remove_formats_preserving_external_files,
    set_metadata_preserving_external_paths,
)
from webserver.services.extract import ExtractService
from webserver.services.import_metadata import (
    add_book_format,
    filename_metadata,
    matching_import_books,
    read_pdf_upload_metadata,
)
from webserver.services.mail import MailService
from webserver.services.media_analysis import (
    COMIC_CONTAINER_FORMATS,
    MANAGED_DOCUMENT_FORMATS,
    InvalidMediaError,
    analyze_media_file,
    has_mixed_media_formats,
    merge_media_type,
)
from webserver.services.metadata_search import (
    SUGGESTION_FIELDS,
    filter_library_book_ids,
    search_suggestions,
    simplified_search_key,
)
from webserver.services.plugin_runtime import REGISTRY, PluginRuntime, PluginRuntimeError, ensure_runtime_installations
from webserver.services.recommendations import recent_book_ids, recommend_book_ids
from webserver.services.search_query import (
    SORT_FIELDS,
    compile_search_request,
    describe_fields,
)
from webserver.services.series_index import (
    SERIES_INDEX_DEFAULT,
    InvalidSeriesIndex,
    parse_series_index,
)


# 调用方按能力找插件，不认识任何具体 plugin_key。
META_LOOKUP_CAPABILITY = "metadata.lookup"
TRANSFORM_CAPABILITY = "integrations.tool"


CONF = loader.get_settings()

READEST_ERROR_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
)
# 元数据来源可能发生不可取消的阻塞 I/O；全进程共享固定容量，避免每个
# 请求各建线程池而让超时任务无限累积线程。
_METADATA_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=16, thread_name_prefix="metadata-lookup")
_PDF_UPLOAD_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="pdf-upload")

# /mailto 与 Kindle 设备推送共用的邮箱地址格式与长度约束。
_EMAIL_ADDRESS_PATTERN = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
_EMAIL_ADDRESS_MAX_LENGTH = 254
# 单次 Kindle 批量推送的目标上限：既是滥用边界，也保证同步调用不会长时间占用请求。
MAX_KINDLE_PUSH_TARGETS = 20


def _is_valid_email_address(value):
    """校验用于推送的邮箱地址：必须是字符串、长度受限且符合邮箱格式。"""
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= _EMAIL_ADDRESS_MAX_LENGTH
        or _EMAIL_ADDRESS_PATTERN.fullmatch(value) is None
    ):
        return False
    local, _, domain = value.partition("@")
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    return all(0 < len(label) <= 63 and not label.startswith("-") and not label.endswith("-") for label in domain.split("."))


def reader_resource_revision(path):
    # 启动描述和正文请求共用这个标识。两次请求之间文件发生变化时，正文接口会拒绝旧版本。
    stat = os.stat(path)
    return "%x-%x" % (stat.st_mtime_ns, stat.st_size)


def readest_resource_url(book_id, revision):
    return "/read/resource/%d.epub?revision=%s" % (book_id, revision)


def readest_export_html():
    app = Path(__file__).resolve().parents[2] / "app"
    for public_root in (app / "public", app / "dist", app / ".output" / "public"):
        path = public_root / "readest" / "reader.html"
        if path.is_file():
            return path.read_text(encoding="utf-8")
    raise web.HTTPError(503, reason=_("暂时无法使用 Readest"))


def require_online_read_permission(
    handler,
    structured=False,
    book_id=None,
    unauthenticated_status=None,
    *,
    reader_page=False,
):
    """Apply the permission policy shared by /read and reader resources."""
    user = handler.current_user
    if getattr(handler, "inactive_user", None) is not None:
        if structured:
            handler.set_status(403)
            handler.write({"err": "user.activation_required", "msg": _("请先激活账号")})
            handler.finish()
            return False
        raise web.HTTPError(403, reason=_("无权在线阅读，请先登录注册邮箱激活账号。"))
    guest_like = not user or demo_mode.is_demo_restricted(CONF, user)
    if guest_like:
        if not CONF["ALLOW_GUEST_READ"] and not BookAccessService.share_read_granted(handler, book_id):
            if unauthenticated_status is not None:
                raise web.HTTPError(unauthenticated_status, reason=_("请先登录"))
            if reader_page:
                handler.redirect_to_login()
            else:
                handler.redirect("/login")
            return False
    elif user.can_read():
        if not user.is_active():
            if structured:
                handler.set_status(403)
                handler.write({"err": "user.activation_required", "msg": _("请先激活账号")})
                handler.finish()
                return False
            raise web.HTTPError(403, reason=_("无权在线阅读，请先登录注册邮箱激活账号。"))
    else:
        if structured:
            handler.set_status(403)
            handler.write({"err": "user.no_permission", "msg": _("无权在线阅读")})
            handler.finish()
            return False
        raise web.HTTPError(403, reason=_("无权在线阅读"))
    return True


class Index(BaseHandler):
    def fmt(self, b):
        return utils.BookFormatter(self, b).format()

    @js
    def get(self):
        if not self.can_view_books():
            return {
                "visible_books_count": 0,
                "recommendations_enabled": False,
                "random_books_count": 0,
                "new_books_count": 0,
                "recent_reviews_count": 0,
                "random_books": [],
                "new_books": [],
                "recent_reviews": [],
            }
        if CONF.get("MAIN_PAGE_REQUIRE_LOGIN", False) and not self.current_user:
            return {"err": "user.need_login", "msg": _("请先登录")}

        # 从配置中获取首页设置，如果未设置则使用默认值
        setting_random_count = CONF.get("MAIN_PAGE_RANDOM_COUNT", 12)
        setting_recent_count = CONF.get("MAIN_PAGE_RECENT_COUNT", 12)

        # 允许通过 URL 参数覆盖配置（用于兼容旧接口），但不超过配置值
        try:
            cnt_random = max(0, min(int(self.get_argument("random", setting_random_count)), setting_random_count))
            cnt_recent = max(0, min(int(self.get_argument("recent", setting_recent_count)), 200))
        except ValueError:
            return {"err": "params.invalid", "msg": _("参数错误")}

        # nav = "index"
        # title = _(u"全部书籍")
        ids = list(self.cache.search(""))
        random_books = []
        new_books = []

        if ids:
            private_book_ids = self._get_private_book_ids()
            ids = [book_id for book_id in ids if book_id not in private_book_ids]

        if ids:
            # 保留旧接口字段名，但推荐按个人兴趣与书库质量排序。
            if cnt_random > 0:
                recommended_ids = recommend_book_ids(self.cache, self.session, self.user_id(), ids, cnt_random)
                order = {bid: index for index, bid in enumerate(recommended_ids)}
                random_books = self.get_books(ids=recommended_ids, check_permission=False) if recommended_ids else []
                random_books.sort(key=lambda book: order[book["id"]])

            new_ids = recent_book_ids(self.cache, ids, cnt_recent)
            order = {bid: index for index, bid in enumerate(new_ids)}
            new_books = self.get_books(ids=new_ids, check_permission=False) if new_ids else []
            new_books.sort(key=lambda book: order[book["id"]])

        recent_rows = BookReviewService.recent_recommendations(self.session, ids, limit=10)
        recent_reviews = []
        if recent_rows:
            readers = BookReviewService.readers_by_id(self.session, recent_rows)
            review_book_ids = [row.book_id for row in recent_rows]
            recent_books = {book["id"]: book for book in self.get_books(ids=review_book_ids, check_permission=False)}
            for row in recent_rows:
                book = recent_books.get(row.book_id)
                if not book:
                    continue
                formatted = self.fmt(book)
                review = serialize_review(self.site_url, row, readers.get(row.reader_id))
                review["book"] = {
                    "id": formatted["id"],
                    "title": formatted["title"],
                    "author": formatted["author"],
                    "img": formatted["img"],
                }
                recent_reviews.append(review)

        return {
            "visible_books_count": len(ids),
            "recommendations_enabled": cnt_random > 0,
            "random_books_count": len(random_books),
            "new_books_count": len(new_books),
            "recent_reviews_count": len(recent_reviews),
            "random_books": self.attach_reading_states([self.fmt(b) for b in random_books]),
            "new_books": self.attach_reading_states([self.fmt(b) for b in new_books]),
            "recent_reviews": recent_reviews,
        }


class BookDetail(BaseHandler):
    @js
    def get(self, id):
        book_id = int(id)
        if not self.can_view_book(book_id):
            return {"err": "book.not_found", "msg": _("书籍不存在")}
        book = self.get_book(book_id)
        book_info = utils.BookFormatter(self, book).format(with_files=True, with_perms=True)
        from webserver.handlers.audiobook import _supports_audiobook_source, can_produce_audiobook

        book_info["can_create_audiobook"] = bool(
            CONF.get("AUDIOBOOK_ENABLED", True) and _supports_audiobook_source(book) and can_produce_audiobook(self, book_id)
        )
        book_info["aliases"] = AliasService(self.session).get_book_aliases(book_id)
        reading_state = None
        user_id = self.user_id()
        if user_id:
            state = (
                self.session.query(ReadingState)
                .filter(
                    ReadingState.book_id == int(id),
                    ReadingState.reader_id == user_id,
                )
                .first()
            )
            if state:
                reading_state = utils.ReadingStateFormatter.format_reading_state(state)
        if reading_state:
            book_info["state"] = reading_state
        return {
            "err": "ok",
            "kindle_sender": CONF["smtp_username"],
            "book": book_info,
            "conversion_options": ConvertService.get_conversion_options(book),
        }


class BookConverter(BaseHandler):
    @staticmethod
    def comic_task_result(task):
        return {
            "err": "ok",
            "task_id": task["id"],
            "status": task["status"],
            "progress": task["progress"],
            "error_message": task["error_message"],
        }

    @js
    @auth
    def get(self, id):
        self.set_header("Cache-Control", "no-store")
        book_id = int(id)
        if not self.get_book(book_id, raise_exception=False):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(book_id, self.user_id())):
            return {"err": "user.no_permission", "msg": _("无权限查看转换任务")}

        task_id = self.get_argument("task_id", "")
        task = BackgroundService().get_task(int(task_id)) if re.fullmatch(r"[1-9][0-9]{0,15}", task_id) else None
        if not task or task["tag"] != ConvertService.comic_task_tag(book_id):
            return {"err": "params.convert.task_missing", "msg": _("转换任务已失效，请返回书籍详情重新打开")}
        return self.comic_task_result(task)

    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(book_id, self.user_id())):
            return {"err": "user.no_permission", "msg": _("无权限")}

        source_format = self.get_argument("source_format", "").strip().lower()
        target_format = self.get_argument("target_format", "").strip().lower()
        # Validate the requested (source, target) is a supported conversion route.
        # `get_conversion_options` only returns one option per target (with a
        # fallback source), so looking up the user-supplied pair there would
        # falsely report `unsupported` whenever the book lacks every source
        # format for that target. Build the option against CONVERSION_TARGETS
        # directly so we can distinguish "route doesn't exist" from "book
        # doesn't carry the source".
        valid_sources_for_target = next(
            (sources for target, sources in CONVERSION_TARGETS if target == target_format),
            None,
        )
        if not valid_sources_for_target or source_format not in valid_sources_for_target:
            return {
                "err": "params.convert.unsupported",
                "msg": _("不支持从 %s 转换为 %s") % (source_format.upper() or "?", target_format.upper() or "?"),
            }
        if book.get(f"fmt_{target_format}"):
            return {
                "err": "params.convert.target_exists",
                "msg": _("本书已有 %s 格式，无需重复转换") % target_format.upper(),
            }
        if not book.get(f"fmt_{source_format}"):
            return {
                "err": "params.convert.source_missing",
                "msg": _("本书没有 %s 格式") % source_format.upper(),
            }

        if target_format == "cbz":
            if book.get("media_type") != MEDIA_TYPE_COMIC:
                return {"err": "params.convert.media_type", "msg": _("只有漫画型 EPUB 可以转换为 CBZ")}
            task = ConvertService().submit_comic_conversion(self.user_id(), book_id, book["fmt_epub"], book.get("title"))
            if task is None:
                return {"err": "params.convert.target_exists", "msg": _("本书已有 CBZ 格式，无需重复转换")}
            return {**self.comic_task_result(task), "content": _("已提交 EPUB 转 CBZ，请在站内通知查看结果")}

        fpath = book[f"fmt_{source_format}"]

        service = ConvertService()
        if service.is_book_converting(book):
            return {"err": "params.book.converting", "msg": _("本书正在转换中，请稍后再试")}
        service.convert_and_save(self.user_id(), book, fpath, target_format)
        return {"err": "ok", "content": "%s" % _("转换成功，请稍后刷新页面查看")}


class BookToPDF(BaseHandler):
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(book_id, self.user_id())):
            return {"err": "user.no_permission", "msg": _("无权限")}

        fmts = []
        paths = []
        has_pdf = False
        for fmt in ["epub", "azw3", "mobi", "azw", "pdf"]:
            book_path = book.get("fmt_%s" % fmt, None)
            if not book_path:
                continue
            if fmt == "pdf":
                has_pdf = True
                continue
            fmts.append(fmt)
            paths.append(book_path)

        if has_pdf:
            return {"err": "params.book.invalid", "msg": _("本书已有PDF版本, 不需要转换")}
        if len(fmts) == 0:
            return {"err": "params.book.invalid", "msg": _("本书不支持转换，仅支持EPUB及Kindle使用的格式转换为PDF")}

        fpath = paths[0]
        service = ConvertService()
        if service.is_book_converting(book):
            return {"err": "params.book.converting", "msg": _("本书正在转换中，请稍后再试")}
        service.convert_and_save(self.user_id(), book, fpath, "pdf")
        return {"err": "ok", "content": "%s" % _("转换成功，请稍后刷新页面查看")}


class BookRefer(BaseHandler):
    SOURCE_RESULT_LIMIT = 5

    def has_proper_book(self, books, mi):
        if not books or not mi.isbn or mi.isbn == baike.BAIKE_ISBN:
            return False

        for b in books:
            if mi.isbn == b.get("isbn13", "xxx"):
                return True
            if mi.title == b.get("title") and mi.publisher == b.get("publisher"):
                return True
        return False

    REFER_TIMEOUT = 30  # 并行查询总超时秒数（需大于 AI HTTP timeout）

    def plugin_search_books(self, mi):
        tasks = self._build_search_tasks(mi)
        if not tasks:
            self._refer_summary = {"event": "summary", "failures": [], "total": 0, "completed": 0}
            return []

        logging.info("并行查询 %d 个信息源，超时 %ds", len(tasks), self.REFER_TIMEOUT)
        books = []
        failures = []
        completed = 0
        outcomes = {}
        future_map = {_METADATA_EXECUTOR.submit(fn): name for name, fn in tasks.items()}
        done, not_done = concurrent.futures.wait(future_map, timeout=self.REFER_TIMEOUT)
        for f in not_done:
            f.cancel()
            name = future_map[f]
            logging.warning("查询 %s 超时，已跳过", name)
            failures.append(self._refer_failure(name, "timeout", "查询超时"))
            outcomes[name] = PluginRuntimeError(
                "plugin.timeout",
                "Plugin metadata lookup timed out",
                retryable=True,
            )
        for f in done:
            name = future_map[f]
            completed += 1
            try:
                result = f.result()
                outcomes[name] = result
                result_books, result_failures = self._unpack_search_result(name, result)
                books.extend(result_books)
                failures.extend(result_failures)
                logging.info("%s 查询完成：%d 条", name, len(result_books))
            except Exception as e:
                logging.error("%s 查询失败：%s", name, e)
                outcomes[name] = e
                failures.append(self._refer_failure(name, "fetch_failed", "查询失败"))

        self._finish_plugin_lookup(outcomes)
        self._refer_summary = {
            "event": "summary",
            "failures": self._dedupe_failures(failures),
            "total": len(tasks),
            "completed": completed,
        }
        logging.info("所有信息源查询完成，共找到 %d 条结果", len(books))
        return books

    async def plugin_search_books_stream(self, mi):
        tasks = self._build_search_tasks(mi)
        if not tasks:
            yield {"event": "summary", "failures": [], "total": 0, "completed": 0}
            return

        logging.info("并行查询(流式) %d 个信息源，超时 %ds", len(tasks), self.REFER_TIMEOUT)
        loop = asyncio.get_event_loop()
        failures = []
        completed = 0
        outcomes = {}
        pending_map = {}
        yield {"event": "progress", "failures": [], "total": len(tasks), "completed": 0}
        try:
            pending_map = {loop.run_in_executor(_METADATA_EXECUTOR, fn): name for name, fn in tasks.items()}
            deadline = time.time() + self.REFER_TIMEOUT

            while pending_map:
                remaining = deadline - time.time()
                if remaining <= 0:
                    for fut, name in pending_map.items():
                        fut.cancel()
                        logging.warning("查询 %s 超时，已跳过", name)
                        failures.append(self._refer_failure(name, "timeout", "查询超时"))
                        outcomes[name] = PluginRuntimeError(
                            "plugin.timeout",
                            "Plugin metadata lookup timed out",
                            retryable=True,
                        )
                    yield {
                        "event": "progress",
                        "failures": self._dedupe_failures(failures),
                        "total": len(tasks),
                        "completed": completed,
                    }
                    break

                done_set, _ = await asyncio.wait(
                    pending_map.keys(),
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )

                for fut in done_set:
                    name = pending_map.pop(fut)
                    completed += 1
                    try:
                        result = fut.result()
                        outcomes[name] = result
                        result_books, result_failures = self._unpack_search_result(name, result)
                        failures.extend(result_failures)
                        logging.info("%s 查询完成：%d 条", name, len(result_books))
                        for b in result_books:
                            yield b
                    except Exception as e:
                        logging.error("%s 查询失败：%s", name, e)
                        outcomes[name] = e
                        failures.append(self._refer_failure(name, "fetch_failed", "查询失败"))
                    yield {
                        "event": "progress",
                        "failures": self._dedupe_failures(failures),
                        "total": len(tasks),
                        "completed": completed,
                    }
        finally:
            for fut in pending_map:
                fut.cancel()
            # 事件循环所在线程写 health，worker 不触碰 session。
            self._finish_plugin_lookup(outcomes)
        yield {
            "event": "summary",
            "failures": self._dedupe_failures(failures),
            "total": len(tasks),
            "completed": completed,
        }

    @staticmethod
    def _refer_failure(source, code, message):
        return {"source": source, "code": code, "message": message}

    def _unpack_search_result(self, name, result):
        if isinstance(result, MetadataSearchResult):
            books = list(result.books or [])[: self.SOURCE_RESULT_LIMIT]
            failures = list(result.failures or [])
        else:
            books = list(result or [])[: self.SOURCE_RESULT_LIMIT]
            failures = []
        if not books and not failures:
            failures.append(self._refer_failure(name, "no_result", "未找到匹配图书"))
        return books, failures

    @staticmethod
    def _dedupe_failures(failures):
        seen = set()
        output = []
        for failure in failures:
            safe_failure = {
                field: html.escape(str(failure.get(field) or ""), quote=True) for field in ("source", "code", "message")
            }
            key = (safe_failure["source"], safe_failure["code"])
            if key not in seen:
                seen.add(key)
                output.append(safe_failure)
        return output

    @staticmethod
    def _meta_task_name(plugin_id):
        try:
            return REGISTRY.get(plugin_id).manifest.get("name") or plugin_id
        except PluginRuntimeError:
            return plugin_id

    def _build_search_tasks(self, mi):
        ensure_runtime_installations(self.session, CONF)
        title = re.sub("[(（].*", "", mi.title)
        tasks = {}
        query = MetadataQuery(
            title=title,
            isbn=mi.isbn or "",
            publisher=getattr(mi, "publisher", "") or "",
            authors=tuple(getattr(mi, "authors", None) or ()),
        )

        # 元数据插件的 installation.enabled 是唯一选源状态。旧
        # META_SELECTED_SOURCES 只在首次物化时迁移，不再参与每次查询。
        runtime = PluginRuntime(self.session, CONF)
        connections = runtime.connections_for(META_LOOKUP_CAPABILITY, self.user_id())
        self._plugin_runtime, self._plugin_units = runtime, []
        # tasks 以来源名为键（面向用户展示），而 finish_read 需要按 connection.id
        # 回写 health——同一插件可能同时有实例级与用户级连接，两者不能混用一个键。
        self._plugin_task_keys = {}
        if connections:
            self._plugin_units, prepare_failures = runtime.prepare_read(
                connections,
                timeout=self.REFER_TIMEOUT,
                audit=True,
                requested_by=self.user_id(),
                provider_method="search_books",
            )
            for connection_id, error in prepare_failures.items():
                logging.warning("插件连接 %s 凭据不可用：%s", connection_id, error)
            for unit in self._plugin_units:
                task_name = self._meta_task_name(unit["plugin_key"])
                if task_name in tasks:  # 同一插件的多条连接：附连接号以区分
                    task_name = "%s#%s" % (task_name, unit["key"])
                self._plugin_task_keys[task_name] = unit["key"]

                def _plugin_lookup(_call=unit["call"]):
                    return _call("search_books", query) or []

                tasks[task_name] = _plugin_lookup

        return tasks

    def _finish_plugin_lookup(self, results):
        """线程池 join 之后回写 health，worker 全程不触碰 session。"""
        units = getattr(self, "_plugin_units", None)
        if not units:
            return
        by_connection = {
            connection_id: results.get(
                task_name,
                # 流式消费者可能在其他来源先返回后提前断开。此时外层
                # future 即使 cancel() 返回，也无法证明里面已经运行的
                # provider 停止了；按 timeout 保留 grace lease，避免下一次
                # 请求与旧调用重叠。
                PluginRuntimeError("plugin.timeout", "Plugin metadata lookup did not finish", retryable=True),
            )
            for task_name, connection_id in getattr(self, "_plugin_task_keys", {}).items()
        }
        self._plugin_runtime.finish_read(units, by_connection)

    def _plugin_metadata_detail(self, plugin_key, provider_value):
        """按 plugin_key 取详情：连接与凭据都由运行时解析，handler 不接触密文。"""
        runtime = PluginRuntime(self.session, CONF)
        connections = [
            connection
            for connection in runtime.connections_for(META_LOOKUP_CAPABILITY, self.user_id())
            if runtime.plugin_key_of(connection) == plugin_key
        ]
        if not connections:
            return None
        results = runtime.read_many(connections, "get_metadata", provider_value, timeout=self.REFER_TIMEOUT)
        # 结果以 connection.id 为键；取第一条能给出结果的连接。
        outcome = next(
            (results[item.id] for item in connections if results.get(item.id) is not None),
            None,
        )
        if isinstance(outcome, Exception):
            raise outcome
        if outcome is None:
            raise PluginRuntimeError("metadata.not_found", "Selected metadata is no longer available")
        return to_calibre_metadata(outcome) or outcome

    def plugin_get_book_meta(self, provider_key, provider_value, mi):
        refer_mi = None
        if provider_key == baike.KEY:
            title = re.sub("[(（].*", "", mi.title)
            api = baike.BaiduBaikeApi(copy_image=True)
            try:
                refer_mi = api.get_book(title, mi.authors[0] if mi.authors else None, expected_id=provider_value)
            except Exception as e:
                logging.error("获取百度百科书籍信息失败: %s", e)
                raise RuntimeError(
                    {
                        "err": "httprequest.baidubaike.failed",
                        "msg": _("百度百科查询失败"),
                    }
                )
        elif provider_key == "douban":
            # 豆瓣 V1 依赖已停止发放的官方 apikey，历史条目改由 V2 重新搜索。
            raise RuntimeError({"err": "source.replaced", "msg": _("豆瓣来源已升级为 V2，请重新搜索")})
        elif provider_key == youshu.KEY:
            raise RuntimeError({"err": "source.replaced", "msg": _("该固定来源已替换为在线书源，请重新搜索")})
        elif provider_key == tomato.KEY:
            title = re.sub("[(（].*", "", mi.title)
            api = tomato.TomatoNovelApi(copy_image=True)
            try:
                refer_mi = api.get_book(title)
            except Exception as e:
                logging.error("获取番茄小说书籍信息失败：%s", e)
                raise RuntimeError({"err": "httprequest.tomato.failed", "msg": _("番茄小说查询失败")})
        elif provider_key == qimao.KEY:
            title = re.sub("[(（].*", "", mi.title)
            api = qimao.QimaoNovelApi(copy_image=True)
            try:
                refer_mi = api.get_book_by_id(provider_value) or api.get_book(title)
            except Exception as e:
                logging.error("获取七猫小说书籍信息失败：%s", e)
                raise RuntimeError({"err": "httprequest.qimao.failed", "msg": _("七猫小说查询失败")})
        elif provider_key == douban_v2.KEY:
            plugin = douban_v2.DoubanV2MetaPlugin()
            try:
                refer_mi = plugin.get_metadata_by_provider(provider_value, mi)
            except Exception as e:
                logging.error("DoubanV2 query failed: %s", e)
                raise RuntimeError({"err": "httprequest.douban_v2.failed", "msg": _("豆瓣V2查询失败")})
        elif provider_key == neodb.KEY:
            plugin = neodb.NeodbMetaPlugin()
            try:
                refer_mi = plugin.get_metadata_by_provider(provider_value, mi)
            except Exception as e:
                logging.error("NeoDB query failed: %s", e)
                raise RuntimeError({"err": "httprequest.neodb.failed", "msg": _("NeoDB查询失败")})
        elif self._is_plugin_metadata_provider(provider_key):
            # 插件来源：按 plugin_key 取详情，不为任何具体插件单开分支。
            try:
                refer_mi = self._plugin_metadata_detail(provider_key, provider_value)
            except Exception as e:
                if isinstance(e, PluginRuntimeError) and e.code == "metadata.not_found":
                    raise RuntimeError({"err": "metadata.not_found", "msg": _("未获取到所选记录，请重新搜索")})
                logging.error("插件 %s 元数据查询失败：%s", provider_key, e)
                raise RuntimeError({"err": "httprequest.plugin.failed", "msg": _("插件查询失败")})
            if refer_mi is None:
                raise RuntimeError({"err": "plugin.connection_missing", "msg": _("请先配置该插件的连接")})
        elif provider_key == biquge.KEY:
            raise RuntimeError({"err": "source.replaced", "msg": _("该固定来源已替换为在线书源，请重新搜索")})
        elif provider_key == BOOKSOURCE_KEY:
            try:
                sources = collect_metadata_sources(self.session, CONF.get("BOOKSOURCE_METADATA_TOP_K", 10))
                service = BookSourceMetadataService(
                    sources,
                    CONF.get("cookie_secret", "talebook"),
                    config=CONF,
                )
                refer_mi = service.apply(provider_value, self.session, copy_image=True)
            except Exception as e:
                logging.error("获取在线书源书籍信息失败：%s", e)
                raise RuntimeError({"err": "httprequest.booksource.failed", "msg": _("在线书源查询失败")})
        elif provider_key == calibre.KEY:
            if mi.isbn:
                try:
                    refer_mi = calibre.CalibreMetadataApi.get_book_by_isbn(mi.isbn)
                except Exception as e:
                    logging.error("获取 Calibre 书籍信息失败（ISBN）：%s", e)
                    refer_mi = None
                if refer_mi:
                    cover_url = getattr(refer_mi, "cover_url", None)
                    if cover_url:
                        try:
                            refer_mi.cover_data = calibre.CalibreMetadataApi.get_cover(cover_url)
                        except Exception as e:
                            logging.error("获取 Calibre 封面失败：%s", e)
            if not refer_mi:
                try:
                    refer_mi = calibre.CalibreMetadataApi.get_book_by_title(mi.title, authors=mi.authors)
                except Exception as e:
                    logging.error("获取 Calibre 书籍信息失败（书名）：%s", e)
                    raise RuntimeError({"err": "httprequest.calibre.failed", "msg": _("Calibre 查询失败")})
        elif provider_key == xhsd.KEY:
            api = xhsd.XhsdBookApi(copy_image=True)
            try:
                refer_mi = api.get_book(mi.isbn or mi.title)
            except Exception as e:
                logging.error("获取新华书店书籍信息失败：%s", e)
                raise RuntimeError({"err": "httprequest.xhsd.failed", "msg": _("新华书店查询失败")})
        elif provider_key == AI_KEY:
            title = re.sub("[(（].*", "", mi.title)
            api = AIBookApi(
                api_url=CONF.get("ai_api_url", "https://api.openai.com/v1/chat/completions"),
                api_key=CONF.get("ai_api_key", ""),
                model=CONF.get("ai_model", "gpt-3.5-turbo"),
                use_thinking=CONF.get("ai_use_thinking", False),
                copy_image=True,
            )
            try:
                sources = collect_metadata_sources(self.session, CONF.get("BOOKSOURCE_METADATA_TOP_K", 10))
                online = BookSourceMetadataService(
                    sources,
                    CONF.get("cookie_secret", "talebook"),
                    config=CONF,
                ).search(title, mi.authors[0] if mi.authors else None)
                evidence = [metadata_to_evidence(book) for book in online.books]
                refer_mi = api.get_book(title, mi.authors[0] if mi.authors else None, evidence=evidence)
            except Exception as e:
                logging.error("获取 AI 书籍信息失败：%s", e)
                raise RuntimeError(
                    {
                        "err": "httprequest.ai.failed",
                        "msg": _("AI 查询失败"),
                    }
                )
        else:
            raise RuntimeError(
                {
                    "err": "params.provider_key.not_support",
                    "msg": _("不支持该provider_key"),
                }
            )

        # 确保返回值有效
        if not refer_mi:
            raise RuntimeError({"err": "plugin.fail", "msg": _("插件拉取信息异常，请重试")})

        return refer_mi

    def _is_plugin_metadata_provider(self, provider_key):
        try:
            provider = PluginRuntime(self.session, CONF).registry.get(provider_key)
        except Exception:
            return False
        return META_LOOKUP_CAPABILITY in (provider.manifest.get("capabilities") or [])

    @js
    @auth
    async def get(self, id):
        book_id = int(id)
        if not self.can_view_book(book_id):
            return {"err": "book.not_found", "msg": _("书籍不存在")}
        mi = self.db.get_metadata(book_id, index_is_id=True)

        stream = self.get_argument("stream", None)
        if stream == "1":
            import json

            self.set_cors_headers()
            self.set_header("Cache-Control", "max-age=0")
            self.set_header("Content-Type", "application/x-ndjson")
            self.set_header("X-Accel-Buffering", "no")

            self.write(json.dumps({"err": "ok"}, ensure_ascii=False) + "\n")
            await self.flush()
            logging.info("[STREAM] 元信息已发送")

            async for b in self.plugin_search_books_stream(mi):
                if isinstance(b, dict) and b.get("event") in {"progress", "summary"}:
                    self.write(json.dumps(b, ensure_ascii=False) + "\n")
                    await self.flush()
                    continue
                d = self._fmt_refer_book(b)
                if d:
                    self.write(json.dumps(d, ensure_ascii=False) + "\n")
                    await self.flush()
                    logging.info("[STREAM] 已发送: %s (source=%s)", d.get("title", "?"), d.get("source", "?"))

            self.finish()
            return None

        books = self.plugin_search_books(mi)
        logging.info("开始处理 %d 个书籍信息源", len(books))
        rsp = []
        for b in books:
            d = self._fmt_refer_book(b)
            if d:
                rsp.append(d)

        logging.info("成功处理 %d/%d 个书籍信息", len(rsp), len(books))
        return {"err": "ok", "books": rsp, "summary": self._refer_summary}

    def _fmt_refer_book(self, b):
        keys = [
            "cover_url",
            "source",
            "website",
            "title",
            "author",
            "author_sort",
            "publisher",
            "isbn",
            "comments",
            "provider_key",
            "provider_value",
        ]
        if hasattr(b, "title") and hasattr(b, "authors"):
            b = {
                "title": b.title,
                "authors": b.authors,
                "author": b.author if hasattr(b, "author") else b.authors[0] if b.authors else "",
                "author_sort": b.author_sort if hasattr(b, "author_sort") else "",
                "publisher": b.publisher if hasattr(b, "publisher") else "",
                "isbn": b.isbn if hasattr(b, "isbn") else "",
                "comments": b.comments if hasattr(b, "comments") else "",
                "cover_url": b.cover_url if hasattr(b, "cover_url") else "",
                "source": b.source if hasattr(b, "source") else "",
                "website": b.website if hasattr(b, "website") else "",
                "provider_key": b.provider_key if hasattr(b, "provider_key") else "",
                "provider_value": b.provider_value if hasattr(b, "provider_value") else "",
                "pubdate": b.pubdate if hasattr(b, "pubdate") else None,
            }
        elif not isinstance(b, Mapping):
            return None

        if "title" not in b or not b["title"]:
            return None

        try:
            d = dict((k, b.get(k, "")) for k in keys)
            pubdate = b.get("pubdate")
            d["pubyear"] = pubdate.strftime("%Y") if pubdate else ""

            if d["title"].startswith("百度百科"):
                return None

            if not d["comments"]:
                d["comments"] = _("无详细介绍")
            return d
        except Exception:
            return None

    @js
    @auth
    def post(self, id):
        provider_key = self.get_argument("provider_key", "error")
        provider_value = self.get_argument("provider_value", "")
        only_meta = self.get_argument("only_meta", "")
        only_cover = self.get_argument("only_cover", "")
        book_id = int(id)
        if not provider_key:
            return {
                "err": "params.provider_key.invalid",
                "msg": _("provider_key参数错误"),
            }
        if not provider_value:
            return {
                "err": "params.provider_key.invalid",
                "msg": _("provider_value参数错误"),
            }
        if only_meta == "yes" and only_cover == "yes":
            return {"err": "params.conflict", "msg": _("参数冲突")}

        mi = self.db.get_metadata(book_id, index_is_id=True)
        if not mi:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(book_id, self.user_id())):
            return {"err": "user.no_permission", "msg": _("无权限")}

        original_cover_data = mi.cover_data
        try:
            refer_mi = self.plugin_get_book_meta(provider_key, provider_value, mi)
        except RuntimeError as e:
            return e.args[0] if e.args else {"err": "unknown.error", "msg": str(e)}

        # 旧版豆瓣入口在重搜失败时会回退返回本地书库记录，不能把它当作候选写入。
        if provider_key == douban_v2.KEY and refer_mi is mi and only_cover != "yes":
            return {"err": "metadata.not_found", "msg": _("未获取到所选记录，请重新搜索")}

        cover_fallback = False
        if only_cover == "yes":
            # 仅设置封面，检查封面数据是否有效
            refer_cover_data = getattr(refer_mi, "cover_data", None)
            if refer_cover_data and len(refer_cover_data) > 1 and refer_cover_data[1]:
                mi.cover_data = refer_cover_data
                mi.timestamp = datetime.datetime.now(datetime.timezone.utc)
            else:
                return {"err": "cover.empty", "msg": _("获取到的封面数据为空")}
        else:
            if only_meta == "yes":
                refer_mi.cover_data = None
            else:
                # 更新前检查封面数据是否有效
                if not refer_mi.cover_data and original_cover_data:
                    # 豆瓣封面获取失败，使用了本地原有封面
                    refer_mi.cover_data = original_cover_data
                    cover_fallback = True
                elif refer_mi.cover_data and len(refer_mi.cover_data) == 0:
                    refer_mi.cover_data = None
            if len(refer_mi.tags) == 0 and len(mi.tags) == 0:
                ts = []
                # 信息源可能缺少简介或作者（例如豆瓣详情页抓取失败），不能直接参与成员判断。
                # 只在这里归一化，不要改写 refer_mi：comments 为 None 时后续 smart_update
                # 会保留书库原有简介，改成空字符串反而会清空原简介。
                refer_title = refer_mi.title or ""
                refer_comments = refer_mi.comments or ""
                refer_authors = refer_mi.authors or []
                for tag in CONF["BOOK_NAV"].replace("=", "/").replace("\n", "/").split("/"):
                    if tag in refer_title or tag in refer_comments:
                        ts.append(tag)
                    elif tag in refer_authors:
                        ts.append(tag)
                if len(ts) > 0:
                    mi.tags += ts[:8]
                    logging.info("tags are %s" % ",".join(mi.tags))
                    self.db.set_tags(book_id, mi.tags)
            mi.smart_update(refer_mi, replace_metadata=True)

        set_metadata_preserving_external_paths(self.db, self.session, book_id, mi)
        if cover_fallback:
            return {
                "err": "ok",
                "msg": _("书籍信息更新成功，但豆瓣封面获取失败，已使用本地原有封面"),
            }
        return {"err": "ok"}


def _parse_json_object_body(handler):
    """解析 JSON 请求体，仅接受 JSON 对象，非法输入返回 None。"""
    try:
        data = tornado.escape.json_decode(handler.request.body)
    except (TypeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _parse_flag(value):
    """解析明确布尔值，并兼容既有 0/1 整数写法。"""
    if isinstance(value, bool):
        return True, value
    if type(value) is int and value in (0, 1):
        return True, bool(value)
    return False, None


def _is_delete_marker(value):
    return value == "__DELETE__" or (isinstance(value, list) and len(value) == 1 and value[0] == "__DELETE__")


class BookEdit(BaseHandler):
    @js
    @auth
    def post(self, bid):
        book = self.get_book(bid)
        bid = book["id"]
        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(bid, self.user_id())):
            return {"err": "permission", "msg": _("无权操作")}

        # 处理封面图上传
        if self.request.files:
            return self.upload_cover(bid)

        # 处理常规编辑
        data = _parse_json_object_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        KEYS = [
            "authors",
            "title",
            "comments",
            "tags",
            "publisher",
            "isbn",
            "series",
            "rating",
            "language",
        ]
        clear_tags = False
        for key, val in data.items():
            if key not in KEYS or _is_delete_marker(val):
                continue
            if key in ("authors", "tags"):
                if not isinstance(val, list) or any(not isinstance(item, str) for item in val):
                    return {"err": "params.invalid", "msg": _("请求参数格式错误")}
            elif key == "rating":
                if val is None:
                    continue
                if isinstance(val, bool) or not isinstance(val, (int, float)) or not 0 <= val <= 10:
                    return {"err": "params.invalid", "msg": _("请求参数格式错误")}
            elif key == "title":
                if not isinstance(val, str):
                    return {"err": "params.invalid", "msg": _("请求参数格式错误")}
            else:
                if val is not None and not isinstance(val, str):
                    return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        pubdate = data.get("pubdate")
        if pubdate not in (None, ""):
            if not isinstance(pubdate, str):
                return {"err": "params.invalid", "msg": _("请求参数格式错误")}
            if pubdate != "__DELETE__" and meta_common.str2date(pubdate) is None:
                return {
                    "err": "params.pudate.invalid",
                    "msg": _("出版日期参数错误，格式应为 2019-05-10或2019-05或2019年或2019"),
                }

        aliases = None
        if "aliases" in data:
            try:
                aliases = clean_aliases(data["aliases"], excluded=[data.get("title") or book["title"]])
            except (TypeError, ValueError):
                return {"err": "params.aliases.invalid", "msg": _("别名参数无效")}
        mi = self.db.get_metadata(bid, index_is_id=True)
        original_title = mi.title
        original_authors = tuple(mi.authors or ())
        # 卷序是 Calibre 的独立数值字段，不走通用白名单循环，避免原始字符串被
        # 直接赋给 Metadata。先确认请求后是否有丛书，再做校验，校验失败不写库。
        series_index_present = "series_index" in data
        parsed_series_index = SERIES_INDEX_DEFAULT
        reset_series_index = False
        if "series" in data:
            series_value = data["series"]
            if _is_delete_marker(series_value):
                resulting_series = ""
            else:
                resulting_series = str(series_value or "").strip()
        else:
            resulting_series = str(mi.series or "").strip()
        if series_index_present:
            try:
                parsed = parse_series_index(data["series_index"])
            except InvalidSeriesIndex:
                return {"err": "params.series_index.invalid", "msg": _("卷序参数错误，请输入数字")}
            reset_series_index = parsed is None
            parsed_series_index = SERIES_INDEX_DEFAULT if parsed is None else parsed
            if not resulting_series and not reset_series_index:
                return {"err": "params.series_index.invalid", "msg": _("请先设置丛书再填写卷序")}

        for key, val in data.items():
            if key in KEYS:
                is_delete = _is_delete_marker(val)
                if is_delete:
                    # 设置为空值，不同字段类型使用不同的空值
                    if key in ["authors", "tags"]:
                        # 列表类型使用空列表。Calibre 的 set_metadata 把空 tags 视为 null 而跳过，
                        # 空 authors 会被规范化为 Unknown，所以 tags 还要单独调用 set_tags 清空。
                        mi.set(key, [])
                        if key == "tags":
                            clear_tags = True
                    else:
                        # 其他类型使用空字符串
                        mi.set(key, " ")
                else:
                    if key == "comments":
                        val = utils.sanitize_book_comments(val)
                    mi.set(key, val)

        if series_index_present:
            mi.series_index = parsed_series_index
        elif "series" in data and not resulting_series:
            # 丛书被清空时同步恢复默认卷序，避免残留旧索引。
            mi.series_index = SERIES_INDEX_DEFAULT

        # Let Calibre regenerate sort values for changed names. A sort value
        # copied from the old metadata can otherwise still match searches.
        if mi.title != original_title:
            mi.title_sort = None
        if tuple(mi.authors or ()) != original_authors:
            mi.author_sort = None

        if data.get("pubdate", None):
            # 处理DELETE魔术字符串
            if data["pubdate"] == "__DELETE__":
                mi.set("pubdate", None)
            else:
                content = meta_common.str2date(data["pubdate"])
                if content is None:
                    return {
                        "err": "params.pudate.invalid",
                        "msg": _("出版日期参数错误，格式应为 2019-05-10或2019-05或2019年或2019"),
                    }
                mi.set("pubdate", content)

        if clear_tags or ("tags" in data and not data["tags"]):
            self.db.set_tags(bid, [])

        set_metadata_preserving_external_paths(self.db, self.session, bid, mi)
        if aliases is not None:
            AliasService(self.session).replace_book_aliases(bid, aliases, title=mi.title)
        return {"err": "ok", "msg": _("更新成功")}

    def upload_cover(self, bid):
        """处理封面图上传"""
        book = self.get_book(bid)
        bid = book["id"]

        # 获取上传的文件
        if "cover" not in self.request.files:
            return {"err": "params.cover.required", "msg": _("请选择要上传的封面图")}

        file_info = self.request.files["cover"][0]
        file_data = file_info["body"]
        file_name = decode_filename(file_info["filename"])

        # 检查文件类型
        allowed_types = [
            "image/jpeg",
            "image/png",
            "image/gif",
            "image/webp",
            "image/jpg",
            "image/pjpeg",
            "image/x-png",
        ]
        file_type = file_info["content_type"]
        if file_type not in allowed_types:
            # 尝试从文件名后缀判断
            file_ext = file_name.split(".")[-1].lower() if "." in file_name else ""
            if file_ext not in [
                "jpg",
                "jpeg",
                "png",
                "gif",
                "webp",
                "pjp",
                "jpe",
                "pjpeg",
                "jfif",
            ]:
                return {
                    "err": "params.cover.type",
                    "msg": _("只允许上传 JPEG、PNG、GIF、WebP 格式的图片"),
                }

        # 检查文件大小（限制为5MB）
        if len(file_data) > 5 * 1024 * 1024:
            return {"err": "params.cover.size", "msg": _("封面图大小不能超过5MB")}

        # 用魔数检测实际格式，不依赖用户可控的 content_type 或文件名
        IMAGE_MAGIC = {
            "jpeg": b"\xff\xd8\xff",
            "png": b"\x89PNG\r\n\x1a\n",
            "gif": b"GIF8",
        }
        file_ext = None
        for ext, magic in IMAGE_MAGIC.items():
            if file_data.startswith(magic):
                file_ext = ext
                break
        if file_data.startswith(b"RIFF") and file_data[8:12] == b"WEBP":
            # Calibre serves covers as JPEG. Decode before updating the existing cover.
            try:
                with Image.open(io.BytesIO(file_data), formats=["WEBP"]) as image, io.BytesIO() as jpeg:
                    frame = image.convert("RGBA")
                    cover = Image.new("RGB", frame.size, "white")
                    cover.paste(frame, mask=frame.getchannel("A"))
                    cover.save(jpeg, "JPEG", quality=90)
                    file_data = jpeg.getvalue()
            except (OSError, ValueError, Image.DecompressionBombError):
                return {"err": "params.cover.invalid", "msg": _("无法读取 WebP 封面图")}
            file_ext = "jpeg"
        if file_ext is None:
            return {
                "err": "params.cover.type",
                "msg": _("只允许上传 JPEG、PNG、GIF、WebP 格式的图片"),
            }

        try:
            # 获取书籍元数据
            mi = self.db.get_metadata(bid, index_is_id=True)

            # 设置封面数据
            mi.cover_data = (file_ext, file_data)

            # 强制更新书籍的timestamp，确保封面图URL变化
            from datetime import datetime

            mi.timestamp = datetime.utcnow()
            mi.last_modified = datetime.utcnow()

            # 保存元数据
            set_metadata_preserving_external_paths(self.db, self.session, bid, mi)

            self.cache.clear_caches(book_ids=[bid])
            return {"err": "ok", "msg": _("封面图上传成功")}
        except Exception:
            logging.exception("上传封面图失败")
            return {"err": "params.cover.save", "msg": _("封面图保存失败")}


class BookDelete(BaseHandler):
    @js
    @auth
    def post(self, bid):
        book = self.get_book(bid)
        bid = book["id"]
        can_manage = self.current_user.can_edit() and self.current_user.can_delete()
        if not can_manage or not (self.is_admin() or self.is_book_owner(bid, self.user_id())):
            return {"err": "permission", "msg": _("无权操作")}

        item = self.session.get(Item, bid)
        permanent = bool(item and item.scope == "private")
        external_indexed = is_external_index_book(self.session, bid)
        if external_indexed:
            delete_external_index_book_record(self.db, bid)
        else:
            # Calibre defaults to its per-library trash. Private books bypass
            # it so their files and metadata cannot appear in admin trash.
            self.db.delete_book(bid, permanent=permanent)
        # 同步清理该书籍对应的 ScanFile 记录，避免重新导入时因哈希重复被误判为 drop
        from webserver.models import ScanFile

        self.session.query(ScanFile).filter(ScanFile.book_id == bid).delete()
        AliasService(self.session).delete_book_aliases(bid)
        self.session.query(BookShare).filter(BookShare.book_id == bid).delete(synchronize_session=False)
        if external_indexed:
            self.session.query(Item).filter(Item.book_id == bid).delete()
        self.session.commit()
        BookShareService.invalidate_cache()
        self.add_msg("success", _("删除书籍《%s》") % book["title"])
        return {"err": "ok", "msg": _("删除成功")}


def book_download_denial(handler, book_id=None, allow_share_read=False):
    user = handler.current_user
    if getattr(handler, "inactive_user", None) is not None:
        return "inactive", _("无权操作，请先登录注册邮箱激活账号。")
    # 演示账号遵循访客下载权限。
    if not user or demo_mode.is_demo_restricted(CONF, user):
        share_allowed = BookAccessService.share_download_granted(handler, book_id)
        if allow_share_read:
            share_allowed = share_allowed or BookAccessService.share_read_granted(handler, book_id)
        if not CONF["ALLOW_GUEST_DOWNLOAD"] and not share_allowed:
            return "not_login", _("请先登录")
    elif not user.can_save():
        return "permission", _("无权操作")
    elif not user.is_active():
        return "inactive", _("无权操作，请先登录注册邮箱激活账号。")
    return None


class BookDownloadQuota(BaseHandler):
    @js
    def get(self):
        try:
            book_id = int(self.get_argument("book_id", ""))
        except (TypeError, ValueError):
            book_id = None
        book_format = self.get_argument("format", "").strip().lower() or None
        user = self.current_user
        guest = not user or demo_mode.is_demo_restricted(CONF, user)
        if guest:
            if not CONF.get("ENABLE_GUEST_DOWNLOAD_QUOTA", False):
                return {"err": "ok", "allowed": True, "used": 0, "quota": 0, "scope": "guest", "enabled": False}
            result = GuestDownloadQuotaService.get_usage(self.session, self.request.remote_ip, book_id)
            if result.allowed:
                return {"err": "ok", "allowed": True, "used": result.used, "quota": result.quota, "scope": "guest"}
            return {
                "err": "quota.exceeded",
                "allowed": False,
                "used": result.used,
                "quota": result.quota,
                "scope": "guest",
                "msg": _("访客今日下载次数已达上限(%d/%d)，请明天再试") % (result.used, result.quota),
            }
        if user.is_admin() or not CONF.get("ENABLE_DOWNLOAD_QUOTA", False):
            return {"err": "ok", "allowed": True, "used": 0, "quota": 0, "scope": "reader", "exempt": bool(user.is_admin())}
        result = DownloadQuotaService.get_usage(self.session, user, book_id, book_format)
        if result.allowed:
            return {"err": "ok", "allowed": True, "used": result.used, "quota": result.quota, "scope": "reader"}
        return {
            "err": "quota.exceeded",
            "allowed": False,
            "used": result.used,
            "quota": result.quota,
            "scope": "reader",
            "msg": _("今日下载次数已达上限(%d/%d)，请明天再试") % (result.used, result.quota),
        }


class BookDownload(BaseHandler, web.StaticFileHandler):
    def set_extra_headers(self, path):
        scene = "read" if self.is_inline and not self.is_opds else "download"
        if book_captcha_enabled(scene):
            self.set_header("Cache-Control", "private, no-store")

    def send_error_of_not_invited(self):
        self.set_header("WWW-Authenticate", "Basic")
        self.set_status(401)
        raise web.Finish()

    def initialize(self):
        web.StaticFileHandler.initialize(self, path="/")
        self.is_opds = self.get_argument("from", "") == "opds"
        self.is_inline = self.get_argument("inline", "") == "1"
        self._quota_book_id = None
        self._quota_format = None
        self._quota_book = None
        self._active_quota_ticket = None
        BaseHandler.initialize(self)

    def _request_book_id(self):
        filename = self.request.path.rstrip("/").split("/")[-1]
        bid, dot, _fmt = filename.rpartition(".")
        return int(bid) if dot and bid.isascii() and bid.isdigit() else None

    def _request_format(self):
        filename = self.request.path.rstrip("/").split("/")[-1]
        bid, dot, fmt = filename.rpartition(".")
        if not dot or not (bid.isascii() and bid.isdigit()) or not fmt:
            return ""
        return fmt.lower()

    def head(self, path):
        return self.get(path, include_body=False)

    def _send_quota_exceeded(self, result):
        if result.scope == "guest":
            message = _("访客今日下载次数已达上限(%d/%d)，请明天再试") % (result.used, result.quota)
        else:
            message = _("今日下载次数已达上限(%d/%d)，请明天再试") % (result.used, result.quota)
        self.clear_header("Content-Disposition")
        self.clear_header("Content-Length")
        self.clear_header("Content-Range")
        self.clear_header("Content-Type")
        self.set_status(429)
        self.set_header("Content-Type", "application/json; charset=UTF-8")
        self.set_header("Cache-Control", "no-store")
        self.set_header("X-Download-Quota-Used", str(result.used))
        self.set_header("X-Download-Quota-Limit", str(result.quota))
        self.finish(
            json.dumps(
                {
                    "err": "quota.exceeded",
                    "allowed": False,
                    "used": result.used,
                    "quota": result.quota,
                    "scope": result.scope,
                    "msg": message,
                },
                ensure_ascii=False,
            )
        )
        raise web.Finish()

    def _charge_download_quota(self):
        # HEAD and true inline PDF reading previews do not consume quota. Any
        # other inline=1 request still returns an attachment (EPUB/MOBI/TXT...)
        # and must be counted like a normal download.
        if self.request.method == "HEAD" or (self.is_inline and not self.is_opds and self._quota_format == "pdf"):
            return None
        if self._quota_book_id is None or not self._quota_format:
            return None
        user = self.current_user
        if not user or demo_mode.is_demo_restricted(CONF, user):
            if not CONF.get("ENABLE_GUEST_DOWNLOAD_QUOTA", False):
                return None
            result = GuestDownloadQuotaService.charge(self.session, self.request.remote_ip, self._quota_book_id)
            if not result.allowed:
                self._send_quota_exceeded(result)
            if result.charge_id is None:
                return None
            return {"kind": "guest", "result": result, "released": False}
        if user.is_admin() or not CONF.get("ENABLE_DOWNLOAD_QUOTA", False):
            return None
        reader_id = user.id
        result = DownloadQuotaService.charge(self.session, user, self._quota_book_id, self._quota_format)
        if not result.allowed:
            self._send_quota_exceeded(result)
        if result.charge_id is None:
            return None
        return {"kind": "reader", "reader_id": reader_id, "result": result, "released": False}

    def _release_download_quota(self, ticket):
        if not ticket or ticket.get("released"):
            return
        ticket["released"] = True
        result = ticket["result"]
        if result.charge_id is None:
            return
        try:
            if ticket["kind"] == "guest":
                GuestDownloadQuotaService.release(
                    self.session,
                    self.request.remote_ip,
                    self._quota_book_id,
                    result.day,
                    charge_id=result.charge_id,
                )
            else:
                DownloadQuotaService.release(
                    self.session,
                    ticket["reader_id"],
                    self._quota_book_id,
                    self._quota_format,
                    result.day,
                    charge_id=result.charge_id,
                )
        except Exception:
            logging.warning("[download_quota] failed to refund failed download", exc_info=True)

    def _commit_download_quota(self, ticket):
        if not ticket or ticket.get("settled") or ticket.get("released"):
            return
        ticket["settled"] = True
        result = ticket["result"]
        if result.charge_id is None:
            return
        try:
            if ticket["kind"] == "guest":
                GuestDownloadQuotaService.commit(
                    self.session,
                    self.request.remote_ip,
                    self._quota_book_id,
                    result.day,
                    charge_id=result.charge_id,
                )
            else:
                DownloadQuotaService.commit(
                    self.session,
                    ticket["reader_id"],
                    self._quota_book_id,
                    self._quota_format,
                    charge_id=result.charge_id,
                )
        except Exception:
            logging.warning("[download_quota] failed to settle completed download", exc_info=True)

    async def get(self, path, include_body=True):
        try:
            await web.StaticFileHandler.get(self, path, include_body)
        finally:
            ticket = self._active_quota_ticket
            if ticket is not None and not ticket.get("settled") and not ticket.get("stream_completed"):
                self._release_download_quota(ticket)

    @classmethod
    def get_content_version(cls, abspath: str) -> str:
        # StaticFileHandler computes ETag through the classmethod get_content;
        # this subclass overrides get_content as an instance hook, so hash the
        # base implementation directly instead of calling it with ``cls``.
        data = web.StaticFileHandler.get_content(abspath)
        hasher = hashlib.sha512()
        if isinstance(data, bytes):
            hasher.update(data)
        else:
            for chunk in data:
                hasher.update(chunk)
        return hasher.hexdigest()

    def _record_download(self):
        book = self._quota_book
        if book is None:
            return
        self.user_history("download_history", book)
        self.count_increase(book["id"], count_download=1)

    def get_content(self, abspath, start=None, end=None):
        ticket = self._charge_download_quota()
        # Only requests that passed quota and path validation reach this point;
        # rejected (429) or missing (404) requests must not pollute statistics.
        self._record_download()
        self._active_quota_ticket = ticket
        return self._stream_with_quota(abspath, start, end, ticket)

    def _stream_with_quota(self, abspath, start, end, ticket):
        completed = False
        try:
            yield from web.StaticFileHandler.get_content(abspath, start, end)
            completed = True
            if ticket is not None:
                self._commit_download_quota(ticket)
                ticket["stream_completed"] = True
        finally:
            if ticket is not None and not completed:
                self._release_download_quota(ticket)

    def prepare(self):
        BaseHandler.prepare(self)
        book_id = self._request_book_id()
        if self.is_inline and not self.is_opds and not require_online_read_permission(self, book_id=book_id):
            return
        # 只读分享的在线阅读例外仅适用于 PDF 内联流；其他格式即使带 inline=1 也按下载权限校验。
        allow_share_read = self.is_inline and not self.is_opds and self._request_format() == "pdf"
        denial = book_download_denial(
            self,
            book_id=book_id,
            allow_share_read=allow_share_read,
        )
        if denial:
            code, reason = denial
            if code == "not_login":
                if self.is_opds:
                    return self.send_error_of_not_invited()
                book_id = self.path_args[0].partition(".")[0]
                return self.redirect_to_login(f"/book/{book_id}")
            raise web.HTTPError(403, reason=reason)

    def parse_url_path(self, url_path: str) -> str:
        filename = url_path.split("/")[-1]
        bid, dot, fmt = filename.rpartition(".")
        if not dot or not (bid.isascii() and bid.isdigit()) or not fmt:
            raise web.HTTPError(404, reason=_("书籍不存在"))
        fmt = fmt.lower()
        logging.error("download %s bid=%s, fmt=%s" % (filename, bid, fmt))
        book = self.get_book_or_404(bid)
        scene = "read" if self.is_inline and not self.is_opds else "download"
        if not require_book_captcha(self, bid, scene, redirect=not self.is_inline and not self.is_opds):
            raise web.Finish()
        book_id = book["id"]
        self._quota_book_id = book_id
        self._quota_format = fmt
        self._quota_book = book
        if "fmt_%s" % fmt not in book:
            raise web.HTTPError(404, reason=_("%s格式无法下载" % fmt))

        path = book["fmt_%s" % fmt]
        if not os.path.exists(path):
            raise web.HTTPError(404, reason=_("格式文件不存在: %s") % path)
        # PDF 保留正确的媒体类型；只有在线阅读入口显式要求时才内联展示。
        # 普通下载和 OPDS 都必须返回 attachment，避免下载按钮退化为浏览器预览。
        if self.is_opds:
            disposition = f'attachment; filename="{book_id}.{fmt}"'
        elif fmt == "pdf" and self.is_inline:
            filename = urllib.parse.quote_plus(f"{book_id}-{book['title']}.{fmt}")
            disposition = f'inline; filename="{filename}"'
        else:
            title = book["title"]
            naming = CONF.get("DOWNLOAD_FILENAME_FORMAT")
            if naming == "title-author":
                authors = (name.strip() for name in (book.get("authors") or ()))
                author = " & ".join(name for name in authors if name not in ("", "Unknown", "未知", "未知作者", "佚名"))
                stem = f"{title}-{author}" if author else title
            elif naming == "title":
                stem = title
            else:
                stem = f"{book_id}-{title}"
            filename = f"{stem}.{fmt}"
            # filename 保留旧客户端使用的编码，filename* 用百分号编码表示 UTF-8 文件名。
            fallback = urllib.parse.quote_plus(filename)
            encoded = urllib.parse.quote(filename, safe="")
            disposition = f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"

        self.set_header("Content-Disposition", disposition)
        self.set_header("Content-Type", "application/pdf" if fmt == "pdf" else "application/octet-stream")
        return path

    def get_content_type(self):
        # StaticFileHandler sets this after parse_url_path; keep managed-only
        # formats as downloads instead of using the host's MIME association.
        if os.path.splitext(self.absolute_path)[1].lower().lstrip(".") in MANAGED_DOCUMENT_FORMATS:
            return "application/octet-stream"
        return super().get_content_type()

    @classmethod
    def get_absolute_path(cls, root: str, path: str) -> str:
        return path


class BookNav(ListHandler):
    @js
    def get(self):
        if not self.can_view_books():
            return {"err": "ok", "navs": []}
        tagmap = self.all_tags_with_count()
        navs = []
        done = set()
        for line in CONF["BOOK_NAV"].split("\n"):
            line = utils.super_strip(line)
            p = line.split("=")
            if len(p) != 2:
                continue
            h1, tags = p
            tags = [v.strip() for v in tags.split("/")]
            done.update(tags)
            tag_items = [{"name": v, "count": tagmap.get(v, 0)} for v in tags if tagmap.get(v, 0) > 0]
            if tag_items:
                navs.append({"legend": h1, "tags": tag_items})

        tag_items = [{"name": tag, "count": cnt} for tag, cnt in tagmap.items() if tag not in done]
        navs.append({"legend": _("其他"), "tags": tag_items})

        return {"err": "ok", "navs": navs}


class RecentBook(ListHandler):
    @js
    def get(self):
        if not self.can_view_books():
            return self.render_book_list([], ids=[], title=_("新书推荐"), sort_by_id=True)
        title = _("新书推荐")
        ids = self.books_by_id()
        return self.render_book_list([], ids=ids, title=title, sort_by_id=True)


class LibraryBook(ListHandler):
    def format_books(self, books):
        return self.attach_merge_eligibility(super().format_books(books))

    def fmt(self, book):
        data = super().fmt(book)
        data["available_formats"] = [fmt.upper() for fmt in (book.get("available_formats") or [])]
        return data

    @js
    async def get(self):
        if not self.can_view_books():
            return self.render_book_list([], ids=[], title=_("书库"), sort_by_id=True)
        title = _("书库")
        stream = self.get_argument("stream", None)
        ids = self.books_by_id()
        for field in ("publisher", "author", "tag"):
            value = self.get_argument(field, "")
            if value and value != "全部":
                facet_ids = set(self.db.search_getting_ids(f"{field}:'{value}'", ""))
                ids = [book_id for book_id in ids if book_id in facet_ids]

        formats = {fmt.strip().upper() for value in self.get_arguments("format") for fmt in value.split(",")}
        formats.difference_update(("", "全部"))
        ids = filter_library_book_ids(
            self.cache,
            ids,
            formats=formats,
            query=self.get_argument("query", ""),
            title=self.get_argument("title", ""),
        )
        if stream == "1":
            return await self.stream_book_list([], ids=ids, title=title, sort_by_id=True)

        return self.render_book_list([], ids=ids, title=title, sort_by_id=True)


class SearchSuggestions(BaseHandler):
    @js
    async def get(self):
        self.set_header("Cache-Control", "private, no-store")
        keyword = self.get_argument("name", "").strip()
        scope = self.get_argument("field", "all")
        if not keyword or (scope != "all" and scope not in SUGGESTION_FIELDS):
            return {"err": "ok", "items": []}

        private_book_ids = self._get_private_book_ids()
        items = await search_suggestions(self.cache, keyword, scope, private_book_ids)
        if items and private_book_ids != self._get_private_book_ids():
            # A scope or ownership change while scanning may invalidate a candidate.
            items = []
        return {"err": "ok", "items": items}


class SearchFields(BaseHandler):
    @js
    def get(self):
        return describe_fields()


class SearchBook(ListHandler):
    @js
    async def get(self):
        name = self.get_argument("name", "").strip()
        filters = self.get_argument("filters", "")
        sort = self.get_argument("sort", "")
        order = self.get_argument("order", "")
        if not name and not filters.strip():
            return {"err": "params.invalid", "msg": _("请输入搜索关键字")}

        compiled = compile_search_request(name=name, filters=filters, sort=sort, order=order)
        if compiled["errors"]:
            return {"err": "params.search.invalid", "msg": _("搜索条件有误"), "errors": compiled["errors"]}

        canonical = compiled["canonical_query"]
        keyword = compiled["keyword"]
        if compiled["mode"] == "structured":
            ids = set(await self.search_library(canonical))
            if keyword:
                ids = self.sort_ids_by_title_relevance(ids, keyword)
            else:
                ids = sorted(ids, reverse=True)
        else:
            ids = await self.find_ids(name, query=canonical)
        if compiled["sort"]:
            ids = self.sort_ids_by_field(ids, compiled["sort"], compiled["order"])

        display = name if name else compiled["human_readable"]
        title = _("搜索：%(name)s") % {"name": display}
        rendered = self.render_book_list([], ids=ids, title=title)
        search_meta = {
            "mode": compiled["mode"],
            "schema_version": 1,
            "canonical_query": canonical,
            "human_readable": compiled["human_readable"],
            "match": compiled["match"],
            "keyword": compiled["keyword"],
            "raw_query": compiled["raw_query"],
            "clauses": compiled["clauses"],
            "filters": compiled["filters"],
            "sort": compiled["sort"],
            "order": compiled["order"],
            "hit_count": rendered["total"],
        }
        rendered["canonical_query"] = canonical
        rendered["human_readable"] = compiled["human_readable"]
        rendered["clauses"] = compiled["clauses"]
        rendered["hit_count"] = rendered["total"]
        rendered["search"] = search_meta
        return rendered

    async def find_ids(self, name, query=None):
        search_query = query if query is not None else name
        simplified = self.use_simplified_keywords(name)
        ids = set(await self.search_library(search_query))
        if simplified:
            title_alias_ids, author_names = await asyncio.to_thread(
                find_simplified_alias_matches, self.settings["SessionMaker"], name
            )
        else:
            alias_service = AliasService(self.session)
            title_alias_ids = alias_service.find_book_ids(name)
            author_names = alias_service.matching_author_names(name)
        ids.update(title_alias_ids)
        for author_name in author_names:
            author_id = self.cache.get_item_id("authors", author_name)
            if author_id:
                ids.update(self.db.get_books_for_category("authors", author_id))
        return self.sort_ids_by_title_relevance(ids, name, title_alias_ids=title_alias_ids, simplified=simplified)

    def sort_ids_by_field(self, ids, field, order):
        calibre_field = SORT_FIELDS[field]["calibre"]

        def value_for(book_id):
            if field == "id":
                return book_id
            value = self.cache.field_for(calibre_field, book_id)
            if isinstance(value, (list, tuple)):
                value = " ".join(str(item) for item in value)
            if value is None or value == "":
                return None
            if isinstance(value, datetime.datetime):
                return value.timestamp()
            if field == "rating":
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return None
            return str(value).casefold()

        present = []
        missing = []
        for book_id in ids:
            value = value_for(book_id)
            if value is None:
                missing.append(book_id)
            else:
                present.append((value, book_id))
        present.sort(key=lambda item: (item[0], item[1]), reverse=(order == "desc"))
        missing.sort(reverse=True)
        return [book_id for _, book_id in present] + missing

    def sort_ids_by_title_relevance(self, ids, keyword, title_alias_ids=None, *, simplified=False):
        """calibre 的 cache.search() 返回的是未排序的匹配集合，书名命中和简介、标签等其他字段
        命中的结果混杂在一起。这里把书名命中的结果排到前面，同一优先级内按 id 从大到小排列。
        """
        search_key = simplified_search_key if simplified else str.lower
        keyword = search_key((keyword or "").strip())
        title_alias_ids = title_alias_ids or set()

        def sort_key(book_id):
            book_title = search_key(self.cache.field_for("title", book_id) or "")
            title_matched = (bool(keyword) and keyword in book_title) or book_id in title_alias_ids
            return (0 if title_matched else 1, -book_id)

        return sorted(ids, key=sort_key)


class HotBook(ListHandler):
    @js
    def get(self):
        if not self.can_view_books():
            return self.render_book_list([], ids=[], title=_("热度榜单"))
        title = _("热度榜单")
        user_id = self.user_id()

        # 管理员可查看全部私藏图书，普通用户只可查看自己的私藏图书。
        if self.is_admin():
            db_items = self.session.query(Item).filter(Item.count_visit > 1).order_by(Item.count_download.desc())
        elif user_id:
            db_items = (
                self.session.query(Item)
                .filter(Item.count_visit > 1, (Item.scope != "private") | (Item.collector_id == user_id))
                .order_by(Item.count_download.desc())
            )
        else:
            db_items = (
                self.session.query(Item)
                .filter(Item.count_visit > 1, Item.scope != "private")
                .order_by(Item.count_download.desc())
            )

        count = db_items.count()
        start = self.get_argument_start()
        delta = 60
        page_max = int(count / delta)
        page_now = int(start / delta)
        pages = []
        for p in range(page_now - 3, page_now + 3):
            if 0 <= p and p <= page_max:
                pages.append(p)
        items = db_items.limit(delta).offset(start).all()
        ids = [item.book_id for item in items]
        books = self.get_books(ids=ids)
        self.do_sort(books, "count_download", False)
        return self.render_book_list(books, title=title)


def decode_filename(filename):
    """处理中文文件名编码问题
    Tornado 默认以 latin-1 解析 multipart/form-data 中的 filename，
    当文件名包含中文等非 ASCII 字符时，需要尝试解码为 UTF-8
    """
    if not filename:
        return filename

    try:
        # 尝试将 latin-1 编码的字节重新解释为 UTF-8
        # 这适用于 Tornado 将 UTF-8 字节错误解析为 latin-1 的情况
        return filename.encode("latin1").decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError, AttributeError):
        # 如果已经是 UTF-8 或解码失败，保持原样
        return filename


UPLOAD_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
# 白名单：仅拒绝路径穿越元字符（\ / 空字节），放行中文、空格、点等合法文件名字符；
# fullmatch 作为 CodeQL 认可的净化器，配合下方 basename + commonpath 校验限制路径。
UPLOAD_FILENAME_RE = re.compile(r"[^\\\/\x00]{1,255}")


class BookUploadBase(BaseHandler):
    """封装普通上传与分片上传共用的权限校验、路径解析与入库逻辑"""

    EBOOK_MAGIC = {
        "epub": b"PK\x03\x04",
        "pdf": b"%PDF",
        "cbz": b"PK\x03\x04",
        "zip": b"PK\x03\x04",
        "cbr": b"Rar!\x1a\x07",
        "rar": b"Rar!\x1a\x07",
    }

    def check_upload_permission(self):
        user = self.current_user
        if getattr(self, "inactive_user", None) is not None:
            return {"err": "user.activation_required", "msg": _("账号尚未激活")}
        # 检查访客上传权限
        if not user:
            if not CONF.get("ALLOW_GUEST_UPLOAD", False):
                return {"err": "user.need_login", "msg": _("请先登录")}
        elif not user.can_upload():
            return {"err": "permission", "msg": _("无权操作")}
        return None

    def resolve_upload_path(self, name):
        # reject unsafe filename patterns early
        if (
            not name
            or name in (".", "..")
            or "\x00" in name
            or os.path.sep in name
            or (os.path.altsep and os.path.altsep in name)
        ):
            return None
        upload_dir = os.path.realpath(CONF["upload_path"])
        # 使用 os.path.basename 提取纯文件名，再以白名单正则 fullmatch 校验：
        # fullmatch 是 CodeQL 认可的净化器，可将源自 get_argument 的污点标记为受控，
        # 避免下游 open/os.remove 被标脏
        safe_name = os.path.basename(name)
        if not safe_name or safe_name in (".", "..") or not UPLOAD_FILENAME_RE.fullmatch(safe_name):
            return None
        fpath = os.path.realpath(os.path.join(upload_dir, safe_name))
        try:
            if os.path.commonpath([upload_dir, fpath]) != upload_dir:
                return None
        except ValueError:
            return None
        return fpath

    def get_chunk_dir(self, upload_id):
        if not upload_id or not UPLOAD_ID_RE.match(upload_id):
            return None
        chunks_root = os.path.realpath(os.path.join(CONF["upload_path"], "chunks"))
        owner = str(self.user_id() or "guest")
        chunk_dir = os.path.realpath(os.path.join(chunks_root, owner, upload_id))
        # 再次校验拼接后的路径仍在chunks根目录之内，防御路径穿越
        if not chunk_dir.startswith(chunks_root + os.sep):
            return None
        return chunk_dir

    def get_chunk_part_path(self, chunk_dir, chunk_index):
        # chunk_index 已在调用方校验为 [0, total_chunks) 范围内的整数，
        # 这里再做一次路径包含性校验，确保拼接结果始终落在chunk_dir之内
        chunk_path = os.path.realpath(os.path.join(chunk_dir, "%d.part" % chunk_index))
        if not chunk_path.startswith(chunk_dir + os.sep):
            return None
        return chunk_path

    def cleanup_stale_chunk_dirs(self):
        """清理当前用户超过TTL仍未完成的分片目录，避免异常中断上传后残留垃圾文件"""
        chunks_root = os.path.realpath(os.path.join(CONF["upload_path"], "chunks"))
        owner = str(self.user_id() or "guest")
        owner_dir = os.path.realpath(os.path.join(chunks_root, owner))
        if not owner_dir.startswith(chunks_root + os.sep) or not os.path.isdir(owner_dir):
            return
        ttl = CONF.get("UPLOAD_CHUNK_TTL_SECONDS", 24 * 3600)
        now = time.time()
        for entry in os.listdir(owner_dir):
            d = os.path.realpath(os.path.join(owner_dir, entry))
            # 再次进行路径包含性校验，确保清理目标仍在owner_dir之内，防御路径穿越
            if not d.startswith(owner_dir + os.sep):
                continue
            try:
                if os.path.isdir(d) and now - os.path.getmtime(d) > ttl:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                continue

    def _remove_rejected_upload(self, fpath):
        upload_dir = os.path.realpath(CONF["upload_path"])
        cleanup_path = os.path.realpath(fpath)
        try:
            if os.path.commonpath([upload_dir, cleanup_path]) == upload_dir and cleanup_path != upload_dir:
                os.remove(cleanup_path)
        except (OSError, ValueError):
            pass

    def _save_media_type(self, book_id, media_type, item=None):
        item = item or self.session.query(Item).filter(Item.book_id == book_id).first()
        if not item:
            item = Item()
            item.book_id = book_id
            item.collector_id = self.user_id()
        if not item.media_type_locked:
            item.media_type = merge_media_type(item.media_type, media_type)
        item.save()
        return item

    @contextmanager
    def _upload_staging_path(self, fpath, fmt):
        if fmt != "pdf":
            yield fpath
            return
        # A concurrent upload of the same filename can arrive while PDF metadata is being read.
        with tempfile.TemporaryDirectory(prefix="pdf-upload-", dir=os.path.dirname(fpath)) as directory:
            yield os.path.join(directory, os.path.basename(fpath))

    def resolve_upload_target(self):
        """解析并校验“上传新格式”指定的目标书籍 bid。"""
        raw_bid = self.get_argument("bid", "")
        if not raw_bid:
            return None, None
        if not re.fullmatch(r"[1-9][0-9]{0,17}", raw_bid):
            return None, {"err": "params.book.invalid", "msg": _("书籍不存在")}
        bid = int(raw_bid)
        books = self.db.get_data_as_dict(ids=[bid])
        if not books:
            return None, {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if (
            not self.current_user
            or not self.current_user.can_edit()
            or not (self.is_admin() or self.is_book_owner(bid, self.user_id()))
        ):
            return None, {"err": "permission", "msg": _("无权操作")}
        return books[0], None

    async def import_uploaded_book(self, fpath, fmt, target_book=None):
        try:
            analysis = analyze_media_file(fpath, fmt)
        except InvalidMediaError as err:
            logging.warning("reject uploaded media %s: %s", fpath, err.message)
            self._remove_rejected_upload(fpath)
            return {"err": "params.format", "msg": _("文件校验失败：%s") % err.message}

        # 漫画容器不解压读取元数据，使用文件名构造最小 Calibre metadata。
        if fmt in MANAGED_DOCUMENT_FORMATS:
            mi = filename_metadata(fpath)
        elif fmt in COMIC_CONTAINER_FORMATS:
            from calibre.ebooks.metadata.book.base import Metadata

            mi = Metadata(os.path.splitext(os.path.basename(fpath))[0], [_("佚名")])
        elif fmt == "pdf":
            loop = asyncio.get_running_loop()
            mi = await loop.run_in_executor(_PDF_UPLOAD_EXECUTOR, read_pdf_upload_metadata, fpath)
        else:
            from calibre.ebooks.metadata.meta import get_metadata

            with open(fpath, "rb") as stream:
                mi = get_metadata(stream, stream_type=fmt, use_libprs_metadata=True)
                mi.title = utils.super_strip(mi.title)
                # 保留所有作者信息，与批量导入逻辑保持一致
                mi.authors = [utils.super_strip(s) for s in mi.authors]

        # 非结构化的格式，calibre无法识别准确的信息，直接从文件名提取
        if fmt in ["txt", "pdf"]:
            # 使用文件名提取标题，与批量导入逻辑保持一致
            fname = os.path.basename(fpath)
            mi.title = os.path.splitext(fname)[0]
            mi.authors = [_("佚名")]
            # 确保author_sort也被设置，与批量导入逻辑保持一致
            mi.author_sort = mi.authors[0] if mi.authors else ""

        mi.comments = utils.sanitize_book_comments(mi.comments)
        logging.info("upload mi.title = " + repr(mi.title))
        target_book_id = int(target_book["id"]) if target_book is not None else None
        if target_book_id is not None:
            target_formats = target_book.get("available_formats") or ()
            if isinstance(target_formats, str):
                target_formats = target_formats.replace(",", " ").split()
            if any(str(value).upper() == fmt.upper() for value in target_formats):
                self._save_media_type(target_book_id, analysis.media_type)
                return {
                    "err": "samebook",
                    "msg": _("书籍《%s》已存在这一图书格式 %s") % (target_book.get("title") or mi.title, fmt),
                    "book_id": target_book_id,
                }

        books = [] if target_book_id is not None else self.db.books_with_same_title(mi)
        same_author_book_id = None

        if books:
            # 区分同名同作者和同名不同作者的书籍。只有当前用户可编辑且为管理员
            # 或书籍所有者时，才允许把上传格式合并到已有书籍、修改其元数据。
            candidates = [
                book
                for book in self.db.get_data_as_dict(ids=books)
                if self.current_user
                and self.current_user.can_edit()
                and (self.is_admin() or self.is_book_owner(book["id"], self.user_id()))
            ]
            for b in matching_import_books(mi, fmt, candidates):
                book_authors = b.get("authors", [])
                mi_authors = mi.authors

                # 检查作者是否相同
                if fmt in MANAGED_DOCUMENT_FORMATS or set(book_authors) == set(mi_authors):
                    same_author_book_id = b.get("id")
                    # 检查是否已存在相同格式。重传也会回填旧记录的媒体分类。
                    if fmt.upper() in b.get("available_formats", ""):
                        self._save_media_type(same_author_book_id, analysis.media_type)
                        return {
                            "err": "samebook",
                            "msg": _("书籍《%s》已存在这一图书格式 %s") % (mi.title, fmt),
                            "book_id": same_author_book_id,
                        }

        if target_book_id is not None:
            logging.info(
                "import [%s] to target book %d from %s with format %s",
                repr(mi.title),
                target_book_id,
                fpath,
                fmt,
            )
            added = add_book_format(self.db, target_book_id, mi, fpath, fmt, replace=False)
            if not added:
                if self.cache.has_format(target_book_id, fmt.upper()):
                    self._save_media_type(target_book_id, analysis.media_type)
                    return {
                        "err": "samebook",
                        "msg": _("书籍《%s》已存在这一图书格式 %s") % (target_book.get("title") or mi.title, fmt),
                        "book_id": target_book_id,
                    }
                return {"err": "upload.error", "msg": _("上传失败，请稍后再试")}
            book_id = target_book_id
            self._save_media_type(book_id, analysis.media_type)
        # 如果存在同名同作者书籍，添加格式到该书籍
        elif same_author_book_id:
            logging.info("import [%s] from %s with format %s", repr(mi.title), fpath, fmt)
            add_book_format(self.db, same_author_book_id, mi, fpath, fmt)
            book_id = same_author_book_id
            self._save_media_type(book_id, analysis.media_type)
        else:
            book_id = self.db.import_book(mi, [fpath])
            self.user_history("upload_history", {"id": book_id, "title": mi.title})
            item = self.session.query(Item).filter(Item.book_id == book_id).first()
            if item is None:
                item = Item()
                item.book_id = book_id
            item.collector_id = self.user_id()
            item.media_type = analysis.media_type
            try:
                item.create_time = self.cache.field_for("timestamp", book_id)
            except Exception:
                item.create_time = datetime.datetime.now()
            item.save()
        self.add_msg("success", _("导入书籍成功！"))
        AutoFillService().auto_fill(book_id)
        self.run_auto_transforms(book_id, fmt)
        return {"err": "ok", "book_id": book_id}

    def run_auto_transforms(self, book_id, fmt):
        """新书入库后，按连接配置自动处理正文。

        默认手动：只有把 trigger 显式配成 auto 的插件才会执行，且只有声明了
        supports_auto_trigger 的插件才允许配置该选项。自动改写用户刚上传的
        文件不可逆，因此宁可不做也不默认做。
        """
        try:
            from webserver.services.book_transform import auto_fix_encoding

            runtime = PluginRuntime(self.session, CONF)
            for connection in runtime.connections_for(TRANSFORM_CAPABILITY):
                plugin_key = runtime.plugin_key_of(connection)
                provider = runtime.registry.get(plugin_key)
                if trigger_of(connection.config) != TRIGGER_AUTO:
                    continue
                if not getattr(provider, "supports_auto_trigger", False):
                    continue
                if str(fmt or "").upper() not in getattr(provider, "supported_formats", frozenset()):
                    continue
                auto_fix_encoding(AsyncService(), book_id, self.user_id(), connection.id)
        except Exception as err:  # 自动处理失败不得影响上传本身
            logging.warning("新书自动处理调度失败 book=%s: %s", book_id, err)


class BookUpload(BookUploadBase):
    def get_upload_file(self):
        # for unittest mock
        files = self.request.files.get("ebook")
        if not files:
            return None, None
        p = files[0]
        filename = decode_filename(p["filename"])
        filename = urllib.parse.unquote(filename)
        return (filename, p["body"])

    @js
    async def post(self):
        err = self.check_upload_permission()
        if err:
            return err
        target_book, err = self.resolve_upload_target()
        if err:
            return err
        name, data = self.get_upload_file()
        if not name or data is None:
            return {"err": "params.ebook", "msg": _("请选择要上传的文件")}
        logging.error("upload book name = " + repr(name))
        # strip path components to prevent directory traversal
        name = os.path.basename(name)
        fmt = os.path.splitext(name)[1]
        fmt = fmt[1:] if fmt else None
        if not fmt:
            return {"err": "params.filename", "msg": _("文件名不合法")}
        fmt = fmt.lower()

        # validate format against whitelist before touching disk
        from webserver.handlers.scan import SCAN_EXT

        if fmt not in SCAN_EXT:
            return {"err": "params.format", "msg": _("不支持的文件格式: %s") % fmt}

        # validate magic bytes for structured formats
        if fmt in self.EBOOK_MAGIC and not data.startswith(self.EBOOK_MAGIC[fmt]):
            return {"err": "params.format", "msg": _("文件内容与格式不匹配")}

        # save file
        fpath = self.resolve_upload_path(name)
        if not fpath:
            return {"err": "params.filename", "msg": _("文件名不合法")}
        upload_dir = os.path.realpath(CONF["upload_path"])
        fpath = os.path.realpath(fpath)
        if not fpath.startswith(upload_dir + os.sep):
            return {"err": "params.filename", "msg": _("文件名不合法")}
        with self._upload_staging_path(fpath, fmt) as staged_path:
            with open(staged_path, "wb") as f:
                f.write(data)
            logging.debug("save upload file into [%s]", staged_path)

            return await self.import_uploaded_book(staged_path, fmt, target_book=target_book)


class BookUploadChunk(BookUploadBase):
    """接收单个上传分片，落盘为临时分片文件"""

    @js
    def post(self):
        if not CONF.get("UPLOAD_CHUNK_ENABLED", True):
            return {"err": "params.chunk_disabled", "msg": _("分片上传功能已禁用")}

        err = self.check_upload_permission()
        if err:
            return err
        err = self.resolve_upload_target()[1]
        if err:
            return err

        self.cleanup_stale_chunk_dirs()

        upload_id = self.get_argument("upload_id", "")
        try:
            chunk_index = int(self.get_argument("chunk_index", ""))
            total_chunks = int(self.get_argument("total_chunks", ""))
        except ValueError:
            return {"err": "params.chunk", "msg": _("分片参数不合法")}

        max_chunks = int(CONF.get("MAX_CHUNK_COUNT", 4096))
        if total_chunks <= 0 or total_chunks > max_chunks or not (0 <= chunk_index < total_chunks):
            return {"err": "params.chunk", "msg": _("分片参数不合法")}

        chunk_dir = self.get_chunk_dir(upload_id)
        if not chunk_dir:
            return {"err": "params.upload_id", "msg": _("上传ID不合法")}

        files = self.request.files.get("chunk")
        if not files:
            return {"err": "params.chunk", "msg": _("缺少分片数据")}
        data = files[0]["body"]

        # 单分片大小上限直接使用管理员在面板配置的值，不再叠加隐藏硬上限，
        # 以免把合法分片错误拒绝（管理员已自行权衡反代单请求体积限制）
        max_chunk_size = utils.parse_size_safe(CONF.get("UPLOAD_CHUNK_SIZE", "4MB"), "4MB")
        if len(data) > max_chunk_size:
            return {"err": "params.chunk", "msg": _("分片过大")}

        os.makedirs(chunk_dir, exist_ok=True)

        max_total_size = utils.parse_size_safe(CONF.get("MAX_UPLOAD_SIZE", "100MB"), "100MB")
        existing_size = sum(os.path.getsize(os.path.join(chunk_dir, f)) for f in os.listdir(chunk_dir) if f.endswith(".part"))
        # 客户端重试已写入的分片索引时（如响应丢失后重发），下方会以 "wb" 覆盖同一
        # <index>.part 文件，因此需先减去该旧分片已占大小，避免接近上限时重试被重复
        # 计入、误判超限并清空整个分片目录
        current_part = os.path.join(chunk_dir, "%d.part" % chunk_index)
        if os.path.isfile(current_part):
            existing_size -= os.path.getsize(current_part)
        if existing_size + len(data) > max_total_size:
            shutil.rmtree(chunk_dir, ignore_errors=True)
            return {"err": "params.chunk", "msg": _("文件总大小超出限制")}

        chunk_path = self.get_chunk_part_path(chunk_dir, chunk_index)
        if not chunk_path:
            return {"err": "params.chunk", "msg": _("分片参数不合法")}
        with open(chunk_path, "wb") as f:
            f.write(data)

        return {"err": "ok"}


class BookUploadComplete(BookUploadBase):
    """合并所有分片为完整文件，并复用普通上传的入库逻辑"""

    @js
    async def post(self):
        if not CONF.get("UPLOAD_CHUNK_ENABLED", True):
            return {"err": "params.chunk_disabled", "msg": _("分片上传功能已禁用")}

        err = self.check_upload_permission()
        if err:
            return err
        target_book, err = self.resolve_upload_target()
        if err:
            return err

        upload_id = self.get_argument("upload_id", "")
        name = self.get_argument("filename", "")
        try:
            total_chunks = int(self.get_argument("total_chunks", ""))
        except ValueError:
            return {"err": "params.chunk", "msg": _("分片参数不合法")}
        max_chunks = int(CONF.get("MAX_CHUNK_COUNT", 4096))
        if total_chunks <= 0 or total_chunks > max_chunks:
            return {"err": "params.chunk", "msg": _("分片参数不合法")}

        name = urllib.parse.unquote(decode_filename(name))
        name = os.path.basename(name)
        if (
            not name
            or name in (".", "..")
            or "\x00" in name
            or os.path.sep in name
            or (os.path.altsep and os.path.altsep in name)
        ):
            return {"err": "params.filename", "msg": _("文件名不合法")}
        fmt = os.path.splitext(name)[1]
        fmt = fmt[1:] if fmt else None
        if not fmt:
            return {"err": "params.filename", "msg": _("文件名不合法")}
        fmt = fmt.lower()

        from webserver.handlers.scan import SCAN_EXT

        if fmt not in SCAN_EXT:
            return {"err": "params.format", "msg": _("不支持的文件格式: %s") % fmt}

        chunk_dir = self.get_chunk_dir(upload_id)
        if not chunk_dir or not os.path.isdir(chunk_dir):
            return {"err": "params.upload_id", "msg": _("找不到上传分片，请重新上传")}

        chunk_paths = [self.get_chunk_part_path(chunk_dir, i) for i in range(total_chunks)]
        for p in chunk_paths:
            if not p or not os.path.isfile(p):
                return {"err": "params.chunk", "msg": _("分片缺失，请重新上传")}

        # 并发上传时单个/chunk请求校验的existing_size可能都在彼此完成前通过，
        # 这里合并前基于磁盘上实际分片大小重新求和，防止绕过总大小限制
        max_total_size = utils.parse_size_safe(CONF.get("MAX_UPLOAD_SIZE", "100MB"), "100MB")
        total_size = sum(os.path.getsize(p) for p in chunk_paths)
        if total_size > max_total_size:
            shutil.rmtree(chunk_dir, ignore_errors=True)
            return {"err": "params.chunk", "msg": _("文件总大小超出限制")}

        fpath = self.resolve_upload_path(name)
        if not fpath:
            shutil.rmtree(chunk_dir, ignore_errors=True)
            return {"err": "params.filename", "msg": _("文件名不合法")}

        # ponytail: CodeQL 无法跨方法边界追踪净化器，此处内联 realpath+startswith 守卫
        upload_dir = os.path.realpath(CONF["upload_path"])
        fpath = os.path.realpath(fpath)
        if not fpath.startswith(upload_dir + os.sep):
            shutil.rmtree(chunk_dir, ignore_errors=True)
            return {"err": "params.filename", "msg": _("文件名不合法")}

        with self._upload_staging_path(fpath, fmt) as staged_path:
            try:
                with open(staged_path, "wb") as out:
                    for p in chunk_paths:
                        with open(p, "rb") as part:
                            shutil.copyfileobj(part, out, length=1024 * 1024)
            except OSError:
                self._remove_rejected_upload(staged_path)
                raise

            # 合并成功后才清理分片目录；若合并过程中出现非预期异常（如磁盘写满），
            # 分片会保留在磁盘上以便用户重新调用/complete重试，而不是被静默丢弃
            shutil.rmtree(chunk_dir, ignore_errors=True)

            logging.debug("save chunked upload file into [%s]", staged_path)
            return await self.import_uploaded_book(staged_path, fmt, target_book=target_book)


@functools.lru_cache(maxsize=1)
def candle_reader_version():
    """阅读器静态资源的缓存版本号：取打包产物内容的摘要，换了产物就换版本，避免浏览器沿用旧阅读器。"""
    candidates = [
        os.path.join(CONF.get("static_path") or "", "static/candle-reader/candle-reader.es.js"),
        os.path.join(os.path.dirname(__file__), "../../app/public/static/candle-reader/candle-reader.es.js"),
    ]
    for path in candidates:
        try:
            with open(path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()[:12]
        except OSError:
            continue
    return "dev"


READER_CSP = (
    "default-src 'self'{static_host}; "
    "script-src 'self' 'nonce-{nonce}' blob:{static_host}; "
    "style-src 'self' 'unsafe-inline' blob: https://fonts.googleapis.com{static_host}; "
    "font-src 'self' data: blob: https://fonts.gstatic.com{static_host}; "
    "img-src 'self' data: blob: https: http:{static_host}; "
    "media-src 'self' data: blob:{static_host}; "
    "connect-src 'self' https://fonts.gstatic.com{static_host}; "
    "frame-src 'self' blob: data:; "
    "worker-src 'self' blob:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'self'"
)
READER_CSP_TEMPLATES = {"book/creader.html", "book/readium.html", "book/epubjs.html"}
READEST_ERROR_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
)


def _reader_static_host_source(handler):
    host = str(CONF.get("static_host") or "").strip().rstrip("/")
    if not host:
        return ""
    if "://" not in host:
        cdn_url = str(getattr(handler, "cdn_url", "") or "").rstrip("/")
        if cdn_url.startswith(("http://", "https://")):
            host = cdn_url
        else:
            protocol = getattr(getattr(handler, "request", None), "protocol", None) or "http"
            host = "%s://%s" % (protocol, host)
    return " " + host


class BookRead(BaseHandler):
    def _reader_user_json(self):
        """阅读页的当前读者，交给阅读器的 user 回调；游客为 null。转义 < 防止提前结束脚本。"""
        user = self.current_user
        if not user:
            return "null"
        data = {
            "id": user.id,
            "nickname": str(getattr(user, "name", "") or getattr(user, "username", "") or ""),
            "avatar": str(getattr(user, "avatar", "") or ""),
        }
        return json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")

    def render_epub(self, book, is_ready, audiobook_edition=None, viewer=None):
        template = "book/" + (viewer or CONF["EPUB_VIEWER"])
        csp_nonce = os.urandom(16).hex()
        if template in READER_CSP_TEMPLATES:
            self.set_header(
                "Content-Security-Policy",
                READER_CSP.format(nonce=csp_nonce, static_host=_reader_static_host_source(self)),
            )
        return self.html_page(
            template,
            {
                "book": book,
                "epub_dir": "/get/extract/%s" % book["id"],
                "is_ready": is_ready,
                "CANDLE_READER_SERVER": CONF["CANDLE_READER_SERVER"],
                "CANDLE_READER_VERSION": candle_reader_version(),
                "reader_user_json": self._reader_user_json(),
                "audiobook_edition_id": audiobook_edition.id if audiobook_edition else None,
                "csp_nonce": csp_nonce,
            },
        )

    def render_readest(self, book):
        book_id = book["id"]
        revision = reader_resource_revision(book["fmt_epub"])
        launch_params = {
            "file": public_url(readest_resource_url(book_id, revision)),
            "moke": "1",
            "mokeBookId": str(book_id),
            "mokeReturnTo": "/library",
            "mokeKOSync": "1" if self.current_user else "0",
        }
        ui_language = self.get_cookie("i18n_redirected", "")
        if ui_language in UI_LANGUAGES:
            launch_params["mokeSystemLanguage"] = ui_language
        launch = urllib.parse.urlencode(launch_params)
        launch_tag = '<meta name="talebook-reader-launch" content="%s">' % html.escape(launch, quote=True)
        page = readest_export_html().replace("<head>", "<head>" + launch_tag, 1)
        # The host URL is outside Next.js's /readest base path. Its launch data
        # is already complete, so Next's static-export query rewrite must not
        # run on this document (e.g. when ?reader=readest is present).
        page = page.replace('"nextExport":true,"autoExport":true', '"autoExport":true', 1)
        if BASE_PATH:
            page = page.replace('"/readest/', f'"{BASE_PATH}/readest/')
            page = page.replace('"assetPrefix":"/readest"', f'"assetPrefix":"{BASE_PATH}/readest"', 1)
        self.set_header("Content-Type", "text/html; charset=UTF-8")
        self.set_header("Cache-Control", "private, no-store")
        self.set_header("Cross-Origin-Opener-Policy", "same-origin")
        self.set_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self' data:; "
            "img-src 'self' blob: data:; style-src 'self' 'unsafe-inline' blob:; font-src 'self' data:; "
            "object-src 'none'; frame-src blob:; worker-src 'self' blob:; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'self'",
        )
        self.finish(page)

    def get(self, id):
        guest_like = not self.current_user or demo_mode.is_demo_restricted(CONF, self.current_user)
        if not require_online_read_permission(self, book_id=id, reader_page=True):
            return

        book = self.get_book_or_404(id)
        if not require_book_captcha(self, id, "read", redirect=True):
            return
        book_id = book["id"]
        readable_formats = [fmt for fmt in ("epub", "pdf", "txt", "mobi", "azw", "azw3") if book.get("fmt_%s" % fmt)]
        if not readable_formats:
            if book.get("media_type") == "comic":
                reason = _("当前漫画格式暂不支持在线阅读，请下载后使用本地漫画阅读器")
            else:
                reason = _("抱歉，在线阅读器暂不支持该格式的书籍")
            raise web.HTTPError(415, reason=reason)

        audiobook_edition = (
            self.session.query(AudiobookEdition)
            .filter(AudiobookEdition.book_id == book_id, AudiobookEdition.status == "published")
            .order_by(AudiobookEdition.published_at.desc(), AudiobookEdition.id.desc())
            .first()
        )
        self.user_history("read_history", book)
        self.count_increase(book_id, count_download=1)

        requested_reader = self.get_argument("reader", "")
        use_readest = requested_reader == "readest" or (not requested_reader and CONF["EPUB_VIEWER"] == "readest")

        if book.get("fmt_epub"):
            if use_readest:
                return self.render_readest(book)
            if requested_reader == "candle":
                return self.render_epub(
                    book,
                    is_ready=True,
                    audiobook_edition=audiobook_edition,
                    viewer="creader.html",
                )
            return self.render_epub(book, is_ready=True, audiobook_edition=audiobook_edition)

        if "fmt_pdf" in book:
            # PDF类书籍需要检查下载权限。
            if guest_like:
                if not CONF["ALLOW_GUEST_DOWNLOAD"] and not BookAccessService.share_read_granted(self, book_id):
                    return self.redirect_to_login()
            elif not self.current_user.can_save():
                raise web.HTTPError(403, reason=_("无权在线阅读PDF类书籍"))

            pdf_url = urllib.parse.quote_plus(self.api_url + "/api/book/%(id)d.PDF?inline=1" % book)
            pdf_reader_url = CONF["PDF_VIEWER"] % {"pdf_url": pdf_url}
            return self.redirect(pdf_reader_url)

        if "fmt_txt" in book:
            # Readest 是 EPUB 阅读器选项，TXT 始终使用专用阅读器。
            txt_reader_url = f"/book/{book_id}/readtxt"
            return self.redirect(txt_reader_url)

        if use_readest and ConvertService().is_book_converting(book):
            self.set_status(409)
            self.set_header("Content-Security-Policy", READEST_ERROR_CSP)
            return self.html_page(
                "book/readest_error.html",
                {
                    "book": book,
                    "error": "reader.conversion_pending",
                    "message": _("本书正在转换为 EPUB，请稍后重试"),
                },
            )

        # 其他格式，转换为EPUB进行在线阅读
        for fmt in ["mobi", "azw", "azw3"]:
            fpath = book.get("fmt_%s" % fmt, None)
            if not fpath:
                continue

            ConvertService().convert_and_save(self.user_id(), book, fpath, "epub")
            return self.render_epub(
                book,
                is_ready=False,
                audiobook_edition=audiobook_edition,
                viewer="creader.html" if use_readest else None,
            )
        raise web.HTTPError(404, reason=_("抱歉，在线阅读器暂不支持该格式的书籍"))


class BookReaderBootstrap(BaseHandler):
    @js
    def get(self, id):
        if self.get_argument("engine", "") != "readest":
            self.set_status(400)
            return {"err": "reader.engine_unsupported"}
        if not require_online_read_permission(self, structured=True, book_id=id):
            return
        book = self.get_book(id, raise_exception=False)
        if not book:
            self.set_status(404)
            return {"err": "book.not_found"}
        if not require_book_captcha(self, id, "read"):
            return
        fpath = book.get("fmt_epub")
        if not fpath:
            if ConvertService().is_book_converting(book):
                self.set_status(409)
                return {"err": "reader.conversion_pending"}
            self.set_status(404)
            return {"err": "reader.format_unsupported"}
        revision = reader_resource_revision(fpath)
        bootstrap = {
            "err": "ok",
            "msg": "",
            "schema": "talebook.reader.bootstrap.v1",
            "engine": "readest",
            "book": {
                "id": book["id"],
                "title": book["title"],
                "format": "epub",
                "revision": revision,
            },
            "resource": {
                "kind": "authorized-epub-url",
                "url": readest_resource_url(book["id"], revision),
                "mime": "application/epub+zip",
                "range": True,
            },
            "navigation": {
                "back": "/book/%d" % book["id"],
                "fallback": "/read/%d?reader=candle" % book["id"],
            },
            "capabilities": {
                "readerCore": True,
                "navigation": True,
                "tableOfContents": True,
                "textSearch": True,
                "localPosition": True,
                "localSettings": True,
                "layoutSettings": True,
                "appearanceSettings": True,
                "languageSettings": True,
                "customFonts": False,
                "backgroundImages": False,
                "annotations": False,
                "serverProgress": False,
                "pdf": False,
                "dictionaries": False,
                "translation": False,
                "tts": False,
                "library": False,
                "account": False,
                "auth": False,
                "cloud": False,
                "sync": False,
                "kosync": bool(self.current_user),
                "payment": False,
                "upgrade": False,
                "updater": False,
                "send": False,
                "rss": False,
                "opds": False,
                "integrations": False,
                "telemetry": False,
                "aiAssistant": False,
                "reedy": False,
                "readestGateway": False,
                "tauri": False,
            },
        }
        self.set_header("Cache-Control", "private, no-store")
        self.finish(bootstrap)


class BookReaderResource(BaseHandler, web.StaticFileHandler):
    """Stream an EPUB using online-reading, rather than download, permission."""

    def initialize(self):
        web.StaticFileHandler.initialize(self, path="/")
        BaseHandler.initialize(self)

    def prepare(self):
        BaseHandler.prepare(self)
        match = re.search(r"/read/resource/([0-9]+)\.epub", self.request.path, re.IGNORECASE)
        book_id = match.group(1) if match else None
        if not require_online_read_permission(self, book_id=book_id):
            return

    def parse_url_path(self, url_path):
        match = re.fullmatch(r"([0-9]+)\.epub", url_path, re.IGNORECASE)
        if not match:
            raise web.HTTPError(404)
        book = self.get_book_or_404(match.group(1))
        if not require_book_captcha(self, book["id"], "read"):
            raise web.Finish()
        fpath = book.get("fmt_epub")
        if not fpath:
            raise web.HTTPError(404, reason=_("EPUB 格式不存在"))
        expected_revision = self.get_argument("revision", "")
        if expected_revision and expected_revision != reader_resource_revision(fpath):
            raise web.HTTPError(409, reason=_("EPUB 资源已更新，请重新加载"))
        return fpath

    def set_extra_headers(self, path):
        self.set_header("Content-Type", "application/epub+zip")
        self.set_header("Content-Disposition", 'inline; filename="book.epub"')
        self.set_header("Cache-Control", "private, no-store")
        self.set_header("X-Content-Type-Options", "nosniff")


class TxtRead(BaseHandler):
    @js
    def get(self):
        bid = self.get_argument("id", "")
        book = self.get_book(bid)
        if not require_online_read_permission(self, structured=True, book_id=bid):
            return
        if not require_book_captcha(self, bid, "read"):
            return
        try:
            start = int(self.get_argument("start", "0"))
            end = int(self.get_argument("end", "-1"))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        if start < 0 or end < -1 or (end != -1 and end < start):
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        logging.info(book)
        fpath = book.get("fmt_txt", None)
        if not fpath:
            return {"err": "format error", "msg": "非txt书籍"}
        with open(fpath, mode="rb") as file:
            file_size = os.fstat(file.fileno()).st_size
            if start >= file_size:
                return {"err": "format error", "msg": "空文件"}
            # 移动文件指针到起始位置
            file.seek(start)
            if end == -1:
                content = file.read()
            else:
                # 读取从起始位置到结束位置的内容
                content = file.read(min(end, file_size) - start)
        if not content:
            return {"err": "format error", "msg": "空文件"}
        encode = get_content_encoding(content)
        # 返回纯文本（保留换行），由前端以文本节点渲染，避免原始内容进入 HTML 解析。
        content = content.decode(encoding=encode, errors="ignore").replace("\r", "")
        return {"err": "ok", "content": content}


class BookTxtInit(BaseHandler):
    @js
    def get(self):
        bid = self.get_argument("id", "")
        test_ready = self.get_argument("test", "")
        book = self.get_book(bid)
        if not require_online_read_permission(self, structured=True, book_id=bid):
            return
        if not require_book_captcha(self, bid, "read"):
            return
        fpath = book.get("fmt_txt", None)
        if not fpath:
            return {"err": "format error", "msg": "非txt书籍"}
        # 解压后的目录
        fdir = os.path.join(CONF["extract_path"], str(book["id"]))
        # txt 解析出的目录文件
        content_path = fdir + "/content.json"
        is_ready = os.path.isfile(content_path)
        if is_ready:
            with open(content_path, "r", encoding="utf8") as f:
                meta = json.loads(f.read())
            return {
                "err": "ok",
                "msg": "已解析",
                "data": {
                    "content": meta["toc"],
                    "encoding": meta["encoding"],
                    "name": book["title"],
                },
            }
        if test_ready != "0":
            return {"err": "ok", "msg": "未解析完成"}

        # 仅估计当前文件的解析耗时，不包含排队时间，也不是轮询截止时间
        wait = min(120, max(30, os.path.getsize(fpath) / (1024 * 1024) * 15))
        extract_service = ExtractService()
        # 入队前计算排在当前任务前面的数量
        queue = extract_service.get_queue("parse_txt_content")
        que_len = queue.qsize() if queue is not None else 0
        extract_service.parse_txt_content(bid, fpath)
        return {
            "err": "ok",
            "msg": "已加入队列",
            "data": {
                "wait": wait,
                "name": book["title"],
                "que": que_len,
            },
        }


def _check_push_permission(handler, permission_msg, inactive_msg):
    """校验推送权限。

    未登录访客是否允许推送仅由 ALLOW_GUEST_PUSH 控制；已登录用户无论开关取值如何，
    都必须通过 push 能力权限与账号激活状态校验。
    """
    user = handler.current_user
    if not user:
        if not CONF["ALLOW_GUEST_PUSH"]:
            return {"err": "user.need_login", "msg": _("请先登录")}
        return None
    if not user.can_push():
        return {"err": "permission", "msg": permission_msg}
    if not user.is_active():
        return {"err": "permission", "msg": inactive_msg}
    return None


class BookSendToDevice(BaseHandler):
    @js
    def post(self, bid):
        """发送书籍到指定设备"""
        book_id = int(bid)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "book.not_found", "msg": _("书籍已不存在")}
        if getattr(self, "inactive_user", None) is not None:
            return {"err": "user.activation_required", "msg": _("账号尚未激活")}

        # 检查用户权限
        error = _check_push_permission(
            self,
            _("无权操作"),
            _("无权操作，请先激活账号。"),
        )
        if error:
            return error

        # 解析请求参数
        try:
            data = tornado.escape.json_decode(self.request.body)
            if not isinstance(data, dict):
                return {"err": "params.invalid", "msg": _("请求参数格式错误")}
            device_type = data.get("device_type", "").lower()
            device_url = data.get("device_url", "")
            mailbox = data.get("mailbox", "")
            mailboxes = data.get("mailboxes")
        except Exception:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}

        if not device_type:
            return {"err": "params.missing", "msg": _("设备类型和设备地址不能为空")}

        kindle_batch = device_type == "kindle" and "mailboxes" in data
        kindle_targets = []
        # Kindle 设备使用邮箱地址：在触达插件运行时前完成类型/格式/长度校验，
        # 与 /mailto 保持一致，避免非法地址进入 PluginRuntime/MailService。
        if device_type == "kindle":
            if kindle_batch:
                if not isinstance(mailboxes, list):
                    return {"err": "params.invalid", "msg": _("请求参数格式错误")}
                if not mailboxes:
                    return {"err": "params.missing", "msg": _("Kindle设备需要提供邮箱地址")}
                if len(mailboxes) > MAX_KINDLE_PUSH_TARGETS:
                    return {
                        "err": "params.too_many",
                        "msg": _("一次最多推送%(max)d个Kindle邮箱") % {"max": MAX_KINDLE_PUSH_TARGETS},
                    }
                if any(not isinstance(item, str) for item in mailboxes):
                    return {"err": "params.invalid", "msg": _("请求参数格式错误")}
                seen = set()
                for item in mailboxes:
                    target = item.strip()
                    key = target.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    kindle_targets.append(target)
            else:
                if mailbox is None or (isinstance(mailbox, str) and not mailbox.strip()):
                    return {"err": "params.missing", "msg": _("Kindle设备需要提供邮箱地址")}
                if not isinstance(mailbox, str):
                    return {"err": "params.invalid", "msg": _("请求参数格式错误")}
                mailbox = mailbox.strip()
                if not _is_valid_email_address(mailbox):
                    return {"err": "email.invalid", "msg": _("邮箱地址格式不正确")}
                kindle_targets = [mailbox]

        try:
            PluginRuntime(self.session, CONF).provider_for(
                PUSH_CAPABILITY,
                {"device_type": device_type},
            )
        except PluginRuntimeError:
            return {"err": "device.unsupported", "msg": _("不支持的设备类型: %s") % device_type}

        if device_type == "kindle":
            # Kindle设备通过邮件发送
            if kindle_batch:
                return self._send_to_kindle_many(book, book_id, kindle_targets)
            return self._send_to_kindle(book, book_id, mailbox)
        else:
            # 地址可省略：回落到该用户上次保存在插件连接里的设备地址。
            device_url = device_url or self._saved_device_url(device_type)
            if not device_url:
                return {"err": "params.missing", "msg": _("设备类型和设备地址不能为空")}
            # 先做一次不需要 DNS 的语法/网段预检：明显非法的地址直接拒绝，
            # 不写进用户连接，也不交给插件运行时。主机名解析在插件内部完成。
            try:
                normalize_device_url(device_url)
            except DeviceAddressBlocked:
                return {"err": "device.address_blocked", "msg": _("设备地址不可用，请填写局域网内可访问的设备地址")}

            return self._send_to_other_device(book, book_id, device_type, device_url)

    def _send_to_kindle(self, book, book_id, mail_to):
        """通过邮件发送书籍到Kindle设备（兼容原有单目标调用）。"""
        results = self._send_kindle_targets(book, book_id, [mail_to])
        result = results[0]
        if result["status"] == "failed":
            return {"err": result["err"], "msg": result["msg"], "results": results}
        return {"err": "ok", "msg": result["msg"], "results": results}

    def _send_to_kindle_many(self, book, book_id, targets):
        """批量推送 Kindle 邮箱：逐目标校验与发送，返回每个目标的结果。"""
        results = self._send_kindle_targets(book, book_id, targets)
        succeeded = [item for item in results if item["status"] != "failed"]
        failed = [item for item in results if item["status"] == "failed"]
        if not failed:
            return {
                "err": "ok",
                "msg": _("服务器已开始向%(count)d个Kindle邮箱推送") % {"count": len(succeeded)},
                "results": results,
            }
        if succeeded:
            return {
                "err": "partial",
                "msg": _("已向%(success)d个邮箱开始推送，%(failed)d个失败")
                % {"success": len(succeeded), "failed": len(failed)},
                "results": results,
            }
        codes = {item["err"] for item in failed}
        if len(codes) == 1:
            err = failed[0]["err"]
            msg = failed[0]["msg"]
        else:
            err = "push.failed"
            msg = _("所有目标推送失败")
        return {"err": err, "msg": msg, "results": results}

    def _send_kindle_targets(self, book, book_id, targets):
        """按目标逐个调用 Kindle 插件；部分失败不回滚已排队的目标。"""
        # 推送历史与下载/推送计数按一次请求记一次，不随目标数量重复累加。
        if any(_is_valid_email_address(target) for target in targets):
            record_book_push(self.session, CONF, self.current_user, self.cache, book, count_download=1)
        runtime = PluginRuntime(self.session, CONF)
        platform = {"book": book, "user_id": self.user_id(), "site_url": self.site_url}
        return [self._send_kindle_target(book, book_id, target, runtime, platform) for target in targets]

    def _send_kindle_target(self, book, book_id, mail_to, runtime, platform):
        """向单个 Kindle 邮箱投递，并返回统一的逐目标结果。"""
        if not mail_to:
            return {
                "target": mail_to,
                "status": "failed",
                "err": "params.missing",
                "msg": _("Kindle设备需要提供邮箱地址"),
            }
        if not _is_valid_email_address(mail_to):
            return {
                "target": mail_to,
                "status": "failed",
                "err": "email.invalid",
                "msg": _("邮箱地址格式不正确"),
            }
        try:
            if not self.user_id():
                result = runtime.guest_sync(
                    PUSH_CAPABILITY,
                    {"device_type": "kindle"},
                    "push",
                    {},
                    mail_to,
                    timeout=CONF.get("PUSH_TIMEOUT", 60),
                    context_overrides={"platform": platform},
                )
            else:
                connection = runtime.user_connection_for(
                    PUSH_CAPABILITY,
                    self.user_id(),
                    selector={"device_type": "kindle"},
                )
                result = runtime.sync(
                    connection,
                    "push",
                    {},
                    mail_to,
                    timeout=CONF.get("PUSH_TIMEOUT", 60),
                    context_overrides={"platform": platform},
                    required_scopes=("books.read", "network.write"),
                    requested_by=self.user_id(),
                    audit_data={"book_id": book_id, "device_type": "kindle"},
                )
        except PluginRuntimeError as exc:
            return {"target": mail_to, "status": "failed", "err": "upload.error", "msg": str(exc)}
        except Exception as exc:  # noqa: BLE001 - 单个目标异常不能中断其余目标
            logging.error("[SEND_TO_KINDLE] target failed: %s: %s", mail_to, exc)
            return {
                "target": mail_to,
                "status": "failed",
                "err": "upload.error",
                "msg": _("发送过程出错，请查看日志获取详细信息"),
            }

        if not result.get("success"):
            return {
                "target": mail_to,
                "status": "failed",
                "err": "format.not_supported",
                "msg": _("书籍没有Kindle支持的格式!"),
            }

        self.add_msg(
            "success",
            _("服务器正在推送《%(title)s》到%(email)s") % {"title": book["title"], "email": mail_to},
        )
        if result.get("converting"):
            return {
                "target": mail_to,
                "status": "converting",
                "err": "ok",
                "msg": _("服务器正在转换格式，稍后将自动推送。您可关闭此窗口，继续浏览其他书籍。"),
                "queued": True,
                "converting": True,
            }
        return {
            "target": mail_to,
            "status": "queued",
            "err": "ok",
            "msg": _("服务器后台正在推送。您可关闭此窗口，继续浏览其他书籍。"),
            "queued": True,
            "converting": False,
        }

    def _saved_device_url(self, device_type):
        """取当前用户在该设备插件连接里保存过的地址。"""
        if not self.user_id():
            # 游客没有个人连接，且不能读取任何实例级/其他用户保存的局域网地址。
            return ""
        runtime = PluginRuntime(self.session, CONF)
        try:
            return str(
                runtime.user_connection_config(
                    PUSH_CAPABILITY,
                    self.user_id(),
                    "device_url",
                    selector={"device_type": device_type},
                )
                or ""
            )
        except PluginRuntimeError:
            return ""

    def _send_to_other_device(self, book, book_id, device_type, device_url):
        """通过WiFi上传发送书籍到其他设备"""

        # 查找合适的文件格式（优先级：epub > azw3 > pdf > txt）
        file_path = None
        file_format = None
        format_priority = ["epub", "azw3", "pdf", "txt"]
        for fmt in format_priority:
            fmt_key = "fmt_%s" % fmt
            if fmt_key in book:
                file_path = book[fmt_key]
                file_format = fmt
                break

        if not file_path:
            return {"err": "file.not_found", "msg": _("书籍没有支持的文件格式（epub/azw3/pdf/txt）")}

        if device_type == "koreader" and file_format != "epub":
            return {"err": "format.not_supported", "msg": _("KOReader 设备仅支持推送 EPUB 格式书籍")}

        # 检查文件是否存在
        if not os.path.exists(file_path):
            return {"err": "file.missing", "msg": _("书籍文件不存在: %s") % file_path}

        # 走 typed 插件运行时：按 manifest 的 device_type 声明解析
        # provider，认证用户经个人 connection + runtime.sync 执行。
        try:
            book_name = book.get("title", "")
            if len(book_name) > 120:
                book_name = ""
            if not book_name:
                book_name = None
            else:
                book_name += os.path.splitext(file_path)[-1]

            logging.info(
                "[SEND_TO_DEVICE] sending book %s (%s) to device %s: %s", book_id, file_format, device_type, device_url
            )
            if not self.user_id():
                # ALLOW_GUEST_PUSH 是既有兼容能力。PluginRun.requested_by 非空，
                # 不能伪造用户或把局域网地址保存为共享配置；游客只执行本次推送。
                PluginRuntime(self.session, CONF).guest_sync(
                    PUSH_CAPABILITY,
                    {"device_type": device_type},
                    "push",
                    {"path": file_path, "name": book_name},
                    device_url,
                    timeout=CONF.get("PUSH_TIMEOUT", 60),
                )
            else:
                runtime = PluginRuntime(self.session, CONF)
                connection = runtime.user_connection_for(
                    PUSH_CAPABILITY,
                    self.user_id(),
                    selector={"device_type": device_type},
                    config_updates={"device_url": device_url},
                )
                runtime.sync(
                    connection,
                    "push",
                    {"path": file_path, "name": book_name},
                    device_url,
                    timeout=CONF.get("PUSH_TIMEOUT", 60),
                    required_scopes=("books.read", "network.write"),
                    requested_by=self.user_id(),
                    audit_data={"book_id": book_id, "format": file_format, "device_type": device_type},
                )
            logging.info("[SEND_TO_DEVICE] success: %s -> %s", book_id, device_type)
            return {"err": "ok", "msg": _("书籍发送成功")}
        except UpstreamError as exc:
            message = str(exc)
            logging.warning("[SEND_TO_DEVICE] failed: %s -> %s: %s", book_id, device_type, message)
            if getattr(exc, "code", "") == DeviceAddressBlocked.code:
                return {"err": "device.address_blocked", "msg": _("设备地址不可用，请填写局域网内可访问的设备地址")}
            if exc.error_type == "connection":
                return {"err": "connection.failed", "msg": _("无法连接到设备。请确认IP地址正确，且设备已开启WiFi上传功能")}
            if exc.error_type == "timeout":
                return {"err": "upload.timeout", "msg": _("上传超时。请检查网络连接和设备状态")}
            # 上游状态码/异常细节只写日志，不回显给调用方，避免成为端口与服务探测面。
            return {"err": "upload.error", "msg": _("上传失败，请确认设备地址与设备状态后重试")}
        except PluginRuntimeError as exc:
            logging.warning("[SEND_TO_DEVICE] runtime failed: %s -> %s: %s", book_id, device_type, exc.code)
            if exc.code == "plugin.timeout":
                return {"err": "upload.timeout", "msg": _("上传超时。请检查网络连接和设备状态")}
            if exc.code in {"plugin.provider_unavailable", "plugin.provider_ambiguous"}:
                return {"err": "device.unsupported", "msg": _("不支持的设备类型: %s") % device_type}
            return {"err": "upload.error", "msg": _("发送过程出错，请查看日志获取详细信息")}
        except Exception as e:
            logging.error("[SEND_TO_DEVICE] send failed: %s", e)
            return {"err": "upload.error", "msg": _("发送过程出错，请查看日志获取详细信息")}


class BookSendToMail(BaseHandler):
    @js
    def post(self, bid):
        """发送书籍到指定邮箱"""
        book_id = int(bid)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "book.not_found", "msg": _("书籍已不存在")}
        if getattr(self, "inactive_user", None) is not None:
            return {"err": "user.activation_required", "msg": _("账号尚未激活")}

        error = _check_push_permission(
            self,
            _("无权限进行推送，请联系管理员检查权限"),
            _("无权限进行操作，请先激活账号。"),
        )
        if error:
            return error

        # 解析请求参数
        try:
            data = tornado.escape.json_decode(self.request.body)
            mail_to = data.get("email", "").strip()
        except Exception:
            return {"err": "params.invalid", "msg": _("没有指定邮箱地址")}

        if not mail_to:
            return {"err": "params.missing", "msg": _("邮箱地址不能为空")}

        # 验证邮箱地址格式
        if not _is_valid_email_address(mail_to):
            return {"err": "email.invalid", "msg": _("邮箱地址格式不正确")}

        # 按优先级查找可用格式: EPUB > AZW3 > PDF > MOBI > TXT
        format_priority = ["epub", "azw3", "pdf", "mobi", "txt"]
        file_path = None
        file_format = None

        for fmt in format_priority:
            fmt_key = "fmt_%s" % fmt
            if fmt_key in book:
                file_path = book[fmt_key]
                file_format = fmt
                break

        if not file_path:
            return {"err": "format.not_found", "msg": _("书籍没有支持的文件格式（EPUB/AZW3/PDF/MOBI/TXT）")}

        # 检查文件是否存在
        if not os.path.exists(file_path):
            return {"err": "file.missing", "msg": _("书籍文件不存在")}

        # 检查文件大小（50MB = 52428800 bytes）
        file_size = os.path.getsize(file_path)
        max_size = 50 * 1024 * 1024  # 50MB
        if file_size > max_size:
            size_mb = file_size / (1024 * 1024)
            return {"err": "file.too_large", "msg": _("附件过大（%.1fMB），邮件附件大小不能超过50MB") % size_mb}

        # 记录推送历史和增加统计
        record_book_push(self.session, CONF, self.current_user, self.cache, book, count_download=1)
        logging.info("[SEND_TO_MAIL] sending book %s (%s, %s bytes) to %s", book_id, file_format, file_size, mail_to)
        MailService().send_book(self.user_id(), self.site_url, book, mail_to, file_format, file_path)

        self.add_msg(
            "success",
            _("已开始推送《%(title)s》到%(email)s") % {"title": book["title"], "email": mail_to},
        )

        return {"err": "ok", "msg": _("后台正在推送，稍后可以刷新页面，在通知消息中查看结果。")}


class BookSetScope(BaseHandler):
    @js
    @auth
    def post(self, bid):
        book = self.get_book(int(bid))
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        bid = book["id"]
        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(bid, self.user_id())):
            return {"err": "permission", "msg": _("无权操作")}

        succeed = False
        try:
            item = self.session.query(Item).filter(Item.book_id == bid).first()
            if item:
                item.scope = "public" if item.scope == "private" else "private"
            else:
                item = Item()
                item.book_id = bid
                item.collector_id = self.user_id()
                item.scope = "private"
                try:
                    item.create_time = self.cache.field_for("timestamp", bid)
                except Exception:
                    item.create_time = datetime.datetime.now()
                self.session.add(item)
            self.session.commit()
            succeed = True
        except Exception as e:
            self.session.rollback()
            logging.error("set book %d scope failed: %s" % (bid, e))

        if succeed:
            return {"err": "ok", "msg": _("更新成功")}
        else:
            return {"err": "db.update.failed", "msg": _("更新失败，请稍后再试")}


class BookSetMediaType(BaseHandler):
    @js
    @auth
    def post(self, bid):
        book = self.get_book(int(bid), raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        book_id = book["id"]
        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(book_id, self.user_id())):
            return {"err": "permission", "msg": _("无权操作")}

        try:
            data = tornado.escape.json_decode(self.request.body)
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        media_type = data.get("media_type") if isinstance(data, dict) else None
        if media_type not in (MEDIA_TYPE_COMIC, MEDIA_TYPE_EBOOK):
            return {"err": "params.media_type", "msg": _("媒体类型只能设置为漫画或电子书")}
        if not has_mixed_media_formats(book.get("available_formats", [])):
            return {
                "err": "media_type.not_mixed",
                "msg": _("只有同时包含电子书和漫画格式的书籍才需要手动设置媒体类型"),
            }

        try:
            item = self.session.query(Item).filter(Item.book_id == book_id).first()
            if not item:
                item = Item()
                item.book_id = book_id
                item.collector_id = self.user_id()
                try:
                    item.create_time = self.cache.field_for("timestamp", book_id)
                except Exception:
                    item.create_time = datetime.datetime.now()
                self.session.add(item)
            item.media_type = media_type
            item.media_type_locked = True
            self.session.commit()
        except Exception as err:
            self.session.rollback()
            logging.error("set book %d media type failed: %s", book_id, err)
            return {"err": "db.update.failed", "msg": _("更新失败，请稍后再试")}

        label = _("漫画") if media_type == MEDIA_TYPE_COMIC else _("电子书")
        return {
            "err": "ok",
            "msg": _("已将书籍设置为%s") % label,
            "media_type": media_type,
            "media_type_locked": True,
        }


class BookDeleteFormat(BaseHandler):
    @js
    @auth
    def post(self, bid):
        book = self.get_book(bid, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        bid = book["id"]

        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(bid, self.user_id())):
            return {"err": "permission", "msg": _("无权操作")}

        try:
            data = tornado.escape.json_decode(self.request.body)
            fmt = data.get("format", "").strip().lower()
        except Exception:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}

        if not fmt:
            return {"err": "params.missing", "msg": _("格式参数不能为空")}

        fmt_key = "fmt_%s" % fmt
        if fmt_key not in book:
            return {"err": "format.not_found", "msg": _("书籍不包含 %s 格式") % fmt.upper()}

        available_formats = book.get("available_formats", [])
        if len(available_formats) <= 1:
            return {"err": "last.format", "msg": _("书籍只有一个格式，无法刪除")}

        try:
            remove_formats_preserving_external_files(self.db, self.session, bid, [fmt.upper()])
            self.add_msg("success", _("删除书籍《%s》的%s格式") % (book["title"], fmt))
            return {"err": "ok", "msg": _("删除%s格式成功") % fmt}
        except Exception as e:
            logging.error("删除书籍《%s》的%s格式失败: %s", book["title"], fmt, e)
            return {"err": "fail", "msg": _("删除%s格式失败，请查看日志") % fmt}


class BookSeparate(BaseHandler):
    @js
    @auth
    def post(self, bid):
        from calibre.ebooks.metadata.meta import get_metadata

        book_id = int(bid)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(book_id, self.user_id())):
            return {"err": "permission", "msg": _("无权操作")}

        try:
            data = tornado.escape.json_decode(self.request.body)
            fmt = data.get("format", "").strip().lower()
        except Exception:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}

        if not fmt:
            return {"err": "params.missing", "msg": _("格式参数不能为空")}

        fmt_key = "fmt_%s" % fmt
        if fmt_key not in book:
            return {"err": "format.not_found", "msg": _("书籍不包含 %s 格式") % fmt.upper()}

        original_path = book[fmt_key]
        if not os.path.exists(original_path):
            return {"err": "file.missing", "msg": _("格式文件不存在: %s") % original_path}

        available_formats = book.get("available_formats", [])
        if len(available_formats) <= 1:
            return {"err": "last.format", "msg": _("书籍只有一个格式，无法分离")}

        try:
            filename = os.path.basename(original_path)
            upload_path = os.path.join(CONF["upload_path"], filename)

            if os.path.exists(upload_path):
                timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
                name, ext = os.path.splitext(filename)
                upload_path = os.path.join(CONF["upload_path"], f"{name}_{timestamp}{ext}")

            shutil.copy2(original_path, upload_path)
            logging.info("[SEPARATE] Copied format file from %s to %s", original_path, upload_path)

            failed = False
            with open(upload_path, "rb") as stream:
                mi = get_metadata(stream, stream_type=fmt, use_libprs_metadata=True)
                if mi.title and mi.title == CALIBRE_ERROR_FLAG:
                    logging.error("Failed to get metadata for %s, reason:%s", upload_path, mi.comments)
                    failed = True
                mi.title = utils.super_strip(mi.title)
                if mi.author_sort == "Unknown" and mi.authors and len(mi.authors) > 0:
                    mi.authors = [utils.super_strip(a) for a in mi.authors]
                else:
                    mi.authors = [utils.super_strip(mi.author_sort)]

            if failed:
                return {"err": "book.invalid", "msg": _("此书籍文件无法识别，或者受DRM保护无法处理")}

            if fmt in ["txt", "pdf"]:
                mi.title = filename.replace("." + fmt, "")
                mi.authors = [_("佚名")]

            fpaths = [upload_path]
            new_book_id = self.db.import_book(mi, fpaths)

            if new_book_id is None:
                if os.path.exists(upload_path):
                    os.remove(upload_path)
                return {"err": "book.create.failed", "msg": _("创建新书籍失败")}

            item = Item()
            item.book_id = new_book_id
            item.collector_id = self.user_id()
            self.session.add(item)
            self.session.commit()

            remove_formats_preserving_external_files(self.db, self.session, book_id, [fmt.upper()])

            logging.info("[SEPARATE] Successfully separated format %s from book %d to new book %d", fmt, book_id, new_book_id)
            self.add_msg("success", _("成功将 %s 格式分离为新书籍") % fmt.upper())
            return {
                "err": "ok",
                "msg": _("格式分离成功"),
                "original_book_id": book_id,
                "new_book_id": new_book_id,
            }

        except Exception as e:
            logging.error("[SEPARATE] Failed to separate format %s from book %d: %s", fmt, book_id, e)
            if "upload_path" in locals() and os.path.exists(upload_path):
                try:
                    os.remove(upload_path)
                except Exception:
                    pass
            return {"err": "internal", "msg": _("分离格式时发生错误: %s") % str(e)}


class BookMerge(BaseHandler):
    @js
    @auth
    def post(self):
        try:
            data = tornado.escape.json_decode(self.request.body)
            ids, target_id = data["idlist"], data["target_id"]
        except (TypeError, ValueError, KeyError):
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        if (
            not isinstance(ids, list)
            or len(ids) < 2
            or any(type(book_id) is not int or book_id <= 0 for book_id in ids)
            or len(set(ids)) != len(ids)
            or type(target_id) is not int
            or target_id not in ids
        ):
            return {"err": "params.invalid", "msg": _("请选择至少两本书籍及要保留的条目")}

        user = self.current_user
        if not (user.can_edit() and user.can_delete()):
            return {"err": "permission", "msg": _("无权操作")}

        is_admin = self.is_admin()
        source_ids = [book_id for book_id in ids if book_id != target_id]
        if not self.can_view_book(target_id) or not self.cache.has_id(target_id):
            return {"err": "book.not_found", "msg": _("书籍已不存在")}
        if not (is_admin or self.is_book_owner(target_id, user.id)):
            return {"err": "permission", "msg": _("无权操作")}

        def visibility(item):
            return ("private", item.collector_id) if item and item.scope == "private" else ("public", None)

        try:
            result = retry_merge_cleanup(self.cache, self.session, target_id, source_ids, user.id, is_admin=is_admin)
            if result is None:
                target_visibility = visibility(self.session.get(Item, target_id))
                for book_id in source_ids:
                    if not self.can_view_book(book_id) or not self.cache.has_id(book_id):
                        return {"err": "book.not_found", "msg": _("书籍已不存在")}
                    if not (is_admin or self.is_book_owner(book_id, user.id)):
                        return {"err": "permission", "msg": _("无权操作")}
                    if visibility(self.session.get(Item, book_id)) != target_visibility:
                        return {"err": "scope.conflict", "msg": _("只能合并可见范围和私藏收藏者相同的书籍")}
                if unsupported_merge_book_ids(self.session, ids):
                    return {"err": "book.unsupported", "msg": _("只能合并书库托管的非网络书籍")}

                private = target_visibility[0] == "private"
                result = merge_books(self.cache, self.session, target_id, source_ids, user.id, private=private)
            deleted_ids = [book_id for book_id in source_ids if not self.cache.has_id(book_id)]
            self.db.data.books_deleted(deleted_ids)
            # Legacy get_data_as_dict cache also holds the retained row's formats; refresh it too.
            self.db.data.refresh(clear_caches=False)
        except BookMergeError as error:
            return error.response
        except Exception:
            logging.exception("Could not merge books %s into %s", source_ids, target_id)
            return {"err": "merge.failed", "msg": _("合并书籍失败，请查看日志")}

        return result


class BookSaveMeta(BaseHandler):
    @js
    @auth
    async def post(self, bid):
        book_id = int(bid)
        if not self.current_user.can_edit() or not (self.is_admin() or self.is_book_owner(book_id, self.user_id())):
            return {"err": "user.no_permission", "msg": _("无权限，非管理员或书籍所有者无法操作")}

        fmt = self.get_argument("fmt", None)
        return await self.save_book_meta(book_id, fmt=fmt)


class BookScoped(BaseHandler):
    @js
    @auth
    async def get(self):
        import json

        user_id = self.user_id()
        title = _("私有书籍")
        stream = self.get_argument("stream", None)

        if not self.can_view_books():
            if stream == "1":
                self.set_cors_headers()
                self.set_header("Cache-Control", "max-age=0")
                self.set_header("Content-Type", "application/x-ndjson")
                self.set_header("X-Accel-Buffering", "no")
                self.write(json.dumps({"err": "ok", "title": title, "total": 0}, ensure_ascii=False) + "\n")
                self.finish()
                return None
            return {"err": "ok", "title": title, "total": 0, "books": []}

        db_items = (
            self.session.query(Item)
            .filter(Item.collector_id == user_id, Item.scope == "private")
            .order_by(Item.book_id.desc())
        )

        try:
            start = self.get_argument_start()
            delta = 60
            items = db_items.limit(delta).offset(start).all()
            ids = [item.book_id for item in items]
            total_items = 0

            if len(ids) > 0:
                total_items = self.session.query(Item).filter(Item.collector_id == user_id, Item.scope == "private").count()

            books = self.get_books(ids=ids)
            books.sort(key=lambda x: x["id"], reverse=True)
            books_result = self.attach_reading_states([utils.BookFormatter(self, book).format() for book in books])

            if stream == "1":
                self.set_cors_headers()
                self.set_header("Cache-Control", "max-age=0")
                self.set_header("Content-Type", "application/x-ndjson")
                self.set_header("X-Accel-Buffering", "no")

                meta = {"err": "ok", "title": title, "total": total_items}
                self.write(json.dumps(meta, ensure_ascii=False) + "\n")
                await self.flush()
                logging.info("[STREAM] scopedbooks 元信息已发送 (total=%d)", total_items)

                for book_data in books_result:
                    title_val = book_data.get("title", "?")
                    self.write(json.dumps(book_data, ensure_ascii=False) + "\n")
                    await self.flush()
                    logging.info("[STREAM] scopedbooks 已发送: %s", title_val)

                self.finish()
                return None

            return {"err": "ok", "title": title, "total": total_items, "books": books_result}
        except Exception as e:
            import traceback

            traceback.print_exc()
            logging.error("Failed to get soled books: %s", e)
            return {"err": "internal", "msg": _("获取私有书籍失败")}


class BookFavorite(BaseHandler):
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        user_id = self.user_id()
        data = _parse_json_object_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        valid, favorite_status = _parse_flag(data.get("favorite", False))
        if not valid:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        reading_state = (
            self.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
        )
        if not reading_state:
            reading_state = ReadingState(book_id, user_id)
            self.session.add(reading_state)
        reading_state.set_favorite(favorite_status)
        self.session.commit()
        BookReviewService.invalidate_stats(book_id)
        action = "收藏" if favorite_status else "取消收藏"
        return {"err": "ok", "msg": _("%s成功") % action}

    @js
    @auth
    def get(self, id=None):
        user_id = self.user_id()
        reading_states = (
            self.session.query(ReadingState)
            .filter(ReadingState.reader_id == user_id, ReadingState.favorite == 1)
            .order_by(ReadingState.favorite_date.desc())
            .all()
        )
        book_ids = [state.book_id for state in reading_states]
        books_dict = {book["id"]: book for book in self.get_books(ids=book_ids)}
        state_dict = {state.book_id: state for state in reading_states}
        favorite_books = []
        for book_id in book_ids:
            book = books_dict.get(book_id)
            if not book:
                continue
            book_data = utils.BookFormatter(self, book).format()
            book_data["state"] = utils.ReadingStateFormatter.format_reading_state(state_dict[book_id])
            favorite_books.append(book_data)
        return {"err": "ok", "title": _("我的收藏"), "total": len(favorite_books), "books": favorite_books}


class BookShelf(BaseHandler):
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        user_id = self.user_id()
        data = _parse_json_object_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        valid, shelf_status = _parse_flag(data.get("shelf", False))
        if not valid:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        reading_state = (
            self.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
        )
        if not reading_state:
            reading_state = ReadingState(book_id, user_id)
            self.session.add(reading_state)
        reading_state.set_wants(shelf_status)
        self.session.commit()
        msg = _("加入书架成功") if shelf_status else _("移除书架成功")
        return {"err": "ok", "msg": msg}

    @js
    @auth
    def get(self, id=None):
        user_id = self.user_id()
        reading_states = (
            self.session.query(ReadingState)
            .filter(ReadingState.reader_id == user_id, ReadingState.wants == 1)
            .order_by(ReadingState.wants_date.desc())
            .all()
        )
        book_ids = [state.book_id for state in reading_states]
        books_dict = {book["id"]: book for book in self.get_books(ids=book_ids)}
        state_dict = {state.book_id: state for state in reading_states}
        shelf_books = []
        for book_id in book_ids:
            book = books_dict.get(book_id)
            if not book:
                continue
            book_data = utils.BookFormatter(self, book).format()
            book_data["state"] = utils.ReadingStateFormatter.format_reading_state(state_dict[book_id])
            shelf_books.append(book_data)
        return {"err": "ok", "title": _("我的书架"), "total": len(shelf_books), "books": shelf_books}


class BookReading(BaseHandler):
    @js
    @auth
    def get(self):
        user_id = self.user_id()
        reading_states = (
            self.session.query(ReadingState)
            .filter(ReadingState.reader_id == user_id, ReadingState.read_state == 1)
            .order_by(ReadingState.read_date.desc())
            .all()
        )
        book_ids = [state.book_id for state in reading_states]
        books_dict = {book["id"]: book for book in self.get_books(ids=book_ids)}
        state_dict = {state.book_id: state for state in reading_states}
        reading_books = []
        for book_id in book_ids:
            book = books_dict.get(book_id)
            if not book:
                continue
            book_data = utils.BookFormatter(self, book).format()
            book_data["state"] = utils.ReadingStateFormatter.format_reading_state(state_dict[book_id])
            reading_books.append(book_data)
        return {"err": "ok", "title": _("在读书籍"), "total": len(reading_books), "books": reading_books}


class BookReadDone(BaseHandler):
    @js
    @auth
    def get(self):
        user_id = self.user_id()
        reading_states = (
            self.session.query(ReadingState)
            .filter(ReadingState.reader_id == user_id, ReadingState.read_state == 2)
            .order_by(ReadingState.read_date.desc())
            .all()
        )
        book_ids = [state.book_id for state in reading_states]
        books_dict = {book["id"]: book for book in self.get_books(ids=book_ids)}
        state_dict = {state.book_id: state for state in reading_states}
        read_done_books = []
        for book_id in book_ids:
            book = books_dict.get(book_id)
            if not book:
                continue
            book_data = utils.BookFormatter(self, book).format()
            book_data["state"] = utils.ReadingStateFormatter.format_reading_state(state_dict[book_id])
            read_done_books.append(book_data)
        return {"err": "ok", "title": _("已读完书籍"), "total": len(read_done_books), "books": read_done_books}


class BookReadingState(BaseHandler):
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        user_id = self.user_id()
        data = _parse_json_object_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        read_state = data.get("read_state", 0)
        if type(read_state) is not int or read_state not in (0, 1, 2):
            return {"err": "params.invalid", "msg": _("阅读状态参数错误")}
        online_read = None
        if "online_read" in data and data["online_read"] is not None:
            valid, online_read = _parse_flag(data["online_read"])
            if not valid:
                return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        download = None
        if "download" in data and data["download"] is not None:
            valid, download = _parse_flag(data["download"])
            if not valid:
                return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        reading_state = (
            self.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
        )
        if not reading_state:
            reading_state = ReadingState(book_id, user_id)
            self.session.add(reading_state)
        reading_state.set_read_state(read_state)
        if online_read is not None:
            reading_state.set_online_read(online_read)
        if download is not None:
            reading_state.set_download(download)
        self.session.commit()
        BookReviewService.invalidate_stats(book_id)
        state_names = {0: "未读", 1: "在读", 2: "已读完"}
        return {"err": "ok", "msg": _("阅读状态已设置为：%s") % state_names[read_state]}

    @js
    @auth
    def get(self, id):
        book_id = int(id)
        user_id = self.user_id()
        reading_state = (
            self.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
        )
        return utils.ReadingStateFormatter.format_reading_state_with_api_format(reading_state)


class BookReadingStats(BaseHandler):
    READING_STATS_ID_CHUNK_SIZE = 400

    def _visible_book_ids(self):
        private_book_ids = self._get_private_book_ids()
        return [book_id for book_id in self.cache.all_book_ids() if book_id not in private_book_ids]

    def _id_chunks(self, book_ids):
        size = self.READING_STATS_ID_CHUNK_SIZE
        for start in range(0, len(book_ids), size):
            yield book_ids[start : start + size]

    def _filter_month(self, query, month):
        if not month:
            return query
        from sqlalchemy import extract

        year, current_month = month
        return query.filter(
            extract("year", ReadingState.read_date) == year,
            extract("month", ReadingState.read_date) == current_month,
        )

    def _count_visible_states(self, book_ids, read_state, month=None):
        from sqlalchemy import func

        user_id = self.user_id()
        total = 0
        for chunk in self._id_chunks(book_ids):
            query = self.session.query(func.count(ReadingState.book_id)).filter(
                ReadingState.reader_id == user_id,
                ReadingState.read_state == read_state,
                ReadingState.book_id.in_(chunk),
            )
            total += self._filter_month(query, month).scalar() or 0
        return total

    def _limited_visible_states(self, book_ids, read_state, limit=12, month=None):
        user_id = self.user_id()
        rows = []
        for chunk in self._id_chunks(book_ids):
            query = self.session.query(ReadingState).filter(
                ReadingState.reader_id == user_id,
                ReadingState.read_state == read_state,
                ReadingState.book_id.in_(chunk),
            )
            rows.extend(self._filter_month(query, month).order_by(ReadingState.read_date.desc()).limit(limit).all())
        rows.sort(key=lambda state: (state.read_date is not None, state.read_date), reverse=True)
        return rows[:limit]

    def _format_reading_states(self, states):
        books = []
        for state in states:
            book = self.get_book(state.book_id, raise_exception=False)
            if not book:
                continue
            book_data = utils.BookFormatter(self, book).format()
            book_data["state"] = utils.ReadingStateFormatter.format_reading_state(state)
            books.append(book_data)
        return books

    @js
    @auth
    def get(self):
        user_id = self.user_id()
        now = datetime.datetime.now()
        current_year = now.year
        current_month = now.month
        month = (current_year, current_month)
        visible_book_ids = self._visible_book_ids()

        total_reading = self._count_visible_states(visible_book_ids, 1)
        total_read_done = self._count_visible_states(visible_book_ids, 2)
        month_reading = self._count_visible_states(visible_book_ids, 1, month)
        month_read_done = self._count_visible_states(visible_book_ids, 2, month)

        month_read_done_books = self._format_reading_states(
            self._limited_visible_states(visible_book_ids, 2, limit=12, month=month)
        )
        current_reading_books = self._format_reading_states(self._limited_visible_states(visible_book_ids, 1, limit=12))

        from webserver.services.reading_stats import reading_stats_summary

        duration = reading_stats_summary(self.session, user_id)
        return {
            "err": "ok",
            "stats": {
                "total_reading": total_reading,
                "total_read_done": total_read_done,
                "month_reading": month_reading,
                "month_read_done": month_read_done,
                "current_year": current_year,
                "current_month": current_month,
                "total_seconds": duration["total_seconds"],
                "today_seconds": duration["today_seconds"],
                "streak": duration["streak"],
            },
            "month_read_done_books": month_read_done_books,
            "current_reading_books": current_reading_books,
        }


def routes():
    return [
        (r"/api/index", Index),
        (r"/api/search", SearchBook),
        (r"/api/search/fields", SearchFields),
        (r"/api/search/suggestions", SearchSuggestions),
        (r"/api/recent", RecentBook),
        (r"/api/library", LibraryBook),
        (r"/api/hot", HotBook),
        (r"/api/scopedbooks", BookScoped),
        (r"/api/book/download_quota", BookDownloadQuota),
        (r"/api/book/nav", BookNav),
        (r"/api/book/merge", BookMerge),
        (r"/api/book/upload", BookUpload),
        (r"/api/book/upload/chunk", BookUploadChunk),
        (r"/api/book/upload/complete", BookUploadComplete),
        (r"/api/book/([0-9]+)", BookDetail),
        (r"/api/book/([0-9]+)/delete", BookDelete),
        (r"/api/book/([0-9]+)/edit", BookEdit),
        (r"/api/book/([0-9]+)/setscope", BookSetScope),
        (r"/api/book/([0-9]+)/media_type", BookSetMediaType),
        (r"/api/book/([0-9]+\..+)", BookDownload),
        (r"/api/book/([0-9]+)/send_to_device", BookSendToDevice),
        (r"/api/book/([0-9]+)/mailto", BookSendToMail),
        (r"/api/book/([0-9]+)/refer", BookRefer),
        (r"/api/book/([0-9]+)/convert", BookConverter),
        (r"/api/book/([0-9]+)/topdf", BookToPDF),
        (r"/api/book/([0-9]+)/delete_format", BookDeleteFormat),
        (r"/api/book/([0-9]+)/separate", BookSeparate),
        (r"/api/book/([0-9]+)/savemeta", BookSaveMeta),
        (r"/read/([0-9]+)", BookRead),
        (r"/read/resource/([0-9]+\.epub)", BookReaderResource),
        (r"/api/book/([0-9]+)/reader-bootstrap", BookReaderBootstrap),
        (r"/api/read/txt", TxtRead),
        (r"/api/book/txt/init", BookTxtInit),
        (r"/api/book/([0-9]+)/favorite", BookFavorite),
        (r"/api/book/([0-9]+)/shelf", BookShelf),
        (r"/api/book/([0-9]+)/readstate", BookReadingState),
        (r"/api/favorites", BookFavorite),
        (r"/api/shelf", BookShelf),
        (r"/api/reading", BookReading),
        (r"/api/read-done", BookReadDone),
        (r"/api/reading/stats", BookReadingStats),
    ]
