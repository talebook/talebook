"""Minimal MCP JSON-RPC 2.0 dispatcher for Talebook tools."""

import json

import tornado.escape

from webserver import loader
from webserver.mcp import tools
from webserver.version import VERSION


CONF = loader.get_settings()

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_RESPONSE_BYTES = 256 * 1024
MAX_TOOL_RESULT_BYTES = MAX_RESPONSE_BYTES - 1024
MAX_STRING_LENGTH = 4096
MAX_COLLECTION_ITEMS = 200
MAX_NESTING_DEPTH = 8
TOO_LARGE_PAYLOAD = {
    "err": "mcp.response_too_large",
    "msg": "工具结果超过大小限制，请缩小查询范围后重试",
    "limit_bytes": MAX_RESPONSE_BYTES,
}


def mcp_enabled(conf=None):
    conf = CONF if conf is None else conf
    return conf.get("AI_ENABLED", False) is True


def rpc_result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def rpc_error(request_id, code, message, *, err_code=None, data=None):
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    response = {"jsonrpc": "2.0", "id": request_id, "error": error}
    if err_code:
        response["err"] = err_code
    return response


def serialized_size(value):
    """Size of the JSON body Tornado will write (ensure_ascii=True)."""
    return len(tornado.escape.json_encode(value).encode("utf-8"))


def _truncate_value(value, depth=0):
    if isinstance(value, str):
        if len(value) <= MAX_STRING_LENGTH:
            return value
        return value[:MAX_STRING_LENGTH] + "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, dict):
        if depth >= MAX_NESTING_DEPTH:
            return {}
        items = list(value.items())[:MAX_COLLECTION_ITEMS]
        return {str(key)[:200]: _truncate_value(item, depth + 1) for key, item in items}
    if isinstance(value, (list, tuple)):
        if depth >= MAX_NESTING_DEPTH:
            return []
        return [_truncate_value(item, depth + 1) for item in value[:MAX_COLLECTION_ITEMS]]
    return str(value)[:MAX_STRING_LENGTH]


def _make_tool_result(payload):
    is_error = isinstance(payload, dict) and payload.get("err") not in (None, "ok")
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": is_error,
    }


def _tool_result_size(result):
    return serialized_size({"jsonrpc": "2.0", "id": 0, "result": result})


def bounded_tool_result(payload):
    result = _make_tool_result(payload)
    if _tool_result_size(result) <= MAX_TOOL_RESULT_BYTES:
        return result
    result = _make_tool_result(_truncate_value(payload))
    if _tool_result_size(result) <= MAX_TOOL_RESULT_BYTES:
        return result
    return _make_tool_result(dict(TOO_LARGE_PAYLOAD))


def initialize_result(params):
    requested = params.get("protocolVersion") if isinstance(params, dict) else None
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "talebook-mcp", "version": VERSION},
        "instructions": (
            "Talebook MCP 工具接口。使用 Authorization: Bearer <令牌> 调用 /api/mcp。"
            "所有工具都按令牌绑定的读者账号校验书籍可见性与读写权限。"
        ),
    }


def guard_response(response):
    if response is not None and serialized_size(response) > MAX_RESPONSE_BYTES:
        return rpc_error(
            None,
            -32603,
            "Response too large",
            err_code="mcp.response_too_large",
        )
    return response


def _normalize_request_id(value):
    if isinstance(value, str) and len(value) > 128:
        return value[:128]
    if isinstance(value, (dict, list)):
        return None
    return value


async def dispatch(handler, request):
    """Handle one JSON-RPC request; return response dict or None for notifications."""
    if not isinstance(request, dict):
        return rpc_error(None, -32600, "Invalid Request", err_code="mcp.invalid_request")
    request_id = _normalize_request_id(request.get("id"))
    method = request.get("method")
    params = request.get("params")
    if params is None:
        params = {}

    if "id" not in request:
        # JSON-RPC notifications (including notifications/initialized) have no response body.
        return None
    if not isinstance(method, str) or not method:
        return rpc_error(request_id, -32600, "Invalid Request", err_code="mcp.invalid_request")
    if method == "initialize":
        return guard_response(rpc_result(request_id, initialize_result(params)))
    if method == "ping":
        return guard_response(rpc_result(request_id, {}))
    if method == "tools/list":
        if not isinstance(params, dict):
            return rpc_error(request_id, -32602, "Invalid params", err_code="params.invalid")
        return guard_response(rpc_result(request_id, {"tools": tools.tool_descriptors()}))
    if method == "tools/call":
        if not isinstance(params, dict):
            return rpc_error(request_id, -32602, "Invalid params", err_code="params.invalid")
        name = params.get("name")
        arguments = params.get("arguments", {})
        try:
            payload = await tools.call_tool(handler, name, arguments)
        except tools.ToolError as error:
            if error.code == "mcp.tool.unknown":
                return rpc_error(request_id, -32602, error.message, err_code=error.code)
            payload = {"err": error.code, "msg": error.message}
        return guard_response(rpc_result(request_id, bounded_tool_result(payload)))
    return rpc_error(request_id, -32601, "Method not found", err_code="mcp.method.not_found")
