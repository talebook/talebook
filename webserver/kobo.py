"""Kobo Sync protocol helpers independent of the database and Calibre."""

import base64
import binascii
import datetime
import hashlib
import hmac
import json
import re
import secrets
import uuid


KOBO_SOURCE_NAME = "kobo"
SYNC_TOKEN_VERSION = 2
SYNC_TOKEN_TTL_SECONDS = 30 * 24 * 3600
SYNC_TOKEN_MAX_LENGTH = 2048
SYNC_BATCH_SIZE = 100
MAX_ANNOTATION_BODY_BYTES = 1024 * 1024
MAX_ANNOTATION_ITEMS = 500
MAX_ANNOTATION_TEXT = 100000
MAX_LOCATION_BYTES = 8192

ANNOTATION_TYPES = ("highlight", "note", "bookmark")

COLOR_TO_HEX = {
    "yellow": "#F6F3B3",
    "pink": "#E8AFCF",
    "purple": "#E8AFCF",
    "blue": "#B2E1E8",
    "cyan": "#B2E1E8",
    "green": "#C6E09E",
}
HEX_TO_COLOR = {
    "#f6f3b3": "yellow",
    "#e8afcf": "pink",
    "#b2e1e8": "blue",
    "#c6e09e": "green",
}
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
HEX_SHORT_RE = re.compile(r"^#[0-9a-fA-F]{3}$")


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def to_naive_utc(value):
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            return value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return value
    return parse_kobo_timestamp(value)


def parse_kobo_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed


def kobo_timestamp(value=None):
    moment = to_naive_utc(value)
    if moment is None:
        moment = datetime.datetime(1970, 1, 1)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def compact_uuid(value):
    return str(value or "").strip().replace("-", "").lower()


def dashed_uuid(value):
    compact = compact_uuid(value)
    if re.fullmatch(r"[0-9a-f]{32}", compact):
        return str(uuid.UUID(compact))
    return str(value or "").strip().lower()


_SYNC_TOKEN_FALLBACK_SECRET = secrets.token_bytes(32)


def _sync_token_key(secret=None):
    if secret is None:
        from webserver import loader

        settings = loader.get_settings()
        secret = settings.get("PLUGIN_SECRET_KEY") or ""
        if not secret:
            cookie_secret = settings.get("cookie_secret") or ""
            if cookie_secret and cookie_secret not in ("cookie_secret", b"cookie_secret"):
                secret = cookie_secret
        if not secret:
            return hashlib.sha256(b"talebook-kobo-sync-token-v2-fallback\0" + _SYNC_TOKEN_FALLBACK_SECRET).digest()
    material = secret if isinstance(secret, bytes) else str(secret or "").encode("utf-8")
    if not material:
        raise ValueError("Kobo sync token secret is not configured")
    return hashlib.sha256(b"talebook-kobo-sync-token-v2\0" + material).digest()


def _credential_tag(credential):
    if not credential:
        return ""
    return hashlib.sha256(str(credential).encode("utf-8")).hexdigest()[:16]


def new_sync_token(reader_id, device_key="default", credential=None, secret=None, now=None, ttl=None):
    moment = to_naive_utc(now) if now is not None else utc_now()
    if moment is None:
        moment = utc_now()
    issued = moment.replace(microsecond=0)
    expires = issued + datetime.timedelta(seconds=int(SYNC_TOKEN_TTL_SECONDS if ttl is None else ttl))
    payload = {
        "v": SYNC_TOKEN_VERSION,
        "reader_id": int(reader_id),
        "device_key": str(device_key or "default"),
        "credential": _credential_tag(credential),
        "issued_at": kobo_timestamp(issued),
        "expires_at": kobo_timestamp(expires),
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = base64.urlsafe_b64encode(encoded).decode("ascii").rstrip("=")
    signature = hmac.new(_sync_token_key(secret), body.encode("ascii"), hashlib.sha256).hexdigest()
    return body + "." + signature


def sync_token_matches(raw, reader_id, device_key="default", credential=None, secret=None, now=None):
    if not isinstance(raw, str):
        return False
    raw = raw.strip()
    if not raw or len(raw) > SYNC_TOKEN_MAX_LENGTH:
        return False
    body, separator, signature = raw.rpartition(".")
    if not separator or not body or len(signature) != 64 or not signature.isascii():
        return False
    try:
        expected = hmac.new(_sync_token_key(secret), body.encode("ascii"), hashlib.sha256).hexdigest()
    except (UnicodeEncodeError, ValueError):
        return False
    if not hmac.compare_digest(signature, expected):
        return False
    try:
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, UnicodeError, binascii.Error):
        return False
    if not isinstance(payload, dict) or payload.get("v") != SYNC_TOKEN_VERSION:
        return False
    try:
        owner = int(payload.get("reader_id"))
    except (TypeError, ValueError):
        return False
    if owner != int(reader_id):
        return False
    if str(payload.get("device_key") or "") != str(device_key or "default"):
        return False
    if str(payload.get("credential") or "") != _credential_tag(credential):
        return False
    issued = parse_kobo_timestamp(payload.get("issued_at"))
    expires = parse_kobo_timestamp(payload.get("expires_at"))
    if issued is None or expires is None or expires <= issued:
        return False
    moment = to_naive_utc(now) if now is not None else utc_now()
    if moment is None:
        return False
    return issued <= moment < expires


def normalize_color(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    named = raw.lower()
    if named in COLOR_TO_HEX:
        return named
    if HEX_SHORT_RE.fullmatch(raw):
        raw = "#" + "".join(char * 2 for char in raw[1:])
    return raw[:32]


def color_to_kobo(value, default="#F6F3B3"):
    raw = str(value or "").strip()
    if not raw:
        return default
    if HEX_RE.fullmatch(raw):
        return raw.upper()
    if HEX_SHORT_RE.fullmatch(raw):
        return ("#" + "".join(char * 2 for char in raw[1:])).upper()
    return COLOR_TO_HEX.get(raw.lower(), default)


def color_from_kobo(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    named = HEX_TO_COLOR.get(raw.lower())
    if named:
        return named
    if HEX_RE.fullmatch(raw):
        return raw.upper()
    if HEX_SHORT_RE.fullmatch(raw):
        return ("#" + "".join(char * 2 for char in raw[1:])).upper()
    return normalize_color(raw)


def normalize_location(value):
    if not isinstance(value, dict):
        return None
    span = value.get("span")
    if not isinstance(span, dict):
        return None
    cleaned = {}
    for key in (
        "chapterFilename",
        "chapterTitle",
        "startPath",
        "endPath",
    ):
        item = span.get(key)
        if item is None:
            continue
        if not isinstance(item, str):
            return None
        if len(item) > 1024:
            return None
        cleaned[key] = item
    for key in ("startChar", "endChar"):
        item = span.get(key)
        if item is None:
            continue
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        cleaned[key] = max(0, int(item))
    progress = span.get("chapterProgress")
    if progress is not None:
        if isinstance(progress, bool) or not isinstance(progress, (int, float)):
            return None
        cleaned["chapterProgress"] = max(0.0, min(1.0, float(progress)))
    if not cleaned.get("chapterFilename"):
        return None
    location = {"span": cleaned}
    try:
        encoded = json.dumps(location, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
    if len(encoded.encode("utf-8")) > MAX_LOCATION_BYTES:
        return None
    return location


def location_to_text(location):
    return json.dumps(location, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def location_from_text(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    return normalize_location(parsed)


def chapter_from_location(location, fallback=""):
    span = (location or {}).get("span") or {}
    for key in ("chapterTitle", "chapterFilename"):
        value = str(span.get(key) or "").strip()
        if value:
            return value[:500]
    return str(fallback or "")[:500]


def annotation_id_for_source(source_annotation_id):
    prefix = "kobo:"
    value = prefix + str(source_annotation_id)
    if len(value) <= 64:
        return value
    digest = hashlib.sha256(str(source_annotation_id).encode("utf-8")).hexdigest()
    return prefix + digest[: 64 - len(prefix)]


def deterministic_annotation_source_id(reader_id, book_id, annotation_id):
    name = "talebook:kobo:%d:%d:%d" % (int(reader_id), int(book_id), int(annotation_id))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def annotation_type_from_kobo(item):
    kind = str(item.get("type") or "").strip().lower()
    if kind in {"dogear", "bookmark"}:
        return "bookmark"
    if not str(item.get("highlightedText") or "").strip() and not str(item.get("noteText") or "").strip():
        return "bookmark"
    if str(item.get("noteText") or "").strip():
        return "note"
    return "highlight"


def kobo_annotation_type(annotation_type, content):
    if annotation_type == "bookmark":
        return "dogear"
    if str(content or "").strip():
        return "note"
    return "highlight"


def annotation_content_hash(kind, color, text, note, location, chapter):
    value = {
        "type": kind,
        "color": color,
        "text": text or "",
        "note": note or "",
        "location": location or {},
        "chapter": chapter or "",
    }
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def payload_etag(payloads):
    value = [
        {
            "id": item.get("id"),
            "type": item.get("type"),
            "highlightColor": item.get("highlightColor"),
            "highlightedText": item.get("highlightedText"),
            "noteText": item.get("noteText"),
            "clientLastModifiedUtc": item.get("clientLastModifiedUtc"),
            "location": item.get("location"),
        }
        for item in payloads
    ]
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return '"%s"' % hashlib.sha256(encoded).hexdigest()


def normalize_etag(value):
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("W/"):
        text = text[2:].strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1]
    return text


KOSYNC_STATUS_TO_READ_STATE = {
    "ReadyToRead": 0,
    "Reading": 1,
    "Finished": 2,
}
READ_STATE_TO_KOBO_STATUS = {
    0: "ReadyToRead",
    1: "Reading",
    2: "Finished",
}

LANGUAGE_MAP = {
    "zho": "zh",
    "chi": "zh",
    "zh": "zh",
    "eng": "en",
    "en": "en",
    "jpn": "ja",
    "ja": "ja",
    "kor": "ko",
    "ko": "ko",
    "fra": "fr",
    "fre": "fr",
    "fr": "fr",
    "deu": "de",
    "ger": "de",
    "de": "de",
    "spa": "es",
    "rus": "ru",
    "por": "pt",
    "ita": "it",
    "nld": "nl",
    "dut": "nl",
    "pol": "pl",
    "ara": "ar",
    "hin": "hi",
}


def language_code(value):
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    raw = str(value or "").strip().lower()
    if not raw:
        return "en"
    first = raw.split(",")[0].strip()
    return LANGUAGE_MAP.get(first, first[:2] if len(first) >= 2 else "en")


def clean_percent(value):
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    clamped = max(0.0, min(100.0, float(value)))
    if clamped.is_integer():
        return int(clamped)
    return round(clamped, 2)


def clean_bookmark_location(value):
    if not isinstance(value, dict):
        return None
    output = {}
    for key in ("Value", "Type", "Source"):
        item = value.get(key)
        if item is None:
            continue
        if not isinstance(item, str) or len(item) > 1024:
            return None
        output[key] = item
    if not output.get("Value"):
        return None
    output.setdefault("Type", "KoboSpan")
    output.setdefault("Source", "")
    return output
