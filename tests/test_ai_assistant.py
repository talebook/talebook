#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import json
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from tornado.httpclient import HTTPClientError, HTTPRequest
from tornado.web import create_signed_value
from tornado.websocket import websocket_connect

from tests.test_main import (
    BID_EPUB,
    TestWithAdminUser,
    TestWithUserLogin,
    enabled_builtin_plugin,
    temporary_book_scope,
)
from tests.test_main import setUpModule as init
from webserver import loader
from webserver.handlers.base import BaseHandler
from webserver.models import Reader
from webserver.services import ai_assistant
from webserver.services.ai_assistant import (
    AssistantError,
    ai_configured,
    assistant_config_error,
    assistant_enabled,
    assistant_limits,
    assistant_status,
    redact_log_fields,
    redact_text,
    run_chat_turn,
    stream_model_chat,
    trim_conversation,
)
from webserver.services.library_tools import REGISTRY, LibraryToolRegistry, ToolContext, ToolError, ToolSpec


DEFAULT_URL = "https://api.openai.com/v1/chat/completions"


def setUpModule():
    init()


def run(coro):
    return asyncio.run(coro)


def async_no_confirm(_request_id):
    return False


async def async_approve(_request_id):
    return True


async def async_deny(_request_id):
    return False


def make_ctx(settings, user=None):
    return ToolContext(
        session=None,
        db=None,
        cache=None,
        user=user or object(),
        settings=dict(settings),
        site_url="http://127.0.0.1:8080",
    )


def make_registry(handler, **kwargs):
    registry = LibraryToolRegistry()
    registry.register(
        ToolSpec(
            name=kwargs.pop("name", "lookup"),
            group=kwargs.pop("group", "search"),
            description="测试工具",
            parameters={"type": "object", "properties": {}},
            handler=handler,
            **kwargs,
        )
    )
    return registry


def make_model(turns):
    """按轮返回预设模型结果，并记录每次模型调用。"""

    calls = []

    async def stream(settings, messages, tools, on_delta):
        calls.append(
            {
                "settings": dict(settings),
                "messages": list(messages),
                "tools": [tool.name for tool in tools],
            }
        )
        index = len(calls) - 1
        item = turns[index] if index < len(turns) else ("", [])
        if isinstance(item, BaseException):
            raise item
        content, tool_calls = item
        for char in content:
            await on_delta("content", char)
        return content, tool_calls

    return stream, calls


def read_settings(**overrides):
    settings = loader.get_settings()
    base = {
        "ai_assistant_enabled": True,
        "ai_api_url": "http://127.0.0.1:9/v1/chat/completions",
        "ai_model": "test-model",
        "ai_api_key": "",
        "ai_use_thinking": False,
        "ai_assistant_max_tool_calls": 6,
        "ai_assistant_max_steps": 4,
        "ai_assistant_context_turns": 6,
    }
    base.update(overrides)
    return mock.patch.dict(settings, base)


class AssistantConfigTests(unittest.TestCase):
    def test_unconfigured_model_is_rejected_without_external_call(self):
        settings = {
            "ai_assistant_enabled": True,
            "ai_api_url": DEFAULT_URL,
            "ai_model": "gpt-3.5-turbo",
            "ai_api_key": "",
        }
        self.assertFalse(ai_configured(settings))
        error = assistant_config_error(settings)
        self.assertIsNotNone(error)
        self.assertEqual(error.code, "assistant.unconfigured")

        events = []
        with mock.patch.object(ai_assistant, "stream_model_chat", new=mock.AsyncMock()) as stream:
            with self.assertRaises(AssistantError) as cm:
                run(
                    run_chat_turn(
                        make_ctx(settings),
                        [{"role": "user", "content": "你好"}],
                        events.append,
                        async_no_confirm,
                    )
                )
            stream.assert_not_awaited()
        self.assertEqual(cm.exception.code, "assistant.unconfigured")
        self.assertEqual(events, [])

    def test_disabled_assistant_rejected(self):
        settings = {
            "ai_assistant_enabled": False,
            "ai_api_url": "http://127.0.0.1:11434/v1/chat/completions",
            "ai_model": "local",
            "ai_api_key": "",
        }
        self.assertFalse(assistant_enabled(settings))
        self.assertEqual(assistant_config_error(settings).code, "assistant.disabled")

    def test_config_validation_allows_local_keyless_and_keyed_remote(self):
        self.assertTrue(ai_configured({"ai_api_url": "http://127.0.0.1:11434/v1/chat/completions", "ai_model": "local"}))
        self.assertTrue(ai_configured({"ai_api_url": "http://localhost:8000/v1/chat/completions", "ai_model": "local"}))
        self.assertFalse(ai_configured({"ai_api_url": "https://example.com/v1/chat/completions", "ai_model": "x"}))
        self.assertTrue(
            ai_configured({"ai_api_url": "https://example.com/v1/chat/completions", "ai_model": "x", "ai_api_key": "sk-test"})
        )
        self.assertFalse(ai_configured({"ai_api_url": "file:///tmp/x", "ai_model": "x", "ai_api_key": "sk"}))
        self.assertFalse(ai_configured({"ai_api_url": "http://127.0.0.1/x", "ai_model": ""}))

    def test_status_and_limits_never_expose_credentials(self):
        settings = {
            "ai_assistant_enabled": True,
            "ai_api_url": "https://example.com/v1/chat/completions",
            "ai_model": "model-x",
            "ai_api_key": "sk-super-secret",
            "ai_assistant_max_tool_calls": 999,
            "ai_assistant_max_steps": 0,
            "ai_assistant_context_turns": "bad",
        }
        status = assistant_status(settings)
        self.assertEqual(status["limits"], {"max_tool_calls": 20, "max_steps": 1, "context_turns": 6})
        self.assertTrue(status["enabled"] and status["configured"])
        dumped = json.dumps(status, ensure_ascii=False)
        for forbidden in ("sk-super-secret", "example.com", "model-x"):
            self.assertNotIn(forbidden, dumped)
        self.assertEqual(
            assistant_limits({"ai_assistant_max_tool_calls": "3", "ai_assistant_max_steps": "2"}),
            {"max_tool_calls": 3, "max_steps": 2, "context_turns": 6},
        )

    def test_trim_conversation_keeps_recent_turns_and_filters_bad_items(self):
        conversation = [
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a2"},
            {"role": "system", "content": "ignored"},
            {"role": "user", "content": "   "},
            {"role": "user", "content": "u3"},
            {"role": "assistant", "content": "a3"},
        ]
        trimmed = trim_conversation(conversation, max_turns=2)
        self.assertEqual([item["content"] for item in trimmed], ["a1", "u2", "a2", "u3", "a3"])

    def test_redaction_removes_api_key_and_bearer_tokens(self):
        text = "failed with sk-secret and Bearer abc.def-123"
        redacted = redact_text(text, ("sk-secret",))
        self.assertNotIn("sk-secret", redacted)
        self.assertNotIn("abc.def-123", redacted)
        self.assertIn("***", redacted)
        fields = redact_log_fields(secrets=("sk-secret",), message=text, nested={"auth": "sk-secret"})
        self.assertNotIn("sk-secret", json.dumps(fields))
        self.assertEqual(fields["nested"]["auth"], "***")


class AssistantTurnTests(unittest.TestCase):
    def _run_turn(self, settings, conversation, turns, registry=None, wait_confirm=async_no_confirm):
        events = []
        stream, calls = make_model(turns)
        with mock.patch.object(ai_assistant, "stream_model_chat", new=stream):
            result = run(
                run_chat_turn(
                    make_ctx(settings),
                    conversation,
                    events.append,
                    wait_confirm,
                    registry=registry or make_registry(lambda _ctx, _args: {"ok": True}),
                )
            )
        return result, events, calls

    def test_streams_delta_and_filters_tool_groups_by_question_domain(self):
        registry = LibraryToolRegistry()

        def handler(_ctx, _args):
            return {"ok": True}

        registry.register(ToolSpec("search_books", "search", "找书", {}, handler))
        registry.register(ToolSpec("get_reading_state", "reading", "阅读状态", {}, handler))
        registry.register(ToolSpec("update_book_metadata", "metadata", "改元数据", {}, handler))

        settings = {
            "ai_assistant_enabled": True,
            "ai_api_url": "http://127.0.0.1:11434/v1/chat/completions",
            "ai_model": "local",
        }
        result, events, calls = self._run_turn(
            settings,
            [{"role": "user", "content": "帮我看看收藏和阅读进度"}],
            [("好的", [])],
            registry=registry,
        )
        self.assertEqual(result["content"], "好的")
        self.assertEqual("".join(event["content"] for event in events if event["type"] == "delta"), "好的")
        self.assertEqual(calls[0]["tools"], ["search_books", "get_reading_state"])
        self.assertIn("reading", calls[0]["messages"][0]["content"])
        self.assertNotIn("update_book_metadata", calls[0]["messages"][0]["content"])

        _result, _events, search_calls = self._run_turn(
            settings,
            [{"role": "user", "content": "帮我找一本书"}],
            [("找到了", [])],
            registry=registry,
        )
        self.assertEqual(search_calls[0]["tools"], ["search_books"])

    def test_demo_restricted_reader_only_receives_read_only_tools(self):
        executed = []
        registry = LibraryToolRegistry()

        def search(_ctx, _args):
            return {"books": []}

        def delete(_ctx, _args):
            executed.append("delete")
            return {"deleted": 1}

        registry.register(ToolSpec("search_books", "search", "找书", {}, search, mutates=False))
        registry.register(
            ToolSpec(
                "delete_book",
                "metadata",
                "删书",
                {},
                delete,
                requires_confirmation=True,
                destructive=True,
            )
        )
        settings = {
            "ai_assistant_enabled": True,
            "ai_api_url": "http://127.0.0.1:11434/v1/chat/completions",
            "ai_model": "local",
            "DEMO_MODE": True,
            "DEMO_USERNAME": "demo",
        }
        user = SimpleNamespace(username="demo", is_admin=lambda: False)
        ctx = make_ctx(settings, user=user)
        seen_tools = []

        async def model(_settings, _messages, tools, _on_delta):
            seen_tools.append([tool.name for tool in tools])
            return "", [{"id": "c1", "name": "delete_book", "arguments": '{"book_id": 1}'}]

        events = []
        with mock.patch.object(ai_assistant, "stream_model_chat", new=model):
            result = run(
                run_chat_turn(
                    ctx,
                    [{"role": "user", "content": "帮我删除这本书"}],
                    events.append,
                    async_approve,
                    registry=registry,
                )
            )
        self.assertEqual(seen_tools[0], ["search_books"])
        self.assertEqual(executed, [])
        self.assertEqual(result["tool_calls"], 0)
        self.assertTrue(any(e.get("code") == "tool_unavailable" for e in events))

    def test_tool_call_executes_and_returns_result_to_model(self):
        executed = []

        def handler(ctx, args):
            executed.append(args)
            return {"book_id": 1, "title": "百年孤独"}

        registry = make_registry(handler)
        settings = {"ai_assistant_enabled": True, "ai_api_url": "http://127.0.0.1:1/v1", "ai_model": "m"}
        result, events, calls = self._run_turn(
            settings,
            [{"role": "user", "content": "查书"}],
            [
                ("", [{"id": "call_1", "name": "lookup", "arguments": '{"book_id": 1}'}]),
                ("找到了《百年孤独》", []),
            ],
            registry=registry,
        )
        self.assertEqual(executed, [{"book_id": 1}])
        statuses = [(e["status"], e["tool"]) for e in events if e["type"] == "tool_status"]
        self.assertEqual(statuses, [("running", "lookup"), ("done", "lookup")])
        self.assertEqual(len(calls), 2)
        second_messages = calls[1]["messages"]
        self.assertEqual(second_messages[-2]["role"], "assistant")
        self.assertEqual(second_messages[-1]["role"], "tool")
        self.assertIn("百年孤独", second_messages[-1]["content"])
        self.assertEqual(result["content"], "找到了《百年孤独》")
        self.assertEqual(result["tool_calls"], 1)
        self.assertEqual(result["steps"], 2)

    def test_destructive_tool_requires_explicit_confirmation_and_runs_after_approval(self):
        executed = []
        confirms = []

        def handler(ctx, args):
            executed.append(args)
            return {"deleted": 1}

        async def confirm(request_id):
            confirms.append(request_id)
            return True

        registry = make_registry(
            handler,
            name="delete_book",
            requires_confirmation=True,
            destructive=True,
            impact=lambda _ctx, args: "将永久删除书籍 ID=%d，删除后无法恢复。" % args["book_id"],
        )
        settings = {"ai_assistant_enabled": True, "ai_api_url": "http://127.0.0.1:1/v1", "ai_model": "m"}
        result, events, _calls = self._run_turn(
            settings,
            [{"role": "user", "content": "删除这本书"}],
            [
                ("", [{"id": "c1", "name": "delete_book", "arguments": '{"book_id": 1}'}]),
                ("已删除", []),
            ],
            registry=registry,
            wait_confirm=confirm,
        )
        self.assertEqual(executed, [{"book_id": 1}])
        confirmations = [e for e in events if e["type"] == "confirmation_required"]
        self.assertEqual(len(confirmations), 1)
        self.assertEqual(confirmations[0]["tool"], "delete_book")
        self.assertTrue(confirmations[0]["destructive"])
        self.assertFalse(confirmations[0]["bulk"])
        self.assertIn("永久删除", confirmations[0]["impact"])
        self.assertEqual(confirms, [confirmations[0]["request_id"]])
        pending = [e for e in events if e["type"] == "tool_status" and e["status"] == "pending_confirmation"]
        self.assertEqual(len(pending), 1)
        self.assertLess(
            events.index(confirmations[0]),
            events.index(pending[0]),
        )
        self.assertEqual(result["content"], "已删除")

    def test_cancelled_confirmation_does_not_execute_tool(self):
        executed = []
        received = []

        def handler(ctx, args):
            executed.append(args)
            return {"deleted": 1}

        async def deny(request_id):
            received.append(request_id)
            return False

        registry = make_registry(
            handler,
            name="batch_update_metadata",
            requires_confirmation=True,
            bulk=True,
            impact=lambda _ctx, _args: "将批量修改 2 本书的元数据。",
        )
        settings = {"ai_assistant_enabled": True, "ai_api_url": "http://127.0.0.1:1/v1", "ai_model": "m"}
        result, events, calls = self._run_turn(
            settings,
            [{"role": "user", "content": "批量修改标签"}],
            [
                ("", [{"id": "c1", "name": "batch_update_metadata", "arguments": "{}"}]),
                ("已取消操作", []),
            ],
            registry=registry,
            wait_confirm=deny,
        )
        self.assertEqual(executed, [])
        self.assertEqual(len(received), 1)
        confirmation = next(e for e in events if e["type"] == "confirmation_required")
        self.assertTrue(confirmation["bulk"])
        self.assertFalse(confirmation["destructive"])
        statuses = [e["status"] for e in events if e["type"] == "tool_status"]
        self.assertIn("pending_confirmation", statuses)
        self.assertIn("cancelled", statuses)
        self.assertNotIn("running", statuses)
        tool_message = calls[1]["messages"][-1]
        self.assertIn("未确认", tool_message["content"])
        self.assertEqual(result["content"], "已取消操作")

    def test_tool_call_cap_returns_partial_result_and_hint(self):
        executed = []

        def handler(ctx, args):
            executed.append(args)
            return {"book_id": args["book_id"]}

        registry = make_registry(handler)
        settings = {
            "ai_assistant_enabled": True,
            "ai_api_url": "http://127.0.0.1:1/v1",
            "ai_model": "m",
            "ai_assistant_max_tool_calls": 1,
        }
        result, events, calls = self._run_turn(
            settings,
            [{"role": "user", "content": "多查几本"}],
            [
                (
                    "",
                    [
                        {"id": "c1", "name": "lookup", "arguments": '{"book_id": 1}'},
                        {"id": "c2", "name": "lookup", "arguments": '{"book_id": 2}'},
                    ],
                )
            ],
            registry=registry,
        )
        self.assertEqual(executed, [{"book_id": 1}])
        self.assertEqual(len(calls), 1)
        self.assertTrue(result["truncated"])
        self.assertIn("工具调用上限", result["hint"])
        self.assertIn("继续", result["hint"])
        self.assertEqual(result["tool_calls"], 1)
        self.assertEqual(len(result["partial"]), 1)
        self.assertEqual(result["partial"][0]["tool"], "lookup")
        self.assertIn("book_id", result["partial"][0]["summary"])

    def test_step_cap_returns_partial_result_and_hint(self):
        executed = []

        def handler(ctx, args):
            executed.append(args)
            return {"step": args["step"]}

        registry = make_registry(handler)
        settings = {
            "ai_assistant_enabled": True,
            "ai_api_url": "http://127.0.0.1:1/v1",
            "ai_model": "m",
            "ai_assistant_max_steps": 1,
        }
        result, _events, calls = self._run_turn(
            settings,
            [{"role": "user", "content": "连续查"}],
            [("", [{"id": "c1", "name": "lookup", "arguments": '{"step": 1}'}])],
            registry=registry,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(executed, [{"step": 1}])
        self.assertTrue(result["truncated"])
        self.assertIn("推理步数上限", result["hint"])
        self.assertEqual(result["steps"], 1)
        self.assertEqual(len(result["partial"]), 1)

    def test_tool_failure_is_reported_without_leaking_secret(self):
        secret = "sk-tool-secret"

        def handler(ctx, args):
            raise ToolError("执行失败，token=%s" % secret)

        registry = make_registry(handler)
        settings = {
            "ai_assistant_enabled": True,
            "ai_api_url": "http://127.0.0.1:1/v1",
            "ai_model": "m",
            "ai_api_key": secret,
        }
        result, events, _calls = self._run_turn(
            settings,
            [{"role": "user", "content": "查书"}],
            [
                ("", [{"id": "c1", "name": "lookup", "arguments": "{}"}]),
                ("", []),
            ],
            registry=registry,
        )
        self.assertEqual(result["error"], "tool_failed")
        self.assertIn("操作未成功", result["content"])
        errors = [e for e in events if e["type"] == "tool_status" and e["status"] == "error"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["code"], "tool_failed")
        self.assertNotIn(secret, json.dumps(events, ensure_ascii=False))
        self.assertNotIn(secret, result["content"])

    def test_model_exception_is_sanitized_and_logs_are_redacted(self):
        secret = "sk-model-secret"
        registry = make_registry(lambda _ctx, _args: {"ok": True})
        settings = {
            "ai_assistant_enabled": True,
            "ai_api_url": "http://127.0.0.1:1/v1",
            "ai_model": "m",
            "ai_api_key": secret,
        }
        stream, _calls = make_model([RuntimeError("connection failed: %s Bearer raw-token" % secret)])
        events = []
        with mock.patch.object(ai_assistant, "stream_model_chat", new=stream):
            with self.assertLogs(level="WARNING") as logs:
                with self.assertRaises(AssistantError) as cm:
                    run(
                        run_chat_turn(
                            make_ctx(settings),
                            [{"role": "user", "content": "你好"}],
                            events.append,
                            async_no_confirm,
                            registry=registry,
                        )
                    )
        self.assertEqual(cm.exception.code, "assistant.model_failed")
        self.assertNotIn(secret, cm.exception.message)
        self.assertNotIn("raw-token", cm.exception.message)
        log_text = "\n".join(logs.output)
        self.assertNotIn(secret, log_text)
        self.assertNotIn("raw-token", log_text)
        self.assertIn("***", log_text)
        self.assertEqual(events, [])


class FakeAsyncHTTPClient:
    def __init__(self, chunks=(), code=200, exc=None):
        self.chunks = list(chunks)
        self.code = code
        self.exc = exc
        self.request = None

    async def fetch(self, request, streaming_callback=None, raise_error=False):
        self.request = request
        if self.exc is not None:
            raise self.exc
        if self.code == 200 and streaming_callback and self.chunks:
            for chunk in self.chunks:
                streaming_callback(chunk)
        return SimpleNamespace(code=self.code, body=b"")


class StreamModelChatTests(unittest.TestCase):
    def test_stream_sse_parses_content_thinking_and_tool_call_fragments(self):
        secret = "sk-stream-secret"
        settings = {
            "ai_api_url": "https://example.com/v1/chat/completions",
            "ai_model": "model-a",
            "ai_api_key": secret,
            "ai_use_thinking": True,
        }
        tool = SimpleNamespace(to_openai_tool=lambda: {"type": "function", "function": {"name": "lookup"}})
        chunks = [
            b'data: {"choices":[{"delta":{"reasoning_content":"\xe6\x80\x9d\xe8\x80\x83"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"\xe4\xbd\xa0"}}]}\n\ndata: {"choices":[{"delta":{"content":"\xe5\xa5\xbd"}}]}\n',
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"loo',
            b'kup","arguments":"{\\"q\\":"}}]}}]}\n',
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"x\\"}"}}]}}]}\n',
            b"data: [DONE]\n\n",
        ]
        fake = FakeAsyncHTTPClient(chunks=chunks)
        deltas = []

        async def on_delta(channel, text):
            deltas.append((channel, text))

        with mock.patch.object(ai_assistant, "AsyncHTTPClient", return_value=fake):
            content, tool_calls = run(stream_model_chat(settings, [{"role": "user", "content": "hi"}], [tool], on_delta))
        self.assertEqual(content, "你好")
        self.assertEqual(deltas, [("thinking", "思考"), ("content", "你"), ("content", "好")])
        self.assertEqual(tool_calls, [{"id": "call_1", "name": "lookup", "arguments": '{"q":"x"}'}])
        self.assertEqual(fake.request.headers["Authorization"], "Bearer " + secret)
        payload = json.loads(fake.request.body.decode("utf-8"))
        self.assertEqual(payload["model"], "model-a")
        self.assertTrue(payload["stream"])
        self.assertTrue(payload["enable_thinking"])
        self.assertEqual(payload["tools"], [{"type": "function", "function": {"name": "lookup"}}])

    def test_non_stream_json_response_is_supported(self):
        settings = {"ai_api_url": "http://127.0.0.1:1/v1", "ai_model": "m", "ai_api_key": ""}
        body = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": "直接返回",
                            "tool_calls": [{"id": "call_9", "function": {"name": "lookup", "arguments": '{"q":1}'}}],
                        }
                    }
                ]
            },
            ensure_ascii=False,
        ).encode("utf-8")
        fake = FakeAsyncHTTPClient(chunks=[body])
        deltas = []

        async def on_delta(channel, text):
            deltas.append((channel, text))

        with mock.patch.object(ai_assistant, "AsyncHTTPClient", return_value=fake):
            content, tool_calls = run(stream_model_chat(settings, [], [], on_delta))
        self.assertEqual(content, "直接返回")
        self.assertEqual(deltas, [("content", "直接返回")])
        self.assertEqual(tool_calls, [{"id": "call_9", "name": "lookup", "arguments": '{"q":1}'}])

    def test_http_error_message_has_status_but_no_response_body_or_key(self):
        secret = "sk-http-secret"
        settings = {"ai_api_url": "https://example.com/v1", "ai_model": "m", "ai_api_key": secret}
        fake = FakeAsyncHTTPClient(code=502)
        with mock.patch.object(ai_assistant, "AsyncHTTPClient", return_value=fake):
            with self.assertRaises(AssistantError) as cm:
                run(stream_model_chat(settings, [], [], lambda _c, _t: None))
        self.assertEqual(cm.exception.code, "assistant.model_failed")
        self.assertIn("502", cm.exception.message)
        self.assertNotIn(secret, cm.exception.message)

    def test_transport_exception_is_generic_and_log_is_redacted(self):
        secret = "sk-transport-secret"
        settings = {"ai_api_url": "https://example.com/v1", "ai_model": "m", "ai_api_key": secret}
        fake = FakeAsyncHTTPClient(exc=RuntimeError("dial failed %s Bearer raw" % secret))
        with mock.patch.object(ai_assistant, "AsyncHTTPClient", return_value=fake):
            with self.assertLogs(level="WARNING") as logs:
                with self.assertRaises(AssistantError) as cm:
                    run(stream_model_chat(settings, [], [], lambda _c, _t: None))
        self.assertEqual(cm.exception.code, "assistant.model_failed")
        self.assertNotIn(secret, cm.exception.message)
        self.assertNotIn("raw", cm.exception.message)
        log_text = "\n".join(logs.output)
        self.assertNotIn(secret, log_text)
        self.assertNotIn("Bearer raw", log_text)
        self.assertIn("***", log_text)

    def test_sse_error_event_is_generic_and_log_is_redacted(self):
        secret = "sk-frame-secret"
        settings = {"ai_api_url": "https://example.com/v1", "ai_model": "m", "ai_api_key": secret}
        chunk = ('data: {"error":{"message":"bad %s"}}\n\n' % secret).encode("utf-8")
        fake = FakeAsyncHTTPClient(chunks=[chunk])
        with mock.patch.object(ai_assistant, "AsyncHTTPClient", return_value=fake):
            with self.assertLogs(level="WARNING") as logs:
                with self.assertRaises(AssistantError) as cm:
                    run(stream_model_chat(settings, [], [], lambda _c, _t: None))
        self.assertEqual(cm.exception.code, "assistant.model_failed")
        self.assertNotIn(secret, cm.exception.message)
        self.assertNotIn(secret, "\n".join(logs.output))
        self.assertIn("***", "\n".join(logs.output))

    def test_empty_response_raises_model_failed(self):
        settings = {"ai_api_url": "https://example.com/v1", "ai_model": "m", "ai_api_key": "sk"}
        fake = FakeAsyncHTTPClient(chunks=[])
        with mock.patch.object(ai_assistant, "AsyncHTTPClient", return_value=fake):
            with self.assertRaises(AssistantError) as cm:
                run(stream_model_chat(settings, [], [], lambda _c, _t: None))
        self.assertEqual(cm.exception.code, "assistant.model_failed")


class AssistantStatusApiTests(TestWithUserLogin):
    def test_status_requires_login(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=None):
            response = self.json("/api/assistant/status")
        self.assertEqual(response["err"], "user.need_login")

    def test_status_and_user_info_when_disabled(self):
        with read_settings(ai_assistant_enabled=False):
            status = self.json("/api/assistant/status")
            info = self.json("/api/user/info")
        self.assertEqual(status["err"], "assistant.disabled")
        self.assertFalse(info["sys"]["ai_assistant_enabled"])
        self.assertFalse(info["sys"]["ai_assistant_configured"])

    def test_status_and_user_info_when_enabled_and_configured(self):
        with read_settings(ai_api_key="sk-api-secret", ai_assistant_max_tool_calls=3):
            status = self.json("/api/assistant/status")
            info = self.json("/api/user/info")
            info_raw = self.fetch("/api/user/info").body.decode("utf-8")
        self.assertEqual(status["err"], "ok")
        self.assertTrue(status["assistant"]["enabled"])
        self.assertTrue(status["assistant"]["configured"])
        self.assertEqual(status["assistant"]["limits"]["max_tool_calls"], 3)
        self.assertTrue(info["sys"]["ai_assistant_enabled"])
        self.assertTrue(info["sys"]["ai_assistant_configured"])
        self.assertNotIn("sk-api-secret", json.dumps(status, ensure_ascii=False))
        self.assertNotIn("test-model", json.dumps(status, ensure_ascii=False))
        self.assertNotIn("sk-api-secret", info_raw)

    def test_status_when_enabled_but_model_unconfigured(self):
        with read_settings(ai_api_url=DEFAULT_URL, ai_api_key="", ai_model="gpt-3.5-turbo"):
            status = self.json("/api/assistant/status")
            info = self.json("/api/user/info")
        self.assertEqual(status["err"], "ok")
        self.assertTrue(status["assistant"]["enabled"])
        self.assertFalse(status["assistant"]["configured"])
        self.assertFalse(info["sys"]["ai_assistant_configured"])


class AssistantAdminSettingsTests(TestWithAdminUser):
    def test_admin_settings_validates_and_saves_assistant_options(self):
        settings = loader.get_settings()
        keys = (
            "ai_assistant_enabled",
            "ai_assistant_max_tool_calls",
            "ai_assistant_max_steps",
            "ai_assistant_context_turns",
        )
        originals = {key: settings.get(key) for key in keys}
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                with (
                    mock.patch.object(loader.SettingsLoader, "set_store_path", return_value=tmpdir),
                    mock.patch.dict(settings, {"nuxt_env_path": os.path.join(tmpdir, ".env")}),
                ):
                    valid = self.json(
                        "/api/admin/settings",
                        method="POST",
                        body=json.dumps(
                            {
                                "ai_assistant_enabled": True,
                                "ai_assistant_max_tool_calls": 5,
                                "ai_assistant_max_steps": 3,
                                "ai_assistant_context_turns": 4,
                            }
                        ),
                    )
                    self.assertEqual(valid["err"], "ok")
                    self.assertIs(settings["ai_assistant_enabled"], True)
                    self.assertEqual(settings["ai_assistant_max_tool_calls"], 5)
                    self.assertEqual(settings["ai_assistant_max_steps"], 3)
                    self.assertEqual(settings["ai_assistant_context_turns"], 4)

                    invalid_cases = [
                        ({"ai_assistant_enabled": "yes"}, "params.ai_assistant_enabled"),
                        ({"ai_assistant_max_tool_calls": 0}, "params.ai_assistant_max_tool_calls"),
                        ({"ai_assistant_max_tool_calls": 21}, "params.ai_assistant_max_tool_calls"),
                        ({"ai_assistant_max_steps": 11}, "params.ai_assistant_max_steps"),
                        ({"ai_assistant_context_turns": "abc"}, "params.ai_assistant_context_turns"),
                    ]
                    for payload, expected_err in invalid_cases:
                        with self.subTest(payload=payload):
                            response = self.json(
                                "/api/admin/settings",
                                method="POST",
                                body=json.dumps(payload),
                            )
                            self.assertEqual(response["err"], expected_err)
        finally:
            settings.update(originals)


class AssistantToolPermissionTests(TestWithUserLogin):
    def test_tool_ids_and_missing_books(self):
        ctx = self._ctx()
        for value in (True, 1.9, "1", 999999999):
            with self.assertRaises(ToolError):
                REGISTRY.get("set_reading_state").handler(ctx, {"book_id": value, "favorite": True})
            with self.assertRaises(ToolError):
                REGISTRY.get("batch_update_metadata").handler(ctx, {"book_ids": [value], "tags_add": ["x"]})

    def test_russian_groups(self):
        groups = REGISTRY.select_groups("Отправь на почту и измени название прочитанной книги")
        self.assertTrue({"reading", "metadata", "push"} <= groups)

    def test_queued_mail(self):
        ctx = mock.MagicMock()
        ctx.require_visible.return_value = 1
        target = ({"id": 1, "title": "Book"}, "reader@example.invalid", "epub", "book.epub")
        with mock.patch("webserver.services.library_tools._send_target", return_value=target):
            with mock.patch("webserver.services.mail.MailService.send_book") as send:
                result = REGISTRY.get("send_to_kindle").handler(ctx, {"book_id": 1})
        send.assert_called_once()
        self.assertEqual(result["status"], "queued")

    def test_socket_proxy(self):
        from pathlib import Path

        for name in ("dev", "server-side-render", "talebook"):
            text = (Path(__file__).resolve().parents[1] / "conf/nginx" / (name + ".conf")).read_text()
            block = text.split("location = /api/assistant/ws {")[1].split("}")[0]
            self.assertIn("proxy_http_version 1.1;", block)
            self.assertIn("proxy_set_header Upgrade $http_upgrade;", block)
            self.assertIn("proxy_set_header Connection $connection_upgrade;", block)
            self.assertIn("map $http_upgrade $connection_upgrade {", text)
            self.assertIn("proxy_buffering", block)
            self.assertIn("proxy_read_timeout 3600s;", block)

    def _ctx(self, user_id=1, user=None):
        app_settings = self.get_app().settings
        session = app_settings["SessionMaker"]()
        self.addCleanup(session.close)
        if user is None:
            user = session.get(Reader, user_id)
        return ToolContext(
            session=session,
            db=app_settings["legacy"],
            cache=app_settings["cache"],
            user=user,
            settings=dict(loader.get_settings()),
            site_url="http://127.0.0.1:8080",
        )

    def _mock_user(self, user_id=99, can_edit=True, can_delete=True, admin=False):
        user = mock.MagicMock()
        user.id = user_id
        user.extra = {}
        user.is_admin.return_value = admin
        user.can_edit.return_value = can_edit
        user.can_delete.return_value = can_delete
        user.can_push.return_value = True
        user.is_active.return_value = True
        return user

    def test_private_book_of_another_reader_is_hidden_from_tools(self):
        ctx = self._ctx(user=self._mock_user(user_id=1))
        title = ctx.db.get_metadata(BID_EPUB, index_is_id=True).title
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            with self.assertRaises(ToolError):
                REGISTRY.get("get_book").handler(ctx, {"book_id": BID_EPUB})
            with self.assertRaises(ToolError):
                REGISTRY.get("delete_book").impact(ctx, {"book_id": BID_EPUB})
            found = REGISTRY.get("search_books").handler(ctx, {"query": title, "limit": 20})
        self.assertNotIn(BID_EPUB, [book["id"] for book in found["books"]])

    def test_owner_or_admin_is_required_for_mutations(self):
        non_owner = self._ctx(user=self._mock_user(user_id=99))
        with temporary_book_scope(BID_EPUB, "public", collector_id=1):
            with self.assertRaises(ToolError):
                REGISTRY.get("update_book_metadata").handler(non_owner, {"book_id": BID_EPUB, "title": "x"})
            with self.assertRaises(ToolError):
                REGISTRY.get("delete_book").impact(non_owner, {"book_id": BID_EPUB})
            with self.assertRaises(ToolError):
                REGISTRY.get("batch_update_metadata").handler(non_owner, {"book_ids": [BID_EPUB], "tags_add": ["x"]})
            self.assertFalse(non_owner.can_manage(BID_EPUB))

            owner = self._ctx(user=self._mock_user(user_id=1))
            self.assertTrue(owner.can_manage(BID_EPUB))

    def test_reading_state_tool_uses_current_reader_and_visibility(self):
        ctx = self._ctx(user=self._mock_user(user_id=1))
        result = REGISTRY.get("get_reading_state").handler(ctx, {})
        self.assertIn("items", result)
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            with self.assertRaises(ToolError):
                REGISTRY.get("set_reading_state").handler(ctx, {"book_id": BID_EPUB, "favorite": True})

    def test_real_sensitive_tools_declare_confirmation_and_impact(self):
        for name in ("delete_book", "batch_update_metadata", "send_to_kindle"):
            spec = REGISTRY.get(name)
            self.assertTrue(spec.requires_confirmation, name)
            self.assertTrue(callable(spec.impact), name)
        self.assertTrue(REGISTRY.get("delete_book").destructive)
        self.assertTrue(REGISTRY.get("batch_update_metadata").bulk)

        from webserver.models import Item

        ctx = mock.MagicMock()
        ctx.require_visible.return_value = 1
        ctx.require_manage.return_value = 1
        ctx.user.can_edit.return_value = True
        ctx.user.can_delete.return_value = True
        ctx.user.extra = {}
        ctx.settings = {"ALLOW_GUEST_PUSH": True}
        ctx.db.get_data_as_dict.return_value = [{"id": 1, "title": "百年孤独"}]
        public_item = Item()
        public_item.scope = "public"
        private_item = Item()
        private_item.scope = "private"
        ctx.session.get.return_value = public_item
        with mock.patch("webserver.services.external_index.is_external_index_book", lambda session, book_id: False):
            delete_impact = REGISTRY.get("delete_book").impact(ctx, {"book_id": 1})
            self.assertIn("百年孤独", delete_impact)
            self.assertIn("回收站", delete_impact)
            self.assertNotIn("永久删除", delete_impact)
            ctx.session.get.return_value = private_item
            private_impact = REGISTRY.get("delete_book").impact(ctx, {"book_id": 1})
            self.assertIn("永久删除", private_impact)
            self.assertIn("无法恢复", private_impact)
        ctx.session.get.return_value = public_item
        with mock.patch("webserver.services.external_index.is_external_index_book", lambda session, book_id: True):
            external_impact = REGISTRY.get("delete_book").impact(ctx, {"book_id": 1})
            self.assertIn("永久删除", external_impact)

        ctx.db.get_data_as_dict.return_value = [
            {"id": 1, "title": "百年孤独"},
            {"id": 2, "title": "安徒生童话"},
        ]
        batch_impact = REGISTRY.get("batch_update_metadata").impact(ctx, {"book_ids": [1, 2], "tags_add": ["经典"]})
        self.assertIn("批量修改 2 本书", batch_impact)
        self.assertIn("经典", batch_impact)

        with tempfile.NamedTemporaryFile(delete=False) as temp:
            temp.write(b"book")
            temp_path = temp.name
        self.addCleanup(os.remove, temp_path)
        ctx.db.get_data_as_dict.return_value = [{"id": 1, "title": "百年孤独", "fmt_epub": temp_path}]
        send_impact = REGISTRY.get("send_to_kindle").impact(ctx, {"book_id": 1, "email": "reader@example.invalid"})
        self.assertIn("百年孤独", send_impact)
        self.assertIn("reader@example.invalid", send_impact)
        self.assertIn("EPUB", send_impact)

    def test_list_book_tools_reuses_enabled_text_transform_plugins(self):
        ctx = self._ctx(user=self._mock_user(user_id=1))
        ctx.session.rollback()
        with enabled_builtin_plugin("talebook.tool.zh-converter"):
            result = REGISTRY.get("list_book_tools").handler(ctx, {})
        keys = [tool["plugin_key"] for tool in result["tools"]]
        self.assertIn("talebook.tool.zh-converter", keys)
        self.assertEqual(result["total"], len(result["tools"]))


class AssistantWebSocketTests(TestWithUserLogin):
    def _origin(self):
        return self.get_url("/").rstrip("/")

    def _ws_url(self):
        return self.get_url("/api/assistant/ws").replace("http://", "ws://", 1)

    def _cookie(self, user_id=1, lt=None):
        settings = loader.get_settings()
        secret = settings["cookie_secret"]
        login_time = str(int(time.time()) if lt is None else lt)
        signed_uid = create_signed_value(secret, "user_id", str(user_id)).decode("ascii")
        signed_lt = create_signed_value(secret, "lt", login_time).decode("ascii")
        return "user_id=%s; lt=%s" % (signed_uid, signed_lt)

    async def _connect(self, cookie=None, origin=None, origin_value=None):
        headers = {"Origin": origin if origin is not None else (origin_value or self._origin())}
        if cookie:
            headers["Cookie"] = cookie
        return await websocket_connect(HTTPRequest(self._ws_url(), headers=headers))

    async def _read_json(self, ws, timeout=5):
        raw = await asyncio.wait_for(ws.read_message(), timeout=timeout)
        self.assertIsNotNone(raw, "websocket closed before expected event")
        return json.loads(raw)

    async def _read_until(self, ws, event_type, timeout=5):
        seen = []
        while True:
            event = await self._read_json(ws, timeout=timeout)
            seen.append(event)
            if event["type"] == event_type:
                return events_of(seen, event_type), seen

    def test_ws_handshake_rejects_unauthenticated_disabled_and_cross_origin(self):
        async def scenario():
            with read_settings():
                with self.assertRaises(HTTPClientError) as cm:
                    await self._connect(cookie=None)
                self.assertEqual(cm.exception.code, 401)

                with self.assertRaises(HTTPClientError) as cm:
                    await self._connect(cookie=self._cookie(), origin_value="http://evil.example")
                self.assertEqual(cm.exception.code, 403)

            with read_settings(ai_assistant_enabled=False):
                with self.assertRaises(HTTPClientError) as cm:
                    await self._connect(cookie=self._cookie())
                self.assertEqual(cm.exception.code, 403)

        self.io_loop.run_sync(scenario)

    def test_ws_chat_streams_delta_tool_status_and_supports_ping(self):
        calls = []

        async def fake_stream(settings, messages, tools, on_delta):
            calls.append({"messages": list(messages), "tools": [tool.name for tool in tools]})
            await on_delta("content", "你")
            await on_delta("content", "好")
            return "你好", []

        async def scenario():
            with read_settings(ai_assistant_max_tool_calls=4):
                with mock.patch.object(ai_assistant, "stream_model_chat", new=fake_stream):
                    ws = await self._connect(cookie=self._cookie())
                    try:
                        await ws.write_message(json.dumps({"type": "ping"}))
                        self.assertEqual(await self._read_json(ws), {"type": "pong"})

                        await ws.write_message(
                            json.dumps({"type": "chat", "message": "帮我找一本书《百年孤独》"}, ensure_ascii=False)
                        )
                        events = []
                        while True:
                            event = await self._read_json(ws)
                            events.append(event)
                            if event["type"] == "done":
                                break
                        self.assertEqual(events[0]["type"], "start")
                        deltas = [e for e in events if e["type"] == "delta"]
                        self.assertEqual("".join(e["content"] for e in deltas), "你好")
                        done = events[-1]
                        self.assertEqual(done["content"], "你好")
                        self.assertFalse(done["truncated"])
                        self.assertEqual(done["tool_calls"], 0)
                        self.assertEqual(calls[0]["tools"], ["search_books", "get_book"])
                        self.assertEqual(calls[0]["messages"][-1]["content"], "帮我找一本书《百年孤独》")
                    finally:
                        ws.close()

        self.io_loop.run_sync(scenario)

    def test_ws_retry_reuses_last_user_message_and_reset_clears_history(self):
        calls = []
        responses = ["第一次回答", "第二次回答", "重试回答"]

        async def fake_stream(settings, messages, tools, on_delta):
            calls.append([item for item in messages if item["role"] in ("user", "assistant")])
            content = responses[min(len(calls) - 1, len(responses) - 1)]
            await on_delta("content", content)
            return content, []

        async def chat(ws, payload, target_type="done"):
            await ws.write_message(json.dumps(payload, ensure_ascii=False))
            events = []
            while True:
                event = await self._read_json(ws)
                events.append(event)
                if event["type"] == target_type:
                    return events

        async def scenario():
            with read_settings():
                with mock.patch.object(ai_assistant, "stream_model_chat", new=fake_stream):
                    ws = await self._connect(cookie=self._cookie())
                    try:
                        first = await chat(ws, {"type": "chat", "message": "问题一"})
                        self.assertEqual(first[-1]["content"], "第一次回答")
                        await chat(ws, {"type": "chat", "message": "问题二"})
                        retry_events = await chat(ws, {"type": "retry"})
                        self.assertEqual(retry_events[-1]["content"], "重试回答")
                        self.assertEqual(
                            [item["content"] for item in calls[2]],
                            ["问题一", "第一次回答", "问题二"],
                        )
                        self.assertEqual(calls[2][-1]["role"], "user")
                        self.assertEqual(calls[2][-1]["content"], "问题二")

                        reset_events = await chat(ws, {"type": "reset"}, target_type="reset")
                        self.assertEqual(reset_events[-1], {"type": "reset"})
                        next_events = await chat(ws, {"type": "chat", "message": "新问题"})
                        self.assertEqual(next_events[-1]["content"], "重试回答")
                        self.assertEqual([item["content"] for item in calls[3]], ["新问题"])
                    finally:
                        ws.close()

        self.io_loop.run_sync(scenario)

    def test_ws_returns_explicit_errors_for_invalid_messages_and_busy_turn(self):
        release_holder = {}

        async def fake_stream(settings, messages, tools, on_delta):
            event = release_holder.get("event")
            while event is not None and not event.is_set():
                await asyncio.sleep(0.01)
            return "完成", []

        async def scenario():
            release_holder["event"] = asyncio.Event()
            release = release_holder["event"]
            with read_settings():
                with mock.patch.object(ai_assistant, "stream_model_chat", new=fake_stream):
                    ws = await self._connect(cookie=self._cookie())
                    try:
                        await ws.write_message("not json")
                        error = await self._read_json(ws)
                        self.assertEqual(error["type"], "error")
                        self.assertEqual(error["code"], "assistant.invalid")

                        await ws.write_message(json.dumps({"type": "unknown"}))
                        error = await self._read_json(ws)
                        self.assertEqual(error["code"], "assistant.invalid")

                        await ws.write_message(json.dumps({"type": "retry"}))
                        error = await self._read_json(ws)
                        self.assertEqual(error["code"], "assistant.invalid")

                        await ws.write_message(json.dumps({"type": "chat", "message": "   "}))
                        error = await self._read_json(ws)
                        self.assertEqual(error["code"], "assistant.invalid")

                        await ws.write_message(json.dumps({"type": "chat", "message": "长任务"}))
                        await self._read_until(ws, "start")
                        await ws.write_message(json.dumps({"type": "chat", "message": "并发消息"}))
                        # 并发消息时先读到的可能是 start/done 前的 busy 错误；这里只校验最终 error 事件存在。
                        events = []
                        while True:
                            event = await self._read_json(ws)
                            events.append(event)
                            if event["type"] == "error" and event["code"] == "assistant.busy":
                                break
                        self.assertTrue(any(e["code"] == "assistant.busy" for e in events))
                        release.set()
                        done = await self._read_until(ws, "done")
                        self.assertEqual(done[0][0]["content"], "完成")
                    finally:
                        release.set()
                        ws.close()

        self.io_loop.run_sync(scenario)

    def test_ws_unconfigured_model_returns_error_without_external_request(self):
        async def scenario():
            with read_settings(ai_api_url=DEFAULT_URL, ai_api_key="", ai_model="gpt-3.5-turbo"):
                with mock.patch.object(ai_assistant, "stream_model_chat", new=mock.AsyncMock()) as stream:
                    ws = await self._connect(cookie=self._cookie())
                    try:
                        await ws.write_message(json.dumps({"type": "chat", "message": "你好"}))
                        event = await self._read_json(ws)
                        self.assertEqual(event["type"], "error")
                        self.assertEqual(event["code"], "assistant.unconfigured")
                        self.assertNotIn(DEFAULT_URL, json.dumps(event, ensure_ascii=False))
                        stream.assert_not_awaited()
                    finally:
                        ws.close()

        self.io_loop.run_sync(scenario)

    def _run_confirmation_case(self, approved):
        executed = []
        registry = make_registry(
            lambda _ctx, args: executed.append(args) or {"deleted": args["book_id"]},
            name="delete_book",
            requires_confirmation=True,
            destructive=True,
            impact=lambda _ctx, args: "将永久删除书籍 ID=%d，删除后无法恢复。" % args["book_id"],
        )
        turns = [
            ("", [{"id": "c1", "name": "delete_book", "arguments": '{"book_id": 1}'}]),
            ("已取消" if not approved else "已完成", []),
        ]
        stream, _calls = make_model(turns)

        async def scenario():
            with read_settings():
                with mock.patch.object(ai_assistant, "DEFAULT_REGISTRY", registry):
                    with mock.patch.object(ai_assistant, "stream_model_chat", new=stream):
                        ws = await self._connect(cookie=self._cookie())
                        try:
                            await ws.write_message(json.dumps({"type": "chat", "message": "删除这本书"}))
                            confirmations, seen = await self._read_until(ws, "confirmation_required")
                            confirmation = confirmations[0]
                            self.assertEqual(confirmation["tool"], "delete_book")
                            self.assertTrue(confirmation["destructive"])
                            self.assertIn("永久删除", confirmation["impact"])
                            await ws.write_message(
                                json.dumps(
                                    {
                                        "type": "confirm",
                                        "request_id": confirmation["request_id"],
                                        "approved": approved,
                                    }
                                )
                            )
                            done = await self._read_until(ws, "done")
                            self.assertEqual(
                                done[0][0]["content"],
                                "已完成" if approved else "已取消",
                            )
                            statuses = [event["status"] for event in seen + done[1] if event["type"] == "tool_status"]
                            if approved:
                                self.assertEqual(executed, [{"book_id": 1}])
                                self.assertIn("running", statuses)
                                self.assertIn("done", statuses)
                            else:
                                self.assertEqual(executed, [])
                                self.assertIn("cancelled", statuses)
                                self.assertNotIn("running", statuses)
                        finally:
                            ws.close()

        self.io_loop.run_sync(scenario)

    def test_ws_confirmation_flow_approves_tool_execution(self):
        self._run_confirmation_case(approved=True)

    def test_ws_confirmation_flow_cancels_tool_execution(self):
        self._run_confirmation_case(approved=False)

    def test_ws_closes_when_login_expires(self):
        async def scenario():
            with read_settings():
                ws = await self._connect(cookie=self._cookie())
                try:
                    with mock.patch("webserver.handlers.assistant.demo_mode.can_login", return_value=False):
                        closed = await asyncio.wait_for(ws.read_message(), timeout=4.5)
                    self.assertIsNone(closed)
                    self.assertEqual(ws.close_code, 4401)
                finally:
                    ws.close()

        self.io_loop.run_sync(scenario)

    def test_ws_closes_when_module_is_disabled(self):
        async def scenario():
            settings = loader.get_settings()
            with read_settings():
                ws = await self._connect(cookie=self._cookie())
                try:
                    settings["ai_assistant_enabled"] = False
                    closed = await asyncio.wait_for(ws.read_message(), timeout=4.5)
                    self.assertIsNone(closed)
                    self.assertEqual(ws.close_code, 4403)
                finally:
                    settings["ai_assistant_enabled"] = True
                    ws.close()

        self.io_loop.run_sync(scenario)


def events_of(events, event_type):
    return [event for event in events if event["type"] == event_type]


class AssistantSignOutTests(TestWithUserLogin):
    def test_sign_out_endpoint_closes_active_assistant_sockets(self):
        from webserver.handlers.assistant import _ACTIVE_SOCKETS, register_assistant_socket

        handler = mock.MagicMock()
        handler._reader_id = 1
        register_assistant_socket(handler)
        self.addCleanup(lambda: _ACTIVE_SOCKETS.pop(1, None))

        data = self.json("/api/user/sign_out")

        self.assertEqual(data["err"], "ok")
        handler._close_with.assert_called_once()
        self.assertEqual(handler._close_with.call_args[0][0], 4401)
        self.assertNotIn(1, _ACTIVE_SOCKETS)

    def test_sign_out_endpoint_keeps_other_readers_sockets(self):
        from webserver.handlers.assistant import _ACTIVE_SOCKETS, register_assistant_socket

        other = mock.MagicMock()
        other._reader_id = 2
        register_assistant_socket(other)
        self.addCleanup(lambda: _ACTIVE_SOCKETS.pop(2, None))

        data = self.json("/api/user/sign_out")

        self.assertEqual(data["err"], "ok")
        other._close_with.assert_not_called()
        self.assertIn(2, _ACTIVE_SOCKETS)
