# -*- coding: UTF-8 -*-
import base64
import binascii
import logging
import threading

from tornado import web
from tornado.web import RequestHandler
from tornado.wsgi import WSGIContainer

from webserver import demo_mode, loader
from webserver.handlers.base import BaseHandler
from webserver.webdav.auth import authenticate_webdav_user


CONF = loader.get_settings()


class _WebDAVContainer(WSGIContainer):
    """WSGIContainer that releases per-request resources after the WSGI response."""

    async def handle_request(self, request):
        try:
            await super().handle_request(request)
        finally:
            release = getattr(request, "_talebook_webdav_release", None)
            if release:
                release()


WEBDAV_METHODS = (
    "COPY",
    "LOCK",
    "MKCOL",
    "MOVE",
    "PROPFIND",
    "PROPPATCH",
    "UNLOCK",
)


class WebDAVHandler(BaseHandler):
    """
    Tornado request handler that bridges the WebDAV WSGI application.

    Supports WebDAV queries, downloads and writes (the per-user sync directory
    is writable). The route is always registered; whether the service is
    actually enabled is controlled at request time by ENABLE_WEBDAV_SERVICE.

    The WSGI app is lazily initialized on first request and then cached.
    """

    # Tornado rejects unknown methods before prepare() runs. Register every
    # core WebDAV method that WsgiDAV handles so sync clients can reach it.
    SUPPORTED_METHODS = tuple(dict.fromkeys(RequestHandler.SUPPORTED_METHODS + WEBDAV_METHODS))

    # Lazily-initialized WSGI container; reset via reset_app() when needed.
    _wsgi_container = None
    _wsgi_container_lock = threading.Lock()

    @classmethod
    def reset_app(cls):
        """Discard the cached WSGI app so it is recreated on the next request."""
        with cls._wsgi_container_lock:
            cls._wsgi_container = None

    def _get_wsgi_container(self):
        """Return the cached WSGIContainer, creating it on first use.

        Returns None when the WebDAV service is currently disabled.
        """
        if not CONF.get("ENABLE_WEBDAV_SERVICE", False):
            return None
        with WebDAVHandler._wsgi_container_lock:
            if WebDAVHandler._wsgi_container is None:
                from webserver.webdav.server import create_webdav_app

                wsgi_app = create_webdav_app(self.cache, self.settings["SessionMaker"])
                WebDAVHandler._wsgi_container = _WebDAVContainer(wsgi_app)
                logging.info("[WebDAV] WSGI app initialized")
        return WebDAVHandler._wsgi_container

    def process_auth_header(self):
        # WebDAV delegates credential verification to WsgiDAV. Running the
        # site-wide Basic login here would duplicate authentication and attach
        # session/invite cookies to WebDAV responses.
        return False

    def _basic_auth_token(self):
        """Return the token from a Basic Authorization header, or None."""
        auth_header = self.request.headers.get("Authorization", "")
        scheme, sep, token = auth_header.strip().partition(" ")
        if scheme.lower() != "basic":
            return None
        return token.strip() if sep else ""

    def _basic_auth_credentials(self):
        """Parse Basic credentials into (username, password), or None if invalid."""
        token = self._basic_auth_token()
        if not token:
            return None
        try:
            decoded = base64.decodebytes(token.encode("ascii")).decode("utf-8")
        except (binascii.Error, UnicodeError):
            return None
        username, sep, password = decoded.partition(":")
        if not sep:
            return None
        return username, password

    def _malformed_basic_auth(self):
        token = self._basic_auth_token()
        if token is None:
            return False
        return self._basic_auth_credentials() is None

    def should_be_invited(self):
        if not self.need_invited() or self.invited_code_is_ok():
            return
        credentials = self._basic_auth_credentials()
        if credentials is not None:
            user, _ = authenticate_webdav_user(self.session, *credentials)
            if user is not None:
                # Valid Basic credentials are accepted by WsgiDAV; let the
                # request through the invite gate without issuing site cookies.
                return
        self.send_error_of_not_invited()

    def _release_webdav_request(self):
        if getattr(self, "_webdav_released", False):
            return
        self._webdav_released = True
        self.on_finish()

    def send_error_of_demo_read_only(self):
        # Keep the WebDAV-facing 403 response while sharing the unified demo policy.
        self.set_status(403)
        self.finish("Demo mode is read-only")
        raise web.Finish()

    def send_error_of_not_invited(self):
        self.set_header("WWW-Authenticate", 'Basic realm="Talebook"')
        self.set_status(401)
        raise web.Finish()

    def prepare(self):
        """Called before any HTTP method handler."""
        # Run the shared gates (maintenance mode, upgrade request counting,
        # version header, auth, installed/invite checks and demo policy).
        super().prepare()

        if self._malformed_basic_auth():
            # WsgiDAV raises on malformed Basic credentials; answer with the
            # standard WebDAV challenge instead of a 500.
            self.set_header("WWW-Authenticate", 'Basic realm="Talebook"')
            self.set_status(401)
            self.finish()
            self._finished = True
            return

        if demo_mode.is_demo_mode(CONF) and self.request.method not in demo_mode.READ_ONLY_METHODS:
            self.set_status(403)
            self.finish("Demo mode is read-only")
            self._finished = True
            return

        # Canonicalize the WebDAV root. Requests for child resources keep their original path.
        request_path = self.request.path
        if request_path == "/books" or (
            request_path.startswith("/books/") and not request_path.endswith("/") and self.request.method == "GET"
        ):
            if request_path == "/books":
                self.redirect(request_path + "/", permanent=False)
                self._finished = True
                return

        # The WSGI container owns the response after delegation; Tornado must skip its normal finish.
        self._handle_request()
        self._finished = True

    def _handle_request(self):
        """Delegate the request to the WSGI application."""
        container = self._get_wsgi_container()
        if container is None:
            self.set_status(404)
            self.finish("WebDAV service is not enabled")
            return
        try:
            self.request._talebook_webdav_release = self._release_webdav_request
            container(self.request)
        except Exception as e:
            logging.error(f"WebDAV handler error: {e}")
            import traceback

            logging.error(traceback.format_exc())
            self.set_status(500)
            self.finish("Internal Server Error")

    # All WebDAV HTTP methods are handled in prepare(); these bodies are no-ops.
    def get(self, *args, **kwargs):
        pass

    def head(self, *args, **kwargs):
        pass

    def options(self, *args, **kwargs):
        pass

    def propfind(self, *args, **kwargs):
        """WebDAV PROPFIND method - query file/directory properties."""
        pass

    def mkcol(self, *args, **kwargs):
        """WebDAV MKCOL method - create directory."""
        pass

    def copy(self, *args, **kwargs):
        """WebDAV COPY method - copy a resource."""
        pass

    def lock(self, *args, **kwargs):
        """WebDAV LOCK method - create or refresh a resource lock."""
        pass

    def move(self, *args, **kwargs):
        """WebDAV MOVE method - move or rename a resource."""
        pass

    def proppatch(self, *args, **kwargs):
        """WebDAV PROPPATCH method - update resource properties."""
        pass

    def unlock(self, *args, **kwargs):
        """WebDAV UNLOCK method - release a resource lock."""
        pass

    def put(self, *args, **kwargs):
        """HTTP PUT method - upload file."""
        pass

    def delete(self, *args, **kwargs):
        """HTTP DELETE method - delete file/directory."""
        pass


def routes():
    """Return WebDAV routes for assembly in handlers.routes()."""
    return [
        (r"/books/?(.*)", WebDAVHandler),
    ]
