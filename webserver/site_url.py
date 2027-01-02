"""Explicit public site address configuration and request-based fallback."""

from urllib.parse import urlsplit


class SiteUrlError(ValueError):
    """Raised when a configured public site URL is not safe or well formed."""


def _normalize_path(path):
    if not path or path == "/":
        return ""
    # Trailing slashes are never meaningful for a base address.
    path = path.rstrip("/")
    if not path:
        return ""
    if not path.startswith("/") or "\\" in path:
        raise SiteUrlError("invalid site url path")
    if "//" in path:
        raise SiteUrlError("invalid site url path")
    if any(segment in (".", "..") for segment in path.split("/")):
        raise SiteUrlError("invalid site url path")
    return path


def normalize_site_url(value):
    """Validate and normalize an administrator supplied public site URL.

    Empty (or whitespace-only) values are valid and mean "not configured".
    Only absolute http/https URLs without credentials, query or fragment are
    accepted. Trailing slashes are removed; a path prefix is preserved for
    deployments mounted under a sub path.
    """
    if not isinstance(value, str):
        raise SiteUrlError("site url must be a string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise SiteUrlError("site url must not contain control characters")
    raw = value.strip()
    if not raw:
        return ""
    if any(ch.isspace() for ch in raw):
        raise SiteUrlError("site url must not contain whitespace")
    if "\\" in raw:
        raise SiteUrlError("site url must not contain backslashes")
    if "?" in raw or "#" in raw:
        raise SiteUrlError("site url must not contain a query or fragment")
    try:
        parsed = urlsplit(raw)
    except ValueError as exc:
        raise SiteUrlError("invalid site url") from exc
    if parsed.scheme not in ("http", "https"):
        raise SiteUrlError("site url must use http or https")
    if not parsed.netloc or not parsed.hostname:
        raise SiteUrlError("site url requires a host")
    if parsed.username is not None or parsed.password is not None:
        raise SiteUrlError("site url must not contain credentials")
    if parsed.query or parsed.fragment:
        raise SiteUrlError("site url must not contain a query or fragment")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SiteUrlError("invalid site url port") from exc
    if port is not None and not 1 <= port <= 65535:
        raise SiteUrlError("invalid site url port")
    path = _normalize_path(parsed.path)
    return "%s://%s%s" % (parsed.scheme, parsed.netloc, path)


def configured_site_url(conf, base_path=""):
    """Return the normalized configured SITE_URL, or '' when unset/invalid.

    Invalid values written directly into auto.py must not break request
    handling: callers fall back to the existing request-derived behaviour.
    """
    raw = (conf or {}).get("SITE_URL", "")
    if not raw:
        return ""
    try:
        explicit = normalize_site_url(raw)
    except (SiteUrlError, TypeError, ValueError):
        return ""
    if not explicit:
        return ""
    prefix = (base_path or "").rstrip("/")
    if prefix and prefix.startswith("/"):
        parsed = urlsplit(explicit)
        if parsed.path in ("", "/"):
            explicit = explicit.rstrip("/") + prefix
    return explicit


def resolve_site_url(conf, request, base_path=""):
    """Resolve the public site address used for absolute links.

    A valid explicit SITE_URL wins. Otherwise keep the existing behaviour of
    deriving the address from the request host and protocol plus base path.
    """
    explicit = configured_site_url(conf, base_path)
    if explicit:
        return explicit
    host = request.headers.get("X-Forwarded-Host", request.host)
    return request.protocol + "://" + host + (base_path or "")
