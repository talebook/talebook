"""Kobo Sync and Reading Services protocol endpoints."""

import json
import logging
import os
import re
import uuid
from html import escape
from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError

from webserver import demo_mode, kobo, loader
from webserver.base_path import BASE_PATH, public_url
from webserver.handlers.base import BaseHandler, activation_required_error, auth, js
from webserver.handlers.captcha import book_captcha_enabled
from webserver.i18n import _
from webserver.services.kobo import CONFLICT_RETRIES, KoboDeviceConflict, KoboService
from webserver.site_url import configured_site_url


CONF = loader.get_settings()


def kobo_enabled():
    return bool(CONF.get("KOBO_SYNC_ENABLED", True))


class KoboBaseHandler(BaseHandler):
    """Kobo requests authenticate with the URL sync token or a Bearer credential, never a browser cookie."""

    def should_allow_demo_request(self):
        return None

    def should_be_invited(self):
        return None

    def _request_summary(self):
        safe_uri = re.sub(r"(/kobo/)[^/?#]+", r"\1[redacted]", self.request.uri)
        return '%s %s (%s) "kobo-token-redacted"' % (
            self.request.method,
            safe_uri,
            self.request.remote_ip,
        )

    @property
    def kobo_service(self):
        service = getattr(self, "_kobo_service", None)
        if service is None:
            service = KoboService(self.session, self.db, self.cache)
            self._kobo_service = service
        return service

    def bind_reader(self, reader):
        self._current_user = reader
        self.admin_user = reader if reader.is_admin() else None

    def authenticated_reader(self, token):
        if not kobo_enabled():
            return None
        reader = self.kobo_service.reader_for_token(token)
        if reader is None:
            return None
        self.bind_reader(reader)
        try:
            self.run_with_conflict_retry(lambda: self.kobo_service.remember_device(reader, self.request.headers))
        except KoboDeviceConflict:
            self.session.rollback()
            self._current_user = None
            self.admin_user = None
            self._auth_error = (403, "device belongs to another reader")
            return None
        return reader

    def auth_error(self):
        status, message = getattr(self, "_auth_error", None) or (401, "invalid sync token")
        self._auth_error = None
        return self.error_response(status, message)

    def run_with_conflict_retry(self, operation, retries=CONFLICT_RETRIES):
        """Run a database write and its commit, retrying once after a unique-constraint race."""
        for attempt in range(retries + 1):
            try:
                result = operation()
                self.session.commit()
                return result
            except IntegrityError:
                self.session.rollback()
                if attempt >= retries:
                    raise

    def public_scheme_host(self):
        explicit = configured_site_url(CONF, BASE_PATH)
        if explicit:
            parsed = urlsplit(explicit)
            return parsed.scheme, parsed.netloc
        scheme = (
            self.request.headers.get("X-Forwarded-Proto")
            or self.request.headers.get("X-Scheme")
            or self.request.protocol
            or "http"
        )
        scheme = scheme.split(",")[0].strip()
        host = (self.request.headers.get("X-Forwarded-Host") or self.request.host or "").split(",")[0].strip()
        return scheme, host

    def public_origin(self):
        explicit = configured_site_url(CONF, BASE_PATH)
        if explicit:
            return escape(explicit, quote=True)
        scheme, host = self.public_scheme_host()
        # Forwarded host/proto headers are request-controlled; escape before reflecting them in generated URLs.
        return "%s://%s%s" % (escape(scheme, quote=True), escape(host, quote=True), BASE_PATH)

    def base_url(self, token):
        return "%s/kobo/%s" % (self.public_origin().rstrip("/"), token)

    def json_response(self, data, status=200, headers=None):
        self.set_status(status)
        self.set_header("Content-Type", "application/json; charset=utf-8")
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Cache-Control", "private, no-store")
        for key, value in (headers or {}).items():
            self.set_header(key, value)
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.set_header("Content-Length", str(len(body)))
        self.finish(body)

    def error_response(self, status, message):
        self.json_response({"error": message}, status=status)

    def no_content(self):
        self.set_status(204)
        self.set_header("Cache-Control", "private, no-store")
        self.finish()

    def deny_unavailable(self, token):
        reader = self.authenticated_reader(token)
        if reader is None:
            self.auth_error()
            return None, None
        if demo_mode.is_demo_restricted(CONF, reader):
            self.error_response(403, "sync is disabled for this account")
            return None, None
        return reader, self.kobo_service.device_key(self.request.headers)

    def reading_services_reader(self):
        if not kobo_enabled():
            self._auth_error = (401, "reading services authentication required")
            return None
        reader = self.kobo_service.reader_for_reading_services(self.request.headers)
        if reader is None:
            self._auth_error = (401, "reading services authentication required")
            return None
        self.bind_reader(reader)
        return reader


class UserKobo(BaseHandler):
    """Per-reader Kobo sync token management for the web UI."""

    @staticmethod
    def _enabled():
        return kobo_enabled()

    def _device_count(self, reader_id):
        from webserver.models import KoboDevice

        return self.session.query(KoboDevice).filter(KoboDevice.reader_id == reader_id).count()

    def _payload(self, token, device_count):
        if token is None:
            return {
                "err": "ok",
                "enabled": self._enabled(),
                "token": None,
                "endpoint_path": None,
                "device_count": 0,
            }
        return {
            "err": "ok",
            "enabled": self._enabled(),
            "token": token.token,
            "endpoint_path": public_url("/kobo/" + token.token),
            "device_count": device_count,
        }

    @js
    @auth
    def get(self):
        self.set_header("Cache-Control", "private, no-store")
        service = KoboService(self.session, self.db, self.cache)
        token = service.token_for_reader(self.user_id())
        count = self._device_count(self.user_id()) if token is not None else 0
        return self._payload(token, count)

    @js
    @auth
    def post(self):
        self.set_header("Cache-Control", "private, no-store")
        if not self._enabled():
            return {"err": "kobo.disabled", "msg": _("Kobo 同步已关闭")}
        if not self.current_user.is_active():
            return activation_required_error()
        service = KoboService(self.session, self.db, self.cache)
        try:
            token = service.ensure_token(self.user_id())
            self.session.commit()
        except Exception as e:
            logging.error("Create Kobo token failed: %s", e)
            self.session.rollback()
            return {"err": "db.error", "msg": _("生成 Kobo 同步地址失败")}
        return self._payload(token, self._device_count(self.user_id()))

    @js
    @auth
    def delete(self):
        self.set_header("Cache-Control", "private, no-store")
        service = KoboService(self.session, self.db, self.cache)
        service.revoke_token(self.user_id())
        self.session.commit()
        return {"err": "ok", "msg": _("Kobo 同步地址已重置")}


class KoboTopLevel(KoboBaseHandler):
    def get(self, token):
        if self.authenticated_reader(token) is None:
            return self.auth_error()
        self.session.commit()
        return self.json_response({})


class KoboInitialization(KoboBaseHandler):
    def get(self, token):
        reader = self.authenticated_reader(token)
        if reader is None:
            return self.auth_error()
        if demo_mode.is_demo_restricted(CONF, reader):
            return self.error_response(403, "sync is disabled for this account")
        self.session.commit()
        scheme, host = self.public_scheme_host()
        origin = self.public_origin().rstrip("/")
        host_origin = origin
        base = self.base_url(token).rstrip("/")
        resources = {
            "device_auth": base + "/v1/auth/device",
            "device_refresh": base + "/v1/auth/refresh",
            "image_host": origin,
            "image_url_template": base + "/{ImageId}/{width}/{height}/false/image.jpg",
            "image_url_quality_template": base + "/{ImageId}/{width}/{height}/{Quality}/{isGreyscale}/image.jpg",
            "library_book": base + "/v1/library/{LibraryItemId}",
            "library_items": base + "/v1/library/items",
            "library_metadata": base + "/v1/library/{Ids}/metadata",
            "library_search": base + "/v1/library/search",
            "library_sync": base + "/v1/library/sync",
            "reading_state": base + "/v1/library/{Ids}/state",
            "reading_services_host": host_origin,
            "oauth_host": base + "/oauth",
            "user_loyalty_benefits": base + "/v1/user/loyalty/benefits",
            "user_profile": base + "/v1/user/profile",
            "post_analytics_event": base + "/v1/analytics/event",
            "get_tests_request": base + "/v1/analytics/gettests",
            "store_host": host,
            "dictionary_host": "https://ereaderfiles.kobo.com",
            "userguide_host": "https://ereaderfiles.kobo.com",
            "kobo_audiobooks_enabled": "False",
            "kobo_nativeborrow_enabled": "False",
            "kobo_onestorelibrary_enabled": "False",
            "kobo_redeem_enabled": "False",
            "kobo_shelfie_enabled": "False",
            "kobo_subscriptions_enabled": "False",
            "kobo_superpoints_enabled": "False",
            "kobo_wishlist_enabled": "False",
        }
        return self.json_response({"Resources": resources}, headers={"x-kobo-apitoken": "e30="})


class KoboAuthEndpoint(KoboBaseHandler):
    def post(self, token, action):
        reader = self.authenticated_reader(token)
        if reader is None:
            return self.auth_error()
        try:
            body = json.loads(self.request.body or b"{}")
        except (ValueError, UnicodeError):
            body = {}
        user_key = body.get("UserKey", "") if isinstance(body, dict) else ""
        self.session.commit()
        return self.json_response(
            {
                "AccessToken": token,
                "RefreshToken": token,
                "TokenType": "Bearer",
                "TrackingId": str(uuid.uuid4()),
                "UserKey": user_key,
            }
        )


class KoboAddDevice(KoboBaseHandler):
    def post(self, token):
        if self.authenticated_reader(token) is None:
            return self.auth_error()
        self.session.commit()
        return self.json_response({})


class KoboOAuthDiscovery(KoboBaseHandler):
    def get(self, token):
        if self.authenticated_reader(token) is None:
            return self.auth_error()
        self.session.commit()
        issuer = self.base_url(token).rstrip("/") + "/oauth"
        return self.json_response(
            {
                "issuer": issuer,
                "authorization_endpoint": issuer + "/auth",
                "token_endpoint": issuer + "/token",
                "userinfo_endpoint": issuer + "/userinfo",
                "jwks_uri": issuer + "/jwks",
                "response_types_supported": ["code", "token"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "scopes_supported": ["openid", "offline_access"],
                "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
            }
        )


class KoboOAuthToken(KoboBaseHandler):
    def _reply(self, token):
        if self.authenticated_reader(token) is None:
            return self.auth_error()
        self.session.commit()
        return self.json_response(
            {
                "access_token": token,
                "refresh_token": token,
                "token_type": "Bearer",
                "expires_in": 3600,
                "AccessToken": token,
                "RefreshToken": token,
                "TokenType": "Bearer",
            }
        )

    def get(self, token, subpath):
        return self._reply(token)

    def post(self, token, subpath):
        return self._reply(token)


class KoboLibrarySync(KoboBaseHandler):
    def get(self, token):
        reader, device_key = self.deny_unavailable(token)
        if reader is None:
            return
        if not reader.can_save():
            return self.error_response(403, "download permission required")
        self.session.commit()
        raw_token = self.request.headers.get("x-kobo-synctoken", "")

        def sync_once():
            token_valid = kobo.sync_token_matches(raw_token, reader.id, device_key, credential=token)
            return self.kobo_service.sync_library(reader, device_key, token_valid, self.base_url(token))

        items, more = self.run_with_conflict_retry(sync_once)
        headers = {"x-kobo-synctoken": kobo.new_sync_token(reader.id, device_key, credential=token)}
        if more:
            headers["x-kobo-sync"] = "continue"
        return self.json_response(items, headers=headers)


class KoboBookMetadata(KoboBaseHandler):
    def get(self, token, book_uuid):
        reader = self.authenticated_reader(token)
        if reader is None:
            return self.auth_error()
        book = self.kobo_service.book_by_uuid(reader, book_uuid, require_epub=True)
        if book is None:
            return self.error_response(404, "book not found")
        self.session.commit()
        return self.json_response([self.kobo_service.book_metadata(book, self.base_url(token))])


class KoboBookState(KoboBaseHandler):
    def get(self, token, book_uuid):
        reader = self.authenticated_reader(token)
        if reader is None:
            return self.auth_error()
        book = self.kobo_service.book_by_uuid(reader, book_uuid, require_epub=True)
        if book is None:
            return self.error_response(404, "book not found")
        self.session.commit()
        return self.json_response([self.kobo_service.current_reading_state(reader.id, book)])

    def put(self, token, book_uuid):
        reader = self.authenticated_reader(token)
        if reader is None:
            return self.auth_error()
        if demo_mode.is_demo_restricted(CONF, reader):
            return self.error_response(403, "sync is disabled for this account")
        if len(self.request.body) > kobo.MAX_ANNOTATION_BODY_BYTES:
            return self.error_response(413, "request too large")
        try:
            body = json.loads(self.request.body or b"{}")
        except (ValueError, UnicodeError):
            return self.error_response(400, "invalid JSON")
        book = self.kobo_service.book_by_uuid(reader, book_uuid, require_epub=True)
        if book is None:
            value = self.kobo_service.state_ack_for_uuid(book_uuid)
            self.session.commit()
            return self.json_response(value)
        try:
            value = self.run_with_conflict_retry(
                lambda: self.kobo_service.apply_device_reading_state(
                    reader, book, body, self.kobo_service.device_key(self.request.headers)
                )
            )
        except ValueError as exc:
            logging.warning("Rejected Kobo reading state update: %s", exc)
            return self.error_response(422, "invalid reading state")
        return self.json_response(value)


class KoboBookDelete(KoboBaseHandler):
    def get(self, token, book_uuid):
        if self.authenticated_reader(token) is None:
            return self.auth_error()
        self.session.commit()
        return self.json_response({})

    def delete(self, token, book_uuid):
        reader = self.authenticated_reader(token)
        if reader is None:
            return self.auth_error()
        self.session.commit()
        book = self.kobo_service.book_by_uuid(reader, book_uuid)
        if book is None:
            return self.no_content()
        device_key = self.kobo_service.device_key(self.request.headers)
        self.run_with_conflict_retry(lambda: self.kobo_service.mark_book_dismissed(reader, book["id"], device_key))
        return self.no_content()


class KoboDownload(KoboBaseHandler):
    async def get(self, token, filename):
        reader = self.authenticated_reader(token)
        if reader is None:
            return self.auth_error()
        if demo_mode.is_demo_restricted(CONF, reader) or not reader.can_save():
            return self.error_response(403, "download permission required")
        name = str(filename or "")
        if not (name.endswith(".epub") or name.endswith(".kepub.epub")):
            return self.error_response(404, "book not found")
        kepub = name.endswith(".kepub.epub")
        uuid_part = name[: -len(".kepub.epub")] if kepub else name[: -len(".epub")]
        book = self.kobo_service.book_by_uuid(reader, uuid_part, require_epub=True)
        if book is None:
            return self.error_response(404, "book not found")
        if book_captcha_enabled("download"):
            return self.error_response(403, "captcha required")
        path = book.get("fmt_kepub") if kepub else book.get("fmt_epub")
        if not path or not os.path.isfile(path):
            path = book.get("fmt_epub") or book.get("fmt_kepub")
        if not path or not os.path.isfile(path):
            return self.error_response(404, "file not found")
        self.session.commit()
        self.user_history("download_history", book)
        self.count_increase(book["id"], count_download=1)
        safe_name = "%s.%s" % (kobo.dashed_uuid(book.get("uuid")), "kepub.epub" if kepub else "epub")
        self.set_header("Content-Type", "application/epub+zip")
        self.set_header("Content-Disposition", 'attachment; filename="%s"' % safe_name)
        self.set_header("Content-Length", str(os.path.getsize(path)))
        self.set_header("Cache-Control", "private, no-store")
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                self.write(chunk)
                await self.flush()
        self.finish()


class KoboCover(KoboBaseHandler):
    def get(self, *args):
        token, image_id = args[0], args[1]
        reader = self.authenticated_reader(token)
        if reader is None:
            return self.auth_error()
        book = self.kobo_service.book_by_uuid(reader, image_id)
        if book is None:
            return self.error_response(404, "book not found")
        try:
            cover = self.db.cover(int(book["id"]), index_is_id=True)
        except Exception:
            cover = None
        if not cover:
            cover = self.default_cover
        self.session.commit()
        self.set_header("Content-Type", "image/jpeg")
        self.set_header("Content-Length", str(len(cover)))
        self.set_header("Cache-Control", "private, max-age=3600")
        self.write(cover)
        self.finish()


class KoboGeneric(KoboBaseHandler):
    def _path(self, token, rest):
        reader = self.authenticated_reader(token)
        if reader is None:
            self.auth_error()
            return None
        if demo_mode.is_demo_restricted(CONF, reader):
            self.error_response(403, "sync is disabled for this account")
            return None
        self.session.commit()
        return str(rest or "").lstrip("/")

    def _empty_answer(self, path):
        if path.endswith("v1/analytics/gettests"):
            user_key = self.request.headers.get("X-Kobo-Userkey", "")
            return {"Result": "Success", "TestKey": user_key, "Tests": {}}
        if path.endswith("v1/user/loyalty/benefits"):
            return {"Benefits": {}}
        if path.endswith("v1/library/tags") and self.request.method == "GET":
            return []
        if path.endswith("v1/library/tags"):
            return {}
        if path.endswith("v1/user/profile"):
            return {}
        return {}

    def get(self, token, rest):
        path = self._path(token, rest)
        if path is None:
            return
        return self.json_response(self._empty_answer(path))

    def post(self, token, rest):
        path = self._path(token, rest)
        if path is None:
            return
        return self.json_response(self._empty_answer(path))

    def put(self, token, rest):
        path = self._path(token, rest)
        if path is None:
            return
        return self.json_response(self._empty_answer(path))

    def delete(self, token, rest):
        path = self._path(token, rest)
        if path is None:
            return
        return self.json_response(self._empty_answer(path))

    def patch(self, token, rest):
        return self.post(token, rest)


class KoboReadingServicesBase(KoboBaseHandler):
    def reader_or_deny(self):
        reader = self.reading_services_reader()
        if reader is None:
            self.auth_error()
            return None
        return reader


class KoboContentAnnotations(KoboReadingServicesBase):
    def get(self, content_id):
        reader = self.reader_or_deny()
        if reader is None:
            return
        book = self.kobo_service.book_by_uuid(reader, content_id, require_epub=True)
        if book is None:
            return self.error_response(404, "book not found")
        etag = self.kobo_service.annotations_etag(reader, book)
        self.set_header("ETag", etag)
        if_none_match = self.request.headers.get("If-None-Match", "")
        if if_none_match and kobo.normalize_etag(if_none_match) == kobo.normalize_etag(etag):
            self.set_status(304)
            self.set_header("Cache-Control", "private, no-store")
            self.finish()
            return
        payloads = self.run_with_conflict_retry(lambda: self.kobo_service.serve_annotations(reader, book, persist=True))
        return self.json_response({"annotations": payloads, "nextPageOffsetToken": None}, headers={"ETag": etag})

    def patch(self, content_id):
        reader = self.reader_or_deny()
        if reader is None:
            return
        if demo_mode.is_demo_restricted(CONF, reader):
            return self.error_response(403, "sync is disabled for this account")
        if len(self.request.body) > kobo.MAX_ANNOTATION_BODY_BYTES:
            return self.error_response(413, "request too large")
        book = self.kobo_service.book_by_uuid(reader, content_id, require_epub=True)
        if book is None:
            return self.error_response(404, "book not found")
        try:
            payload = json.loads(self.request.body or b"{}")
        except (ValueError, UnicodeError):
            return self.error_response(400, "invalid JSON")
        try:
            self.run_with_conflict_retry(lambda: self.kobo_service.apply_annotation_patch(reader, book, payload))
        except ValueError as exc:
            logging.warning("Rejected Kobo annotation patch: %s", exc)
            return self.error_response(400, "invalid annotation patch")
        return self.no_content()


class KoboContentCheckForChanges(KoboReadingServicesBase):
    def post(self):
        reader = self.reader_or_deny()
        if reader is None:
            return
        try:
            body = json.loads(self.request.body or b"[]")
        except (ValueError, UnicodeError):
            return self.json_response([])
        try:
            changed = self.kobo_service.changed_annotation_content_ids(reader, body)
        except ValueError:
            changed = []
        return self.json_response(changed)


class KoboUserStorage(KoboReadingServicesBase):
    def _reply(self, subpath):
        if self.reader_or_deny() is None:
            return
        if self.request.method == "GET" and str(subpath or "").endswith("Metadata"):
            return self.json_response({"continuationToken": None, "metadata": []})
        return self.json_response({})

    def get(self, subpath):
        return self._reply(subpath)

    def post(self, subpath):
        return self._reply(subpath)

    def put(self, subpath):
        return self._reply(subpath)

    def patch(self, subpath):
        return self._reply(subpath)

    def delete(self, subpath):
        return self._reply(subpath)


class KoboInternalNotebooks(KoboReadingServicesBase):
    def get(self):
        if self.reader_or_deny() is None:
            return
        return self.json_response({"data": [], "totalResults": 0})

    def post(self):
        return self.get()


def routes():
    return [
        (r"/api/user/kobo", UserKobo),
        (r"/api/v3/content/checkforchanges", KoboContentCheckForChanges),
        (r"/api/v3/content/([^/]+)/annotations", KoboContentAnnotations),
        (r"/api/UserStorage/(.*)", KoboUserStorage),
        (r"/api/internal/notebooks", KoboInternalNotebooks),
        (r"/kobo/([^/]+)/v1/initialization", KoboInitialization),
        (r"/kobo/([^/]+)/v1/auth/(device|refresh)", KoboAuthEndpoint),
        (r"/kobo/([^/]+)/v1/user/add-device", KoboAddDevice),
        (r"/kobo/([^/]+)/oauth/\.well-known/openid-configuration", KoboOAuthDiscovery),
        (r"/kobo/([^/]+)/oauth/(.*)", KoboOAuthToken),
        (r"/kobo/([^/]+)/v1/library/sync", KoboLibrarySync),
        (r"/kobo/([^/]+)/(v1/library/(?:items|search|tags))", KoboGeneric),
        (r"/kobo/([^/]+)/v1/library/([^/]+)/metadata", KoboBookMetadata),
        (r"/kobo/([^/]+)/v1/library/([^/]+)/state", KoboBookState),
        (r"/kobo/([^/]+)/v1/library/([^/]+)", KoboBookDelete),
        (r"/kobo/([^/]+)/v1/download/([^/]+)", KoboDownload),
        (
            r"/kobo/([^/]+)/([^/]+)/([0-9]+)/([0-9]+)/([^/]+)/([^/]+)/image\.jpg",
            KoboCover,
        ),
        (r"/kobo/([^/]+)/([^/]+)/([0-9]+)/([0-9]+)/([^/]+)/image\.jpg", KoboCover),
        (r"/kobo/([^/]+)", KoboTopLevel),
        (r"/kobo/([^/]+)/(.*)", KoboGeneric),
    ]
