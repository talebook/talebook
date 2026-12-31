# -*- coding: UTF-8 -*-
"""站内 AI 对话助手的 HTTP 状态接口与 WebSocket 会话入口。"""

import asyncio
import json
import logging
import time

import tornado.escape
import tornado.ioloop
import tornado.websocket
from tornado import web

from webserver import demo_mode, loader
from webserver.handlers.base import BaseHandler, auth, js
from webserver.i18n import _
from webserver.models import Reader
from webserver.services.ai_assistant import (
    CONFIRM_TIMEOUT_SECONDS,
    AssistantError,
    assistant_config_error,
    assistant_enabled,
    assistant_limits,
    assistant_status,
    effective_ai_settings,
    run_chat_turn,
    trim_conversation,
)
from webserver.services.library_tools import ToolContext, ToolError


MAX_WS_MESSAGE_BYTES = 64 * 1024
CLOSE_UNAUTHORIZED = 4401
CLOSE_DISABLED = 4403

# 按读者 ID 索引当前进程内的活跃助手连接；退出登录时据此主动吊销所有标签页。
_ACTIVE_SOCKETS = {}


def register_assistant_socket(handler):
    user_id = getattr(handler, "_reader_id", None)
    if user_id is None:
        return
    _ACTIVE_SOCKETS.setdefault(user_id, set()).add(handler)


def unregister_assistant_socket(handler):
    user_id = getattr(handler, "_reader_id", None)
    if user_id is None:
        return
    sockets = _ACTIVE_SOCKETS.get(user_id)
    if not sockets:
        return
    sockets.discard(handler)
    if not sockets:
        _ACTIVE_SOCKETS.pop(user_id, None)


def close_user_assistant_sockets(user_id, code=CLOSE_UNAUTHORIZED, reason="signed out"):
    """以指定关闭码断开该读者已建立的全部助手连接，返回关闭的连接数。"""
    if user_id is None:
        return 0
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return 0
    sockets = list(_ACTIVE_SOCKETS.pop(user_id, ()))
    for handler in sockets:
        try:
            handler._close_with(code, reason)
        except Exception:  # noqa: BLE001 - 单个连接关闭失败不影响退出登录
            logging.exception("AI assistant failed to close socket on sign out")
    return len(sockets)


class AssistantStatus(BaseHandler):
    @js
    @auth
    def get(self):
        settings = effective_ai_settings(loader.get_settings(), self.session)
        if not assistant_enabled(settings):
            return {"err": "assistant.disabled", "msg": _("站内 AI 助手未开启")}
        return {"err": "ok", "assistant": assistant_status(settings)}


class AssistantSocket(tornado.websocket.WebSocketHandler):
    """已登录读者的流式对话连接。

    客户端消息：
    - ``{"type": "chat", "message": "..."}``
    - ``{"type": "retry"}``（重试上一条读者消息）
    - ``{"type": "confirm", "request_id": "...", "approved": true|false}``
    - ``{"type": "reset"}`` / ``{"type": "ping"}``

    服务端事件：
    ``start`` / ``delta`` / ``tool_status`` / ``confirmation_required`` / ``done`` / ``error`` / ``pong``。
    """

    def prepare(self):
        if not assistant_enabled(loader.get_settings()):
            raise web.HTTPError(403, reason="assistant disabled")
        if not self._cookie_user_id():
            raise web.HTTPError(401, reason="login required")

    def _cookie_user_id(self):
        raw_lt = self.get_secure_cookie("lt")
        if not raw_lt:
            return None
        try:
            login_time = int(raw_lt)
        except (TypeError, ValueError):
            return None
        if login_time < int(time.time()) - 7 * 86400:
            return None
        raw_uid = self.get_secure_cookie("user_id")
        if not raw_uid:
            return None
        uid = raw_uid.decode("utf-8") if isinstance(raw_uid, bytes) else str(raw_uid)
        if not uid.isdigit():
            return None
        return int(uid)

    def _load_reader(self, session):
        user_id = self._cookie_user_id()
        if not user_id:
            return None
        user = session.get(Reader, user_id)
        if not user or not demo_mode.can_login(loader.get_settings(), user):
            return None
        return user

    def open(self):
        # prepare() 已拒绝未登录与关闭模块的握手；这里保留一次运行期校验。
        self._reader_id = self._cookie_user_id()
        self._conversation = []
        self._chat_task = None
        self._pending_confirms = {}
        self._closed = False
        if not self._reader_id or not assistant_enabled(loader.get_settings()):
            self.close(CLOSE_UNAUTHORIZED if not self._reader_id else CLOSE_DISABLED)
            return
        register_assistant_socket(self)
        self._timer = tornado.ioloop.PeriodicCallback(self._check_session_alive, 2000)
        self._timer.start()

    def _check_session_alive(self):
        if self._closed:
            return
        if not assistant_enabled(loader.get_settings()):
            self._close_with(CLOSE_DISABLED, "assistant disabled")
            return
        try:
            session = self.settings["SessionMaker"]()
            try:
                if not self._load_reader(session):
                    self._close_with(CLOSE_UNAUTHORIZED, "login expired")
            finally:
                session.close()
        except Exception:  # noqa: BLE001 - 周期校验失败时保守断开
            logging.exception("AI assistant socket auth check failed")
            self._close_with(CLOSE_UNAUTHORIZED, "login check failed")

    def _close_with(self, code, reason):
        if self._closed:
            return
        self._closed = True
        try:
            self.close(code, reason)
        except Exception:  # noqa: BLE001
            pass

    def on_close(self):
        self._closed = True
        unregister_assistant_socket(self)
        if getattr(self, "_timer", None):
            self._timer.stop()
        if getattr(self, "_chat_task", None) and not self._chat_task.done():
            self._chat_task.cancel()
        for future in list(getattr(self, "_pending_confirms", {}).values()):
            if not future.done():
                future.set_result(False)
        self._pending_confirms = {}

    def _send(self, event):
        if self._closed:
            return
        try:
            self.write_message(json.dumps(event, ensure_ascii=False))
        except tornado.websocket.WebSocketClosedError:
            self._closed = True
        except Exception:  # noqa: BLE001
            logging.warning("AI assistant failed to send websocket event")

    def _send_error(self, code, message, retryable=False):
        self._send({"type": "error", "code": code, "message": message, "retryable": bool(retryable)})

    def on_message(self, raw_message):
        if self._closed:
            return
        if isinstance(raw_message, bytes):
            if len(raw_message) > MAX_WS_MESSAGE_BYTES:
                self._send_error("assistant.invalid", _("消息过长"))
                return
            raw_message = raw_message.decode("utf-8", errors="replace")
        elif len(raw_message.encode("utf-8")) > MAX_WS_MESSAGE_BYTES:
            self._send_error("assistant.invalid", _("消息过长"))
            return
        try:
            data = json.loads(raw_message)
        except (TypeError, ValueError):
            self._send_error("assistant.invalid", _("消息格式不正确"))
            return
        if not isinstance(data, dict):
            self._send_error("assistant.invalid", _("消息格式不正确"))
            return
        kind = data.get("type") or "chat"
        if kind == "ping":
            self._send({"type": "pong"})
            return
        if kind == "confirm":
            self._handle_confirm(data)
            return
        if self._chat_task is not None and not self._chat_task.done():
            self._send_error("assistant.busy", _("上一条消息仍在处理中，请稍候"))
            return
        if kind == "reset":
            self._conversation = []
            self._send({"type": "reset"})
            return
        if kind in ("chat", "retry"):
            self._handle_chat(kind, data)
            return
        self._send_error("assistant.invalid", _("不支持的请求类型"))

    def _handle_confirm(self, data):
        request_id = data.get("request_id")
        future = self._pending_confirms.get(request_id)
        if not future or future.done():
            return
        future.set_result(bool(data.get("approved")))

    def _handle_chat(self, kind, data):
        retry = kind == "retry" or bool(data.get("retry"))
        if retry:
            last_user_index = None
            for index in range(len(self._conversation) - 1, -1, -1):
                if self._conversation[index].get("role") == "user":
                    last_user_index = index
                    break
            if last_user_index is None:
                self._send_error("assistant.invalid", _("没有可重试的消息"))
                return
            self._conversation = self._conversation[: last_user_index + 1]
        else:
            message = data.get("message")
            if not isinstance(message, str) or not message.strip():
                self._send_error("assistant.invalid", _("请输入要咨询的问题"))
                return
            message = message.strip()
            if len(message) > 4000:
                self._send_error("assistant.invalid", _("问题过长，请精简后重试"))
                return
            self._conversation.append({"role": "user", "content": message})
        session = self.settings["SessionMaker"]()
        try:
            settings = effective_ai_settings(loader.get_settings(), session)
        finally:
            session.close()
        config_error = assistant_config_error(settings)
        if config_error:
            # 未配置/未开启时直接报错，不建立外部连接，也不把问题发给任何第三方。
            self._send_error(config_error.code, config_error.message, config_error.retryable)
            return
        self._conversation = trim_conversation(self._conversation, assistant_limits(settings)["context_turns"])
        self._chat_task = asyncio.create_task(self._run_chat_turn())

    def _pending_confirmation_future(self, request_id):
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self._pending_confirms[request_id] = future
        return future

    async def _wait_confirm(self, request_id):
        future = self._pending_confirmation_future(request_id)
        try:
            return await asyncio.wait_for(future, CONFIRM_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            return False
        finally:
            self._pending_confirms.pop(request_id, None)

    async def _run_chat_turn(self):
        session = self.settings["SessionMaker"]()
        try:
            user = self._load_reader(session)
            if not user:
                self._close_with(CLOSE_UNAUTHORIZED, "login expired")
                return
            self._send({"type": "start"})
            settings = effective_ai_settings(loader.get_settings(), session)
            ctx = ToolContext(
                session=session,
                db=self.settings["legacy"],
                cache=self.settings.get("cache") or self.settings["legacy"].new_api,
                user=user,
                settings=settings,
                site_url=self._site_url(),
            )
            try:
                result = await run_chat_turn(
                    ctx,
                    self._conversation,
                    self._send,
                    self._wait_confirm,
                )
            except AssistantError as exc:
                logging.info(
                    "AI assistant turn failed: user=%s code=%s",
                    getattr(user, "id", None),
                    exc.code,
                )
                self._send_error(exc.code, exc.message, exc.retryable)
                return
            except ToolError as exc:
                self._send_error("assistant.tool_failed", str(exc))
                return
            except Exception:  # noqa: BLE001
                logging.exception("AI assistant turn crashed: user=%s", getattr(user, "id", None))
                self._send_error("assistant.internal_error", _("助手处理失败，请稍后重试"), retryable=True)
                return
            content = result.get("content") or ""
            if content:
                self._conversation.append({"role": "assistant", "content": content})
                self._conversation = trim_conversation(self._conversation, assistant_limits(settings)["context_turns"])
            self._send(
                {
                    "type": "done",
                    "content": content,
                    "truncated": bool(result.get("truncated")),
                    "hint": result.get("hint"),
                    "partial": result.get("partial") or [],
                    "tool_calls": result.get("tool_calls") or 0,
                    "steps": result.get("steps") or 0,
                    "error": result.get("error"),
                }
            )
        finally:
            session.close()
            self._chat_task = None

    def _site_url(self):
        host = self.request.headers.get("X-Forwarded-Host", self.request.host)
        return self.request.protocol + "://" + host

    def check_origin(self, origin):
        # 仅允许同源页面建立对话连接；不额外放宽跨站来源。
        if not origin:
            return True
        from urllib.parse import urlparse

        origin_host = urlparse(origin).netloc
        request_host = self.request.headers.get("X-Forwarded-Host") or self.request.host
        return origin_host == request_host


def routes():
    return [
        (r"/api/assistant/status", AssistantStatus),
        (r"/api/assistant/ws", AssistantSocket),
    ]
