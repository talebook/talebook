"""Account-bound bearer tokens used by the MCP tool interface."""

import datetime
import hashlib
import logging
import secrets

from webserver.models import McpToken, Reader


TOKEN_PREFIX = "tbmcp_"
TOKEN_KINDS = ("session", "static")
SESSION_DEFAULT_DAYS = 30
SESSION_MAX_DAYS = 365
MAX_TOKEN_LENGTH = 200


class TokenError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def token_hash(raw_token):
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _generate_token():
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def _format_datetime(value):
    return value.isoformat() if value else None


def serialize_token(token):
    now = datetime.datetime.now()
    expired = bool(token.expires_at and token.expires_at <= now)
    return {
        "id": token.id,
        "name": token.name or "",
        "kind": token.kind,
        "token_prefix": token.token_prefix,
        "expires_at": _format_datetime(token.expires_at),
        "revoked_at": _format_datetime(token.revoked_at),
        "create_time": _format_datetime(token.create_time),
        "last_used_at": _format_datetime(token.last_used_at),
        "revoked": token.revoked_at is not None,
        "expired": expired,
        "active": token.revoked_at is None and not expired,
    }


def _parse_expires_in_days(value, *, default, maximum):
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise TokenError("params.expires_in_days.invalid", "expires_in_days 参数错误")
    try:
        days = int(value)
    except (TypeError, ValueError):
        raise TokenError("params.expires_in_days.invalid", "expires_in_days 参数错误") from None
    if isinstance(value, float) and not value.is_integer():
        raise TokenError("params.expires_in_days.invalid", "expires_in_days 参数错误")
    if days < 1 or days > maximum:
        raise TokenError("params.expires_in_days.invalid", "expires_in_days 超出允许范围")
    return days


def create_token(session, reader, *, kind="session", name="", expires_in_days=None):
    """Create a token bound to ``reader`` and return ``(raw_token, token)``."""
    if reader is None:
        raise TokenError("user.need_login", "请先登录")
    kind = str(kind or "session").strip().lower()
    if kind not in TOKEN_KINDS:
        raise TokenError("params.kind.invalid", "令牌类型错误")
    if not isinstance(name, str):
        raise TokenError("params.name.invalid", "令牌名称错误")
    name = name.strip()
    if len(name) > 100:
        raise TokenError("params.name.invalid", "令牌名称过长")

    now = datetime.datetime.now()
    if kind == "static":
        if not reader.is_admin():
            raise TokenError("permission", "只有管理员可以创建长期静态令牌")
        if expires_in_days not in (None, "", 0, "0"):
            raise TokenError("params.expires_in_days.invalid", "静态令牌不支持设置有效期")
        expires_at = None
    else:
        days = _parse_expires_in_days(
            expires_in_days,
            default=SESSION_DEFAULT_DAYS,
            maximum=SESSION_MAX_DAYS,
        )
        expires_at = now + datetime.timedelta(days=days)

    raw_token = _generate_token()
    token = McpToken(
        reader_id=reader.id,
        name=name,
        kind=kind,
        token_hash=token_hash(raw_token),
        token_prefix=raw_token[:12],
        expires_at=expires_at,
        create_time=now,
    )
    session.add(token)
    session.commit()
    logging.info("MCP token created: id=%s reader=%s kind=%s", token.id, reader.id, kind)
    return raw_token, token


def authenticate(session, raw_token):
    """Return the active McpToken for a raw bearer token, or ``None``."""
    if not isinstance(raw_token, str):
        return None
    raw_token = raw_token.strip()
    if not raw_token or len(raw_token) > MAX_TOKEN_LENGTH or not raw_token.startswith(TOKEN_PREFIX):
        return None
    token = session.query(McpToken).filter(McpToken.token_hash == token_hash(raw_token)).first()
    if token is None or token.revoked_at is not None:
        return None
    now = datetime.datetime.now()
    if token.expires_at is not None and token.expires_at <= now:
        return None
    reader = session.get(Reader, token.reader_id)
    if reader is None or not reader.can_login():
        return None
    token.last_used_at = now
    session.commit()
    return token


def list_tokens(session, reader_id):
    return session.query(McpToken).filter(McpToken.reader_id == reader_id).order_by(McpToken.id.desc()).all()


def revoke_token(session, reader_id, token_id):
    try:
        token_id = int(token_id)
    except (TypeError, ValueError):
        return None
    token = session.query(McpToken).filter(McpToken.id == token_id, McpToken.reader_id == reader_id).first()
    if token is None:
        return None
    if token.revoked_at is None:
        token.revoked_at = datetime.datetime.now()
        session.commit()
        logging.info("MCP token revoked: id=%s reader=%s", token.id, reader_id)
    return token
