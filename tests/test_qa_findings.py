# -*- coding: UTF-8 -*-
"""QA Findings（TB-708 PR #1240 修复项）的回归测试。"""

import asyncio
import re
from pathlib import Path
from unittest import mock

import pytest

from webserver.services import ai_assistant
from webserver.services.ai_assistant import AssistantError, _parse_completion_json, stream_model_chat
from webserver.services import library_tools
from webserver.services.library_tools import ToolError, _impact_delete, batch_update_metadata
from webserver.handlers.assistant import close_user_assistant_sockets, register_assistant_socket
from webserver.services.book_push import record_book_push
from webserver.models import Item, PluginConnection, PluginInstallation, PluginSecret
from webserver.services.plugin_secrets import SecretCipher


# ---------------------------------------------------------------------------
# 1. 模型返回 2xx 但空内容 / error 的 JSON 时必须报错
# ---------------------------------------------------------------------------

def test_parse_completion_json_rejects_error_payload():
    with pytest.raises(AssistantError) as exc:
        _parse_completion_json('{"error": {"message": "boom"}}')
    assert exc.value.code == "assistant.model_failed"
    assert exc.value.retryable is True


def test_parse_completion_json_rejects_empty_choices():
    with pytest.raises(AssistantError):
        _parse_completion_json('{"choices": []}')


def test_parse_completion_json_rejects_empty_content():
    with pytest.raises(AssistantError):
        _parse_completion_json('{"choices": [{"message": {"content": ""}}]}')


def test_parse_completion_json_rejects_non_dict_payload():
    with pytest.raises(AssistantError):
        _parse_completion_json('[1, 2, 3]')


def test_parse_completion_json_accepts_real_content():
    content, tool_calls = _parse_completion_json('{"choices": [{"message": {"content": "hi"}}]}')
    assert content == "hi"
    assert tool_calls == []


# ---------------------------------------------------------------------------
# stream_model_chat：SSE 只有 [DONE]、或非 SSE 空/error JSON 也必须抛 AssistantError
# ---------------------------------------------------------------------------

class _FakeResponse:
    def __init__(self, code, body=None):
        self.code = code
        self.body = body


class _FakeAsyncHTTPClient:
    def __init__(self, chunks):
        self._chunks = list(chunks)

    async def fetch(self, request, streaming_callback=None, raise_error=False):
        for chunk in self._chunks:
            if streaming_callback is not None:
                streaming_callback(chunk)
        return _FakeResponse(200, None)


def _noop_delta(channel, text):
    return None


def _stream_settings():
    return {"ai_api_url": "http://127.0.0.1:9/v1/chat/completions", "ai_api_key": ""}


def _run_stream(chunks):
    client = _FakeAsyncHTTPClient(chunks)
    with mock.patch.object(ai_assistant, "AsyncHTTPClient", lambda: client):
        return asyncio.run(
            stream_model_chat(_stream_settings(), [], [], _noop_delta)
        )


def test_stream_model_chat_raises_on_sse_done_only():
    with pytest.raises(AssistantError) as exc:
        _run_stream([b"data: [DONE]\n\n"])
    assert exc.value.code == "assistant.model_failed"


def test_stream_model_chat_raises_on_non_sse_json_error():
    with pytest.raises(AssistantError):
        _run_stream([b'{"error": {"message": "boom"}}\n'])


def test_stream_model_chat_raises_on_non_sse_empty_choices():
    with pytest.raises(AssistantError):
        _run_stream([b'{"choices": []}\n'])


def test_stream_model_chat_raises_on_non_sse_empty_content():
    with pytest.raises(AssistantError):
        _run_stream([b'{"choices": [{"message": {"content": ""}}]}\n'])


def test_stream_model_chat_accepts_real_json_content():
    content, tool_calls = _run_stream([b'{"choices": [{"message": {"content": "hi"}}]}\n'])
    assert content == "hi"
    assert tool_calls == []


# ---------------------------------------------------------------------------
# 2. 插件中心配置解析（talebook.meta.ai 实例连接）
# ---------------------------------------------------------------------------

def _plugin_records():
    installation = PluginInstallation(
        plugin_key="talebook.meta.ai",
        enabled=True,
        status="active",
        config={"api_url": "https://plugin.example/v1", "model": "plugin-model", "use_thinking": True},
    )
    connection = PluginConnection(
        installation_id=installation.id,
        owner_type="instance",
        owner_id=0,
        role="default",
        enabled=True,
        config={},
        secret_id=None,
    )
    return installation, connection


def _mock_session(installation, connection):
    session = mock.MagicMock()

    def query(model):
        q = mock.MagicMock()
        if model is PluginInstallation:
            q.filter.return_value.first.return_value = installation
        else:
            q.filter.return_value.first.return_value = connection
        return q

    session.query.side_effect = query
    return session


def test_resolve_ai_config_prefers_plugin_connection_config():
    installation, connection = _plugin_records()
    session = _mock_session(installation, connection)
    effective = ai_assistant.resolve_ai_config({}, session)
    assert effective["ai_api_url"] == "https://plugin.example/v1"
    assert effective["ai_model"] == "plugin-model"
    assert effective["ai_use_thinking"] is True
    assert effective["ai_api_key"] == ""


def test_resolve_ai_config_decrypts_connection_secret():
    cipher = SecretCipher({"PLUGIN_SECRET_KEY": "test-key"})
    secret = PluginSecret(
        owner_type="instance",
        owner_id=0,
        key_id=cipher.key_id,
        ciphertext=cipher.encrypt({"api_key": "sk-test"}),
    )
    installation, connection = _plugin_records()
    connection.secret_id = 1
    session = _mock_session(installation, connection)
    session.get.return_value = secret
    effective = ai_assistant.resolve_ai_config({"PLUGIN_SECRET_KEY": "test-key"}, session)
    assert effective["ai_api_key"] == "sk-test"


# ---------------------------------------------------------------------------
# 3. 退出登录时应主动关闭该读者的助手连接
# ---------------------------------------------------------------------------

def test_close_user_assistant_sockets_closes_registered_handlers():
    handler = mock.MagicMock()
    handler._reader_id = 7
    register_assistant_socket(handler)
    closed = close_user_assistant_sockets(7)
    assert closed == 1
    handler._close_with.assert_called_once()
    code = handler._close_with.call_args[0][0]
    assert code == 4401


# ---------------------------------------------------------------------------
# 4. 删除确认文案必须与实际删除路径一致
# ---------------------------------------------------------------------------

def _impact_ctx(item=None):
    ctx = mock.MagicMock()
    ctx.require_visible.side_effect = lambda book_id: book_id
    ctx.user.can_edit.return_value = True
    ctx.user.can_delete.return_value = True
    ctx.can_manage.return_value = True
    ctx.session.get.return_value = item
    return ctx


def _impact_book_rows(_ctx, _ids):
    return {1: {"title": "T"}}


def test_impact_delete_copy_for_private_book():
    item = Item()
    item.scope = "private"
    ctx = _impact_ctx(item=item)
    with mock.patch.object(library_tools, "_book_rows", _impact_book_rows):
        message = _impact_delete(ctx, {"book_id": 1})
    assert "将永久删除" in message
    assert "无法恢复" in message


def test_impact_delete_copy_for_public_book_moves_to_trash():
    item = Item()
    item.scope = "public"
    ctx = _impact_ctx(item=item)
    with mock.patch.object(library_tools, "_book_rows", _impact_book_rows), \
            mock.patch("webserver.services.external_index.is_external_index_book", lambda session, book_id: False):
        message = _impact_delete(ctx, {"book_id": 1})
    assert "回收站" in message
    assert "无法恢复" not in message


# ---------------------------------------------------------------------------
# 5. batch_update_metadata 混合有效/无效 ID 不得产生部分写入
# ---------------------------------------------------------------------------

def test_batch_update_metadata_rejects_missing_id_without_partial_write():
    ctx = mock.MagicMock()
    ctx.require_manage.side_effect = lambda book_id: book_id
    with mock.patch.object(library_tools, "_book_rows", lambda ctx, ids: {1: {"tags": []}}), \
            mock.patch.object(library_tools, "_apply_metadata") as apply_meta:
        with pytest.raises(ToolError):
            batch_update_metadata(ctx, {"book_ids": [1, 999], "tags_add": ["x"]})
        apply_meta.assert_not_called()


# ---------------------------------------------------------------------------
# 6. record_book_push：send_to_kindle 与页面推送共用同一写入
# ---------------------------------------------------------------------------

def test_record_book_push_writes_history_and_count():
    user = mock.MagicMock()
    user.extra = None
    session = mock.MagicMock()
    cache = mock.MagicMock()
    item = mock.MagicMock(spec=Item)
    item.count_download = 0
    session.query.return_value.filter.return_value.one.return_value = item
    book = {"id": 5, "title": "T"}
    record_book_push(session, {}, user, cache, book, count_download=1)
    assert user.save.called
    assert item.count_download == 1
    assert item.save.called
    history = user.extra["push_history"]
    assert history[0]["id"] == 5
    assert history[0]["title"] == "T"


# ---------------------------------------------------------------------------
# 7. Nginx 配置：WebSocket 升级头与超时
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("conf", [
    "conf/nginx/talebook.conf",
    "conf/nginx/server-side-render.conf",
    "conf/nginx/dev.conf",
    "docker/windows/nginx.conf",
])
def test_nginx_ws_location_sets_upgrade_headers(conf):
    path = Path(__file__).resolve().parents[1] / conf
    text = path.read_text(encoding="utf-8")
    assert "location = /api/assistant/ws" in text
    assert "proxy_http_version 1.1" in text
    assert "proxy_set_header Upgrade $http_upgrade" in text
    assert "proxy_set_header Connection $connection_upgrade" in text
    assert re.search(r"proxy_buffering\s+off", text)
    assert "proxy_read_timeout 3600s" in text
