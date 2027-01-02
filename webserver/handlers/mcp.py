#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""HTTP entry points for the account-bound MCP tool interface."""

import logging
import traceback

import tornado.escape
from sqlalchemy.exc import IntegrityError

from webserver import demo_mode, loader
from webserver.base_path import BASE_PATH
from webserver.handlers.base import BaseHandler, auth, js, reader_identity_error
from webserver.handlers.captcha import check_captcha
from webserver.i18n import _
from webserver.mcp import protocol, tokens, tools
from webserver.mcp.security import redact_text
from webserver.models import Reader, is_duplicate_key_error
from webserver.version import VERSION


CONF = loader.get_settings()
MAX_MCP_BODY_BYTES = 128 * 1024
MAX_BATCH_SIZE = 20


def _disabled_payload():
    return {"err": "mcp.disabled", "msg": _("MCP 功能未启用")}


class McpBearerHandler(BaseHandler):
    """Resolve the request identity from an account-bound Bearer token."""

    allow_cookie_fallback = False

    def _bearer_token(self):
        header = self.request.headers.get("Authorization", "")
        if isinstance(header, bytes):
            header = header.decode("utf-8", "ignore")
        if not isinstance(header, str) or header[:7].lower() != "bearer ":
            return ""
        return header[7:].strip()

    def _has_bearer(self):
        header = self.request.headers.get("Authorization", "")
        if isinstance(header, bytes):
            header = header.decode("utf-8", "ignore")
        return isinstance(header, str) and header[:7].lower() == "bearer "

    def _resolve_bearer(self):
        if hasattr(self, "_mcp_reader_resolved"):
            return self._mcp_reader
        self._mcp_reader_resolved = True
        self._mcp_reader = None
        if not protocol.mcp_enabled():
            return None
        raw_token = self._bearer_token()
        if not raw_token:
            return None
        token = tokens.authenticate(self.session, raw_token)
        if token is None:
            return None
        reader = self.session.get(Reader, token.reader_id)
        if reader is None or not reader.can_login() or not demo_mode.can_login(CONF, reader):
            return None
        self._mcp_reader = reader
        return reader

    def get_current_user(self):
        if self.allow_cookie_fallback and not self._has_bearer():
            return super().get_current_user()
        reader = self._resolve_bearer()
        self.admin_user = reader if reader is not None and reader.is_admin() else None
        return reader

    def user_id(self):
        if self.allow_cookie_fallback and not self._has_bearer():
            return super().user_id()
        reader = self._resolve_bearer()
        return reader.id if reader else None


class McpEndpoint(McpBearerHandler):
    @js
    async def post(self):
        if not protocol.mcp_enabled():
            self.set_status(403)
            return {
                **protocol.rpc_error(None, -32002, "MCP disabled", err_code="mcp.disabled"),
                "msg": _("MCP 功能未启用"),
            }
        if self.current_user is None:
            self.set_status(401)
            self.set_header("WWW-Authenticate", "Bearer")
            return protocol.rpc_error(None, -32001, "Unauthorized", err_code="mcp.unauthorized")

        body = self.request.body or b""
        if len(body) > MAX_MCP_BODY_BYTES:
            self.set_status(413)
            return protocol.rpc_error(None, -32600, "Request too large", err_code="params.too_large")
        try:
            payload = tornado.escape.json_decode(body)
        except Exception:
            self.set_status(400)
            return protocol.rpc_error(None, -32700, "Parse error", err_code="mcp.invalid_json")

        method = payload.get("method") if isinstance(payload, dict) else "batch"
        params = payload.get("params") if isinstance(payload, dict) else None
        tool_name = params.get("name") if isinstance(params, dict) else None
        logging.info(
            "MCP request: user=%s method=%s tool=%s",
            self.user_id(),
            redact_text(str(method)[:80]).replace("\r", " ").replace("\n", " ") if isinstance(method, str) else "unknown",
            redact_text(str(tool_name)[:80]).replace("\r", " ").replace("\n", " ") if isinstance(tool_name, str) else "-",
        )

        if isinstance(payload, list):
            if not payload or len(payload) > MAX_BATCH_SIZE:
                self.set_status(400)
                return protocol.rpc_error(None, -32600, "Invalid Request", err_code="mcp.invalid_request")
            responses = []
            try:
                for item in payload:
                    response = await protocol.dispatch(self, item)
                    if response is not None:
                        responses.append(response)
            except Exception:
                logging.error("MCP batch error: %s", redact_text(traceback.format_exc()))
                return protocol.rpc_error(None, -32603, "Internal error", err_code="mcp.internal")
            if not responses:
                self.set_status(202)
                self.finish()
                return None
            if protocol.serialized_size(responses) > protocol.MAX_RESPONSE_BYTES:
                responses = [protocol.rpc_error(None, -32603, "Response too large", err_code="mcp.response_too_large")]
            self.set_header("Content-Type", "application/json; charset=UTF-8")
            self.write(tornado.escape.json_encode(responses))
            self.finish()
            return None

        try:
            response = await protocol.dispatch(self, payload)
        except Exception:
            logging.error("MCP dispatch error: %s", redact_text(traceback.format_exc()))
            return protocol.rpc_error(
                payload.get("id") if isinstance(payload, dict) else None,
                -32603,
                "Internal error",
                err_code="mcp.internal",
            )
        if response is None:
            self.set_status(202)
            self.finish()
            return None
        return protocol.guard_response(response)


class McpHealth(BaseHandler):
    @js
    def get(self):
        if not protocol.mcp_enabled():
            return {**_disabled_payload(), "enabled": False}
        return {
            "err": "ok",
            "status": "ok",
            "enabled": True,
            "name": "talebook-mcp",
            "version": VERSION,
            "protocol_versions": list(protocol.SUPPORTED_PROTOCOL_VERSIONS),
            "tool_count": len(tools.tool_descriptors()),
        }


class McpUsage(McpBearerHandler):
    allow_cookie_fallback = True

    @js
    def get(self):
        if not protocol.mcp_enabled():
            return _disabled_payload()
        if self.current_user is None:
            return {"err": "user.need_login", "msg": _("请先登录")}
        host = self.request.headers.get("Host", self.request.host)
        origin = "%s://%s" % (self.request.protocol, host)
        endpoint_path = (BASE_PATH.rstrip("/") + "/api/mcp") if BASE_PATH else "/api/mcp"
        endpoint_url = origin + endpoint_path
        placeholder = "<YOUR_MCP_TOKEN>"
        client_config = {
            "mcpServers": {
                "talebook": {
                    "type": "http",
                    "url": endpoint_url,
                    "headers": {"Authorization": "Bearer %s" % placeholder},
                }
            }
        }
        return {
            "err": "ok",
            "enabled": True,
            "transport": "streamable-http",
            "endpoint": endpoint_url,
            "authorization": "Authorization: Bearer %s" % placeholder,
            "client_config_example": client_config,
            "curl_example": (
                "curl -X POST '%s' -H 'Content-Type: application/json' "
                "-H 'Authorization: Bearer %s' "
                '-d \'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}\''
            )
            % (endpoint_url, placeholder),
            "token_endpoints": {
                "auth": (BASE_PATH.rstrip("/") + "/api/mcp/auth"),
                "list_or_create": endpoint_path.replace("/api/mcp", "/api/mcp/token"),
                "revoke": endpoint_path.replace("/api/mcp", "/api/mcp/token") + "/<id>",
            },
            "health_endpoint": endpoint_path + "/health",
            "tools": [
                {
                    "name": tool["name"],
                    "description": tool["description"],
                }
                for tool in tools.tool_descriptors()
            ],
            "notes": [
                "使用 /api/mcp/token 为当前账号创建访问令牌，明文仅在创建时返回一次。",
                "管理员可创建 static 长期令牌；普通读者和 /api/mcp/auth 登录换取的是有期限的 session 令牌。",
                "令牌绑定账号，所有工具都会按该账号重新校验书籍可见性与读写权限。",
            ],
        }


def _read_json_object(handler):
    raw = handler.request.body or b""
    if not raw.strip():
        return {}
    try:
        data = tornado.escape.json_decode(raw)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


class McpTokenHandler(BaseHandler):
    @js
    @auth
    def get(self, token_id=None):
        if not protocol.mcp_enabled():
            return _disabled_payload()
        token_list = tokens.list_tokens(self.session, self.current_user.id)
        return {"err": "ok", "tokens": [tokens.serialize_token(token) for token in token_list]}

    @js
    @auth
    def post(self, token_id=None):
        if not protocol.mcp_enabled():
            return _disabled_payload()
        if token_id is not None:
            return {"err": "params.invalid", "msg": _("请使用 DELETE 吊销令牌")}
        data = _read_json_object(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("参数错误")}
        try:
            raw_token, token = tokens.create_token(
                self.session,
                self.current_user,
                kind=data.get("kind", "session"),
                name=data.get("name", ""),
                expires_in_days=data.get("expires_in_days"),
            )
        except tokens.TokenError as error:
            return {"err": error.code, "msg": error.message}
        return {
            "err": "ok",
            "msg": _("令牌创建成功，请妥善保存，明文不会再次显示"),
            "token": raw_token,
            "token_type": "Bearer",
            "token_info": tokens.serialize_token(token),
        }

    @js
    @auth
    def delete(self, token_id=None):
        if not protocol.mcp_enabled():
            return _disabled_payload()
        if token_id is None:
            data = _read_json_object(self)
            if data is None:
                return {"err": "params.invalid", "msg": _("参数错误")}
            token_id = data.get("id")
        if token_id is None:
            token_id = self.get_argument("id", None)
        if token_id is None:
            return {"err": "params.invalid", "msg": _("缺少令牌 ID")}
        token = tokens.revoke_token(self.session, self.current_user.id, token_id)
        if token is None:
            return {"err": "params.token.invalid", "msg": _("令牌不存在")}
        return {"err": "ok", "msg": _("令牌已吊销"), "token_info": tokens.serialize_token(token)}


class McpAuth(BaseHandler):
    @js
    def post(self):
        if not protocol.mcp_enabled():
            return _disabled_payload()
        passed, msg = check_captcha(self, "login")
        if not passed:
            return {"err": "captcha.invalid", "msg": msg}

        data = _read_json_object(self)
        if data is None:
            data = {
                "username": self.get_argument("username", ""),
                "password": self.get_argument("password", ""),
            }
        username = data.get("username")
        password = data.get("password")
        if not isinstance(username, str) or not isinstance(password, str):
            username = self.get_argument("username", "")
            password = self.get_argument("password", "")
        username = username.strip().lower()
        password = password.strip()
        if not username or not password:
            return {"err": "params.invalid", "msg": _("用户名或密码错误")}

        user = self.session.query(Reader).filter(Reader.username == username).first()
        if not user and demo_mode.is_demo_mode(CONF) and username == demo_mode.demo_username(CONF):
            try:
                user = demo_mode.ensure_demo_account(CONF, self.session)
            except IntegrityError as error:
                if not is_duplicate_key_error(error):
                    raise
                return reader_identity_error("email")
        if not user:
            return {"err": "params.no_user", "msg": _("无此用户")}
        if not demo_mode.can_login(CONF, user):
            return {"err": "demo.account_only", "msg": _("演示模式仅允许指定账号登录")}
        if user.get_secure_password(password) != user.password:
            return {"err": "params.invalid", "msg": _("用户名或密码错误")}
        if not user.can_login():
            return {"err": "permission", "msg": _("无权登录")}

        if not demo_mode.is_demo_restricted(CONF, user) and user.migrate_password(password):
            user.save()
            logging.info("MCP auth migrated password for user id=%s", user.id)

        try:
            raw_token, token = tokens.create_token(
                self.session,
                user,
                kind="session",
                name=data.get("name", "mcp-auth"),
                expires_in_days=data.get("expires_in_days"),
            )
        except tokens.TokenError as error:
            return {"err": error.code, "msg": error.message}
        return {
            "err": "ok",
            "msg": "ok",
            "token": raw_token,
            "token_type": "Bearer",
            "token_info": tokens.serialize_token(token),
        }


def routes():
    return [
        (r"/api/mcp/health", McpHealth),
        (r"/api/mcp/usage", McpUsage),
        (r"/api/mcp/auth", McpAuth),
        (r"/api/mcp/token", McpTokenHandler),
        (r"/api/mcp/token/([0-9]+)", McpTokenHandler),
        (r"/api/mcp", McpEndpoint),
    ]
