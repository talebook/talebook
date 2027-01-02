#!/usr/bin/env python3
# -*- coding: UTF-8 -*-


import asyncio
import base64
import binascii
import datetime
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from collections import defaultdict
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader
from sqlalchemy import func as sql_func
from tornado import escape, web
from tornado.httputil import url_concat

from webserver import demo_mode, loader, utils
from webserver.base_path import BASE_PATH, PublicPathMixin, public_url
from webserver.i18n import UI_LANGUAGES, _, choose_language, set_language

# import social_tornado.handlers
from webserver.models import Item, Message, Reader, ReadingState
from webserver.services.book_merge import unsupported_merge_book_ids
from webserver.services.external_index import external_index_format_paths
from webserver.services.file_metadata import write_book_metadata
from webserver.services.metadata_search import search_books, supports_simplified_keywords


messages = defaultdict(list)
CONF = loader.get_settings()


def reader_identity_error(field, *, admin=False):
    if field == "username":
        if admin:
            return {"err": "params.user.exist", "msg": _("用户名已存在")}
        return {"err": "params.username.exist", "msg": _("用户名已被使用")}
    return {"err": "params.email.exist", "msg": _("邮箱已被使用")}


def day_format(value, format="%Y-%m-%d"):
    try:
        return value.strftime(format)
    except (AttributeError, TypeError, ValueError):
        return "1990-01-01"


def website_format(value):
    links = []
    for link in value.split(";"):
        if link.startswith("douban://"):
            douban_id = link.split("//")[-1]
            links.append("<a target='_blank' href='https://book.douban.com/subject/%s/'>豆瓣</a> " % douban_id)
        elif link.startswith("isbn://"):
            douban_id = link.split("//")[-1]
            links.append("<a target='_blank' href='https://book.douban.com/isbn/%s/'>豆瓣</a> " % douban_id)
        elif link.startswith("http://"):
            links.append("<a target='_blank' href='%s'>参考链接</a> " % link)
    return ";".join(links)


def js(func):
    async def do(self, *args, **kwargs):
        try:
            rsp = func(self, *args, **kwargs)
            if asyncio.iscoroutine(rsp):
                rsp = await rsp
            if rsp is None:
                return
            if isinstance(rsp, dict):
                rsp["msg"] = rsp.get("msg", "")
        except web.Finish:
            return
        except Exception:
            logging.exception("Unhandled exception in %s", getattr(func, "__name__", "handler"))
            rsp = {"err": "exception", "msg": _("系统异常")}
        if self._finished:
            return
        # @js 也用于不继承 BaseHandler 的公开接口。
        BaseHandler.set_cors_headers(self)
        if "Cache-Control" not in self._headers:
            self.set_header("Cache-Control", "max-age=0")
        self.write(rsp)
        self.finish()
        return

    return do


def activation_required_error():
    return {"err": "user.activation_required", "msg": _("账号尚未激活")}


def auth(func=None, *, forbidden=False):
    def decorate(inner):
        def do(self, *args, **kwargs):
            if not self.current_user:
                if getattr(self, "inactive_user", None) is not None:
                    if forbidden:
                        self.set_status(403)
                    return activation_required_error()
                return {"err": "user.need_login", "msg": _("请先登录")}
            return inner(self, *args, **kwargs)

        return do

    if func is None:
        return decorate
    return decorate(func)


def is_admin(func):
    def do(self, *args, **kwargs):
        if not self.current_user:
            if getattr(self, "inactive_user", None) is not None:
                return activation_required_error()
            return {"err": "user.need_login", "msg": _("请先登录")}
        if not self.admin_user:
            return {"err": "permission.not_admin", "msg": _("当前用户非管理员")}
        return func(self, *args, **kwargs)

    return do


class BaseHandler(PublicPathMixin, web.RequestHandler):
    upgrade_requests = 0

    _path_to_env = {}
    # 添加一个锁来保护数据库连接的访问
    _db_lock = threading.Lock()

    def redirect_to_login(self, source_path=None):
        login_url = self.get_login_url()
        # A signed-in demo account can still be subject to guest permissions.
        if not self.current_user:
            source_path = self.request.uri if source_path is None else source_path
            login_url = url_concat(login_url, {"redirect": BASE_PATH + source_path})
        return self.redirect(login_url)

    def write_error(self, status_code, **kwargs):
        exc_info = kwargs.get("exc_info")
        error = exc_info[1] if exc_info else None
        if isinstance(error, web.HTTPError) and error.reason and not self.settings.get("serve_traceback"):
            # Localized reasons belong in the body; Tornado validates the HTTP
            # status line independently to prevent header injection.
            message = escape.xhtml_escape(error.reason)
            self.finish(
                "<html><title>%(code)d: %(message)s</title>"
                "<body>%(code)d: %(message)s</body></html>" % {"code": status_code, "message": message}
            )
            return
        super().write_error(status_code, **kwargs)

    def _request_summary(self) -> str:
        userid = 0
        username = "-"
        if self.current_user:
            userid = self.current_user.id
            username = self.current_user.username

        return '%s %s (%s) "%d %s"' % (
            self.request.method,
            self._redact_sensitive_uri(self.request.uri),
            self.request.remote_ip,
            userid,
            username,
        )

    @staticmethod
    def _redact_sensitive_uri(uri):
        """遮挡查询参数中的会话绑定指纹，避免进入访问日志。"""
        return re.sub(r"([?&])fp=[^&]*", r"\1fp=[redacted]", uri or "")

    def get_argument(self, name, default=None, strip=True):
        value = super().get_argument(name, default, strip)
        if value == "null":
            return default
        return value

    def get_secure_cookie(self, key):
        if key not in self.cookies_cache:
            self.cookies_cache[key] = super(BaseHandler, self).get_secure_cookie(key)
        return self.cookies_cache[key]

    @staticmethod
    def _cookie_text(value):
        if value is None:
            return ""
        if isinstance(value, bytes):
            return value.decode("utf-8")
        return str(value)

    @staticmethod
    def session_version_claim(user_id, session_version):
        return "%s:%s" % (user_id, int(session_version or 0))

    def session_version_matches(self, cookie_key, user):
        expected = self.session_version_claim(user.id, user.session_version)
        stored = self._cookie_text(self.get_secure_cookie(cookie_key))
        legacy = self.session_version_claim(user.id, 0)
        return (stored or legacy) == expected

    def clear_auth_cookies(self):
        for key in (
            "user_id",
            "admin_id",
            "admin_session_version",
            "lt",
            "session_version",
            "fingerprint_claim",
        ):
            self.clear_cookie(key)
            if hasattr(self, "cookies_cache"):
                self.cookies_cache[key] = None

    def set_secure_cookie(self, key, val, expires=None, **kwargs):
        self.cookies_cache[key] = val
        if expires:
            # Tornado 使用 expires_days 参数，需要转换为天数
            import datetime

            now = datetime.datetime.now()
            expires_days = (expires - now).total_seconds() / 86400
            super(BaseHandler, self).set_secure_cookie(key, val, expires_days=expires_days, **kwargs)
        else:
            super(BaseHandler, self).set_secure_cookie(key, val, **kwargs)
        return None

    def head(self, *args, **kwargs):
        return self.get(*args, **kwargs)

    def mark_invited(self):
        timestamp = str(int(time.time()))
        version = CONF.get("INVITE_GRANT_VERSION", "")
        self.set_secure_cookie("invited", f"{timestamp}:{version}" if version else timestamp)

    def need_invited(self):
        return CONF["INVITE_MODE"] is True

    def invited_code_is_ok(self):
        grant = self.get_secure_cookie("invited")
        if not grant:
            return False
        # Timestamp-only cookies belong to configurations that predate grant rotation.
        timestamp, _, version = escape.to_unicode(grant).partition(":")
        return (
            version == CONF.get("INVITE_GRANT_VERSION", "")
            and timestamp.isdecimal()
            and int(timestamp) > int(time.time()) - 7 * 86400
        )

    def process_auth_header(self):
        auth_header = self.request.headers.get("Authorization", "")
        if not auth_header.startswith("Basic "):
            return False
        try:
            auth_decoded = base64.decodebytes(auth_header[6:].encode("ascii")).decode("UTF-8")
        except (binascii.Error, UnicodeError):
            return False
        username, sep, password = auth_decoded.partition(":")
        if not sep:
            return False
        user = self.session.query(Reader).filter(Reader.username == username).first()
        if not user:
            return False
        if user.get_secure_password(password) != str(user.password):
            return False
        if not user.is_active():
            self._auth_header_inactive_user = user
            return False
        if not demo_mode.can_login(CONF, user):
            return False
        if not user.can_login():
            return False
        self.mark_invited()
        # HTTP Basic 认证按凭证逐请求核验，产生的会话跳过会话指纹校验。
        self._auth_via_header = True
        self.login_user(user)
        return True

    def send_error_of_demo_read_only(self):
        self.write({"err": "demo.read_only", "msg": _("演示模式为只读，无法执行此操作")})
        self.set_status(200)
        raise web.Finish()

    def should_allow_demo_request(self):
        if not demo_mode.request_is_allowed(CONF, self.request.method, self.request.path, self.current_user):
            self.send_error_of_demo_read_only()

    def send_error_of_not_invited(self):
        self.write({"err": "not_invited"})
        self.set_status(200)
        raise web.Finish()

    def should_be_invited(self):
        if self.need_invited():
            if not self.invited_code_is_ok():
                return self.send_error_of_not_invited()

    def should_be_installed(self):
        if CONF.get("installed", None) is False:
            self.write({"err": "not_installed"})
            self.set_status(200)
            raise web.Finish()

    def set_cors_headers(self):
        """Emit CORS headers only for this site's own origin.

        The JSON API is meant to be called same-origin. Never reflect arbitrary
        Origin values, and never pair a wildcard origin with credentials.
        """
        origin = self.request.headers.get("Origin") or self.request.headers.get("origin", "")
        if not origin:
            return
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return
        request_host = getattr(self.request, "host", "")
        site_url = getattr(self, "site_url", "")
        try:
            site_host = urlsplit(site_url).netloc if site_url else ""
        except ValueError:
            site_host = ""
        allowed_hosts = {host.lower() for host in (request_host, site_host) if host}
        if (
            parsed.scheme in ("http", "https")
            and parsed.scheme == getattr(self.request, "protocol", None)
            and parsed.netloc
            and parsed.netloc.lower() in allowed_hosts
            and not parsed.username
            and not parsed.password
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
        ):
            self.set_header("Access-Control-Allow-Origin", origin)
            self.set_header("Access-Control-Allow-Credentials", "true")

    def set_hosts(self):
        # site_url为完整路径，用于发邮件等
        host = self.request.headers.get("X-Forwarded-Host", self.request.host)
        self.site_url = self.request.protocol + "://" + host + BASE_PATH

        # 默认情况下，访问站内资源全部采用相对路径
        self.api_url = BASE_PATH  # API动态请求地址
        self.cdn_url = BASE_PATH  # 可缓存的资源，图片，文件

        # 如果设置有static_host配置，则改为绝对路径
        if CONF["static_host"]:
            self.api_url = self.request.protocol + "://" + host + BASE_PATH
            self.cdn_url = self.request.protocol + "://" + CONF["static_host"]

    def prepare(self):
        from webserver.services.application_upgrade import MAINTENANCE
        from webserver.version import VERSION

        self.set_header("X-Talebook-Version", VERSION)

        if MAINTENANCE.exists():
            self.set_status(503)
            self.finish({"err": "maintenance"})
            raise web.Finish()
        client_version = self.request.headers.get("X-Talebook-App-Version")
        if client_version and client_version != VERSION:
            self.set_status(409)
            self.finish({"err": "upgrade.reload"})
            raise web.Finish()
        self._upgrade_counted = True
        BaseHandler.upgrade_requests += 1
        self.set_hosts()
        self.set_i18n()
        self._sync_fingerprint_flag_cookie()
        self.process_auth_header()
        self.should_be_installed()
        self.should_allow_demo_request()
        self.should_be_invited()
        if CONF.get("SECURITY_CRAWL_ENABLED", False):
            self._apply_crawl_policy()

    def _apply_crawl_policy(self):
        """反爬策略：monitor 仅记录命中风险的请求；challenge 对高风险请求要求完成人机验证，
        验证通过后签发绑定 IP 与客户端指纹的短时放行凭据并放行。"""
        from webserver.handlers.captcha import check_captcha, crawl_challenge_enabled, issue_crawl_allowance
        from webserver.services import crawl_risk

        config = crawl_risk.get_crawl_config()
        result = crawl_risk.evaluate_request(self.request)
        if result["exempt"]:
            return
        if result["score"] > 0:
            # 只记录脱敏路径（不含查询串，避免漫画/在线图片的签名 token 进入日志）与命中信号。
            logging.warning(
                "SECURITY: crawl risk score=%d signals=%s path=%s ip=%s",
                result["score"],
                result["signals"],
                self.request.path or "",
                self.request.remote_ip,
            )
        if config["mode"] != "challenge":
            return
        if result["score"] < crawl_risk.threshold_for_level(config["level"]):
            return
        if crawl_risk.allowance_valid(self._crawl_allowance(), self.request):
            return
        # 验证码未配置/不可用时必须降级为拦截（fail-closed）
        available = crawl_challenge_enabled()
        passed, msg = check_captcha(self, "crawl", required=True)
        if passed:
            issue_crawl_allowance(self)
            return
        self.set_status(403)
        self.write({"err": "captcha.required", "scene": "crawl", "available": bool(available), "msg": msg})
        raise web.Finish()

    def _crawl_allowance(self):
        raw = self.get_secure_cookie("crawl_allowance")
        if not raw:
            return None
        try:
            return json.loads(self._cookie_text(raw))
        except (TypeError, ValueError):
            return None

    def _sync_fingerprint_flag_cookie(self):
        """向浏览器下发可读标记，仅在指纹绑定开启时提示前端上报指纹。

        默认关闭时不下发标记，前端也不会生成或发送额外请求头（零行为变化）。
        """
        if CONF.get("SECURITY_FINGERPRINT_BINDING", False):
            if self.get_cookie("tb_fp_binding") != "1":
                self.set_cookie("tb_fp_binding", "1", expires_days=7, path="/", samesite="Lax")
        elif self.get_cookie("tb_fp_binding"):
            self.clear_cookie("tb_fp_binding")

    def set_i18n(self):
        lang = self.get_cookie("i18n_redirected")
        if lang not in UI_LANGUAGES:
            lang = CONF.get("site_default_locale")
        if lang not in UI_LANGUAGES:
            lang = choose_language(accept_language=self.request.headers.get("Accept-Language", ""))
        set_language(lang)

    def initialize(self):
        self.session = self.settings["SessionMaker"]()  # 每个请求独立的 sql session
        self.db = self.settings["legacy"]
        self.cache = self.db.new_api
        self.build_time = self.settings["build_time"]
        self.default_cover = self.settings["default_cover"]
        self.admin_user = None
        self.inactive_user = None
        self._auth_header_inactive_user = None
        self._auth_via_header = False
        self.cookies_cache = {}

    def on_finish(self):
        if getattr(self, "_upgrade_counted", False):
            BaseHandler.upgrade_requests -= 1
        self.session.close()

    def static_url(self, path, **kwargs):
        if path.endswith("/"):
            prefix = self.settings.get("static_url_prefix", "/static/")
            return self.cdn_url + prefix + path
        else:
            return self.cdn_url + super(BaseHandler, self).static_url(path, **kwargs)

    @staticmethod
    def fingerprint_valid(value):
        """客户端指纹格式校验：非空、UTF-8 编码不超过 128 字节、不含控制字符。"""
        if not value:
            return False
        try:
            size = len(value.encode("utf-8"))
        except UnicodeError:
            return False
        if size > 128:
            return False
        return all(ord(ch) >= 32 and ord(ch) != 127 for ch in value)

    @staticmethod
    def fingerprint_claim(user_id, session_version, fingerprint):
        """会话级指纹绑定凭据：与会话版本、用户和当前指纹绑定，避免按账号共享。"""
        raw = "%s\0%s\0%s" % (user_id, int(session_version or 0), fingerprint)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _is_social_callback_path(self):
        path = (self.request.path or "").rstrip("/")
        return path == "/api/done" or path.endswith("/api/done")

    def request_fingerprint(self):
        header = self.request.headers.get("X-Talebook-Fingerprint")
        if header:
            return header.strip()
        # 社交登录等顶层跳转无法携带自定义请求头：仅在 /api/done/ 回调路径接受
        # 短期 cookie 或 fp 查询参数，其他路由不接受 fp 参数（避免凭据进入 URL 历史/日志）。
        if self._is_social_callback_path():
            try:
                query_fp = self.get_query_argument("fp", "")
            except Exception:
                query_fp = ""
            if query_fp:
                return query_fp.strip()
            social_fp = self.get_cookie("tb_fp_social") or ""
            if social_fp:
                return social_fp.strip()
        return (self.get_cookie("fingerprint") or "").strip()

    def _session_user_id(self):
        login_time = self.get_secure_cookie("lt")
        if not login_time or int(login_time) < int(time.time()) - 7 * 86400:
            return None
        uid = self._cookie_text(self.get_secure_cookie("user_id"))
        if not uid.isdigit():
            return None
        user = self.session.get(Reader, int(uid))
        if not user or not self.session_version_matches("session_version", user):
            self.clear_auth_cookies()
            return None
        if CONF.get("SECURITY_FINGERPRINT_BINDING", False) and not getattr(self, "_auth_via_header", False):
            # 会话指纹绑定开启时，浏览器会话必须携带与当前会话绑定的指纹；
            # 缺失、非法或不匹配则拒绝会话并清理认证 cookie（不记录指纹明文）。
            offered = self.request_fingerprint()
            bound = self._cookie_text(self.get_secure_cookie("fingerprint_claim"))
            expected = (
                self.fingerprint_claim(user.id, user.session_version, offered)
                if self.fingerprint_valid(offered)
                else ""
            )
            if not bound or not expected or not hmac.compare_digest(bound, expected):
                logging.warning(
                    "SECURITY: session fingerprint rejected for user id=%s; clearing auth cookies",
                    user.id,
                )
                self.clear_auth_cookies()
                return None
        return user.id

    def user_id(self):
        uid = self._session_user_id()
        if not uid:
            return None
        user = self.session.get(Reader, uid)
        if user is None or not user.is_active() or not user.can_login() or not demo_mode.can_login(CONF, user):
            return None
        return uid

    def get_current_user(self):
        self.inactive_user = None
        if getattr(self, "_auth_header_inactive_user", None) is not None:
            self.inactive_user = self._auth_header_inactive_user
            return None

        user_id = self.user_id()
        if user_id:
            user_id = int(user_id)
        user = self.session.get(Reader, user_id) if user_id else None

        if user is None and not user_id:
            # user_id() hides inactive accounts from identity checks; inspect the
            # signed session directly so callers can distinguish an inactive
            # account from an anonymous guest.
            raw_user_id = self._session_user_id()
            raw_user = self.session.get(Reader, raw_user_id) if raw_user_id else None
            if raw_user is not None and not raw_user.is_active():
                self.inactive_user = raw_user
                return None

        if user is not None and not user.is_active():
            self.inactive_user = user
            return None
        if user is not None and not user.can_login():
            return None
        if not demo_mode.can_login(CONF, user):
            return None

        self.admin_user = None
        admin_user = None
        admin_id = self._cookie_text(self.get_secure_cookie("admin_id"))
        if admin_id and user is not None:
            admin_user = self.session.get(Reader, int(admin_id)) if admin_id.isdigit() else None
            if (
                admin_user
                and admin_user.is_admin()
                and admin_user.is_active()
                and admin_user.can_login()
                and demo_mode.can_login(CONF, admin_user)
                and self.session_version_matches("admin_session_version", admin_user)
            ):
                self.admin_user = admin_user
            elif admin_user and not self.session_version_matches("admin_session_version", admin_user):
                self.clear_auth_cookies()
                return None
            elif admin_user:
                # An invalid admin proxy must not log out the valid ordinary user.
                self.clear_cookie("admin_id")
                self.clear_cookie("admin_session_version")
                if hasattr(self, "cookies_cache"):
                    self.cookies_cache["admin_id"] = None
                    self.cookies_cache["admin_session_version"] = None
        elif user and user.is_admin():
            self.admin_user = user
        return user

    def is_admin(self):
        if getattr(self, "inactive_user", None) is not None:
            return False
        if self.admin_user:
            return self.admin_user.is_admin() and self.admin_user.is_active()
        if not self.current_user:
            return False
        return self.current_user.is_admin() and self.current_user.is_active()

    def complete_login(self, user):
        """统一的交互式登录成功入口。

        所有交互式登录路径（密码登录、社交登录回调等）都应通过这里完成登录：
        校验并绑定当前客户端指纹（指纹绑定开启时）、使该账号其他已有会话失效
        （单账号单会话开启时），再写入当前会话 cookie。
        返回 None 表示成功，否则返回结构化错误字典。
        HTTP Basic 认证（process_auth_header）按凭证逐请求核验，不触发会话失效，
        也不参与指纹绑定。
        """
        binding = CONF.get("SECURITY_FINGERPRINT_BINDING", False)
        offered = ""
        if binding:
            offered = self.request_fingerprint()
            if not self.fingerprint_valid(offered):
                logging.warning("SECURITY: login rejected: invalid client fingerprint")
                return {"err": "params.fingerprint_invalid", "msg": _("客户端指纹无效")}
        if CONF.get("SECURITY_SINGLE_SESSION", False):
            user.invalidate_sessions()
            user.save()
        # 清理旧版本写入账号 extra 的指纹（已改为会话级签名 cookie 绑定）
        if user.extra and "fingerprint" in user.extra:
            user.editable_extra().pop("fingerprint", None)
        self.login_user(user)
        if binding:
            self.set_secure_cookie(
                "fingerprint_claim",
                self.fingerprint_claim(user.id, user.session_version, offered),
                expires_days=7,
                httponly=True,
                samesite="Lax",
            )
            # 社交登录临时指纹 cookie 用后即清，缩小暴露窗口。
            if self.get_cookie("tb_fp_social"):
                self.clear_cookie("tb_fp_social")
        return None

    def login_user(self, user):
        logging.info("LOGIN: %s - %d - %s" % (self.request.remote_ip, user.id, user.username))
        self.set_secure_cookie("user_id", str(user.id))
        self.set_secure_cookie("lt", str(int(time.time())))
        self.set_secure_cookie("session_version", self.session_version_claim(user.id, user.session_version))
        if demo_mode.is_demo_restricted(CONF, user):
            return
        user.access_time = datetime.datetime.now()
        user.editable_extra()["login_ip"] = self.request.remote_ip
        user.save()

    def add_msg(self, status, msg):
        if demo_mode.is_demo_restricted(CONF, self.current_user):
            return
        m = Message(self.user_id(), status, msg)
        if m.reader_id:
            self.session.add(m)
            self.session.commit()

    def pop_messages(self):
        if demo_mode.is_demo_restricted(CONF, self.current_user):
            return []
        if not self.current_user:
            return []
        messages = self.current_user.messages
        for m in messages:
            self.session.delete(m)
        self.session.commit()
        return messages

    def user_history(self, action, book):
        user = self.current_user
        if user is None or demo_mode.is_demo_restricted(CONF, user):
            return
        extra = user.editable_extra()
        history = extra.get(action, [])
        for val in history[:12]:
            if val["id"] == book["id"]:
                return
        val = {
            "id": book["id"],
            "title": book["title"],
            "timestamp": int(time.time()),
        }
        history.insert(0, val)
        # an item is about 100Byte, sqlite's max length is 32KB
        # we have five type of history, so make a average limit of max history
        ITEM_COUNT_LIMIT = 60  # = 32KB/100B/5
        extra[action] = history[:ITEM_COUNT_LIMIT]
        user.extra.update(extra)
        user.save()

    def last_modified(self, updated):
        """
        Generates a locale independent, english timestamp from a datetime
        object
        """
        lm = updated.strftime("day, %d month %Y %H:%M:%S GMT")
        day = {0: "Sun", 1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat"}
        lm = lm.replace("day", day[int(updated.strftime("%w"))])
        month = {
            1: "Jan",
            2: "Feb",
            3: "Mar",
            4: "Apr",
            5: "May",
            6: "Jun",
            7: "Jul",
            8: "Aug",
            9: "Sep",
            10: "Oct",
            11: "Nov",
            12: "Dec",
        }
        return lm.replace("month", month[updated.month])

    def sort(self, items, field, order):
        from calibre.library.caches import SortKey, SortKeyGenerator

        class CSSortKeyGenerator(SortKeyGenerator):
            def __init__(self, fields, fm, db_prefs):
                SortKeyGenerator.__init__(self, fields, fm, None, db_prefs)

            def __call__(self, record):
                values = tuple(self.itervals(record))
                return SortKey(self.orders, values)

        field = self.db.data.sanitize_sort_field_name(field)
        if field not in self.db.field_metadata.sortable_field_keys():
            raise web.HTTPError(400, "%s is not a valid sort field" % field)

        keyg = CSSortKeyGenerator([(field, order)], self.db.field_metadata, self.db.prefs)
        items.sort(key=keyg)

    def get_template_path(self):
        """获取模板路径"""
        return CONF.get("resource_path", "templates")

    def create_template_loader(self, template_path):
        """根据template_path创建相对应的Jinja2 Environment"""
        temp_path = template_path
        if isinstance(template_path, (list, tuple)):
            temp_path = template_path[0]

        env = BaseHandler._path_to_env.get(temp_path)
        if not env:
            logging.debug("create template env for [%s]" % template_path)
            _loader = FileSystemLoader(template_path)
            # 所有模板都是输出到浏览器的 HTML，统一开启自动转义，避免书籍标题等
            # 用户可控内容被直接当作 HTML/JS 注入（Jinja2 默认不转义）。
            env = Environment(loader=_loader, autoescape=True)
            env.filters["day"] = day_format
            env.filters["website"] = website_format
            # env.globals['gettext'] = _
            BaseHandler._path_to_env[temp_path] = env
        return env

    def render_string(self, template_name, **kwargs):
        """使用Jinja2模板引擎"""
        env = self.create_template_loader(self.get_template_path())
        t = env.get_template(template_name)
        namespace = self.get_template_namespace()
        namespace.update(kwargs)
        namespace["public_url"] = public_url
        namespace["BASE_PATH"] = BASE_PATH
        return t.render(**namespace)

    def html_page(self, template, *args, **kwargs):
        self.set_header("Cache-Control", "max-age=0")
        request = self.request
        request.user = self.current_user
        request.user_extra = {}
        request.admin_user = self.admin_user
        if request.user:
            request.user_extra = self.current_user.public_extra()
            if not request.user.avatar:
                request.user.avatar = "//tva1.sinaimg.cn/default/images/default_avatar_male_50.gif"
            else:
                request.user.avatar = request.user.avatar.replace("http://", "//")

        last_week = datetime.datetime.now() - datetime.timedelta(days=7)
        page_vars = {
            "db": self.db,
            "messages": self.pop_messages(),
            "count_all_users": self.session.query(sql_func.count(Reader.id)).scalar(),
            "count_hot_users": self.session.query(sql_func.count(Reader.id)).filter(Reader.access_time > last_week).scalar(),
            "IMG": self.cdn_url,
            "RES": self.api_url,
            "SITE_TITLE": CONF["site_title"],
        }
        vals = dict(*args, **kwargs)
        vals.update(page_vars)
        vals.update(vars())
        del vals["self"]
        self.write(self.render_string(template, **vals))

    def get_book(self, book_id, raise_exception=True):
        book_id = int(book_id)
        books = self.get_books(ids=[book_id], check_permission=False) if self.can_view_book(book_id) else []
        if not books:
            if raise_exception:
                self.write({"err": "not_found", "msg": _("抱歉，这本书不存在")})
                self.set_status(200)
                raise web.Finish()
            else:
                return None
        return books[0]

    def get_book_or_404(self, book_id):
        """获取当前访问者可见的图书，否则返回适用于文件和阅读入口的 HTTP 404。"""
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            raise web.HTTPError(404, reason=_("书籍不存在"))
        return book

    def can_view_book(self, book_id):
        """返回当前访问者是否有权查看指定图书。"""
        if not self.can_view_books():
            return False
        from webserver.services.library_access import can_view_book

        return can_view_book(self.session, book_id, self.user_id(), self.is_admin())

    def can_view_books(self):
        """Return whether the current visitor may browse the library."""
        # Guests retain the public browsing default; an explicit uppercase V
        # disables browsing for a logged-in reader, including administrators.
        return self.current_user is None or self.current_user.can_view()

    def _get_private_book_ids(self):
        """返回当前用户无权查看的书籍 ID 集合（不含浏览权限时包含全部书籍）"""
        if not self.can_view_books():
            return set(self.cache.all_book_ids())
        from webserver.services.library_access import private_book_ids

        return private_book_ids(self.session, self.user_id(), self.is_admin())

    def can_use_audio_studio(self):
        return self.is_admin() or bool(
            self.current_user
            and self.current_user.can_read()
            and CONF.get("ALLOW_AUDIOBOOK_STUDIO", True) is True
            and CONF.get("AUDIOBOOK_ENABLED", True)
        )

    def is_book_owner(self, book_id, user_id):
        auto = int(CONF.get("auto_login", 0))
        if auto:
            return True

        query = self.session.query(Item)
        query = query.filter(Item.book_id == book_id)
        query = query.filter(Item.collector_id == user_id)
        return query.count() > 0

    async def save_book_meta(self, book_id, fmt=None, cover=None):
        result = {"id": book_id, "formats": []}
        try:
            book = self.get_book(book_id, raise_exception=False)
            if not book:
                return dict(result, err="book.not_found", msg=_("书籍不存在"))

            result["title"] = book["title"]
            logging.info("[SAVE_META] save meta for book id:%d, fmt:%s", book_id, fmt or "ALL")
            external_formats = external_index_format_paths(self.session, book_id)
            writable_formats = []
            for f in ("epub", "azw3", "pdf"):
                if fmt and f != fmt.lower():
                    continue
                if f.upper() in external_formats:
                    result["formats"].append(
                        {
                            "format": f.upper(),
                            "err": "external.index.readonly",
                            "msg": _("仅索引书籍不会写入原始文件元数据"),
                        }
                    )
                elif f"fmt_{f}" in book:
                    writable_formats.append((f, book[f"fmt_{f}"]))

            if not writable_formats:
                if result["formats"]:
                    return dict(result, err="external.index.readonly", msg=_("仅索引书籍不会写入原始文件元数据"))
                if fmt:
                    return dict(result, err="format.not_supported", msg=_("书籍没有指定的格式：%s") % fmt.upper())
                return dict(result, err="format.not_supported", msg=_("书籍没有支持的格式（需要 EPUB、AZW3 或 PDF）"))

            mi = self.db.get_metadata(book_id, index_is_id=True)
            if not mi:
                return dict(result, err="book.meta.not_found", msg=_("无法获取书籍元数据"))

            if mi.title:
                mi.title_sort = utils.super_strip(mi.title)
            if mi.authors:
                mi.author_sort = utils.super_strip(mi.authors[0])
            result["formats"].extend(await write_book_metadata(self.db, book_id, writable_formats, mi, cover))

            succeeded = [x["format"] for x in result["formats"] if x["err"] == "ok"]
            failed = ["%s (%s)" % (x["format"], x["msg"]) for x in result["formats"] if x["err"] != "ok"]
            if succeeded:
                msg = _("成功将元数据同步到文件：%s") % ", ".join(succeeded)
                if failed:
                    msg += _("；失败：%s") % ", ".join(failed)
                return dict(result, err="ok", msg=msg)
            return dict(result, err="save.failed", msg=_("同步元数据失败：%s") % ", ".join(failed))
        except Exception:
            logging.exception("[SAVE_META] Error processing book %d", book_id)
            return dict(result, err="internal", msg=_("无法读取书库元数据，请查看服务器日志"))

    def get_books(self, *args, **kwargs):
        check_permission = kwargs.pop("check_permission", True)
        _ts = time.time()
        books = self.db.get_data_as_dict(*args, **kwargs)
        logging.debug("[%5d ms] select books from library  (count = %d)" % (int(1000 * (time.time() - _ts)), len(books)))

        item = Item()
        empty_item = item.to_dict()
        empty_item["collector"] = self.session.query(Reader).order_by(Reader.id).first()
        ids = [book["id"] for book in books]
        items = self.session.query(Item).filter(Item.book_id.in_(ids)).all() if ids else []
        maps = {}
        for b in items:
            d = b.to_dict()
            c = b.collector.to_dict() if b.collector else empty_item["collector"]
            d["collector"] = c
            maps[b.book_id] = d
        for book in books:
            book.update(maps.get(book["id"], empty_item))
        if check_permission:
            private_book_ids = self._get_private_book_ids()
            books = [book for book in books if book["id"] not in private_book_ids]
        logging.debug("[%5d ms] select books from database (count = %d)" % (int(1000 * (time.time() - _ts)), len(books)))
        return books

    def attach_merge_eligibility(self, books):
        mergeable_ids = set()
        user = self.current_user
        if books and user and user.can_edit() and user.can_delete() and not demo_mode.is_demo_restricted(CONF, user):
            book_ids = {book["id"] for book in books}
            if not (self.is_admin() or int(CONF.get("auto_login", 0))):
                owned = self.session.query(Item.book_id).filter(Item.book_id.in_(book_ids), Item.collector_id == user.id)
                book_ids = {book_id for (book_id,) in owned}
            mergeable_ids = book_ids - unsupported_merge_book_ids(self.session, book_ids)
        for book in books:
            book["can_merge"] = book["id"] in mergeable_ids
        return books

    def attach_reading_states(self, formatted_books):
        """给已格式化的书籍列表附加当前登录用户的阅读状态（收藏/书架/已读等），用于封面角标展示。"""
        user_id = self.user_id()
        state_map = {}
        if user_id and formatted_books:
            ids = [b["id"] for b in formatted_books]
            states = (
                self.session.query(ReadingState).filter(ReadingState.reader_id == user_id, ReadingState.book_id.in_(ids)).all()
            )
            state_map = {s.book_id: s for s in states}
        for b in formatted_books:
            b["state"] = utils.ReadingStateFormatter.format_reading_state(state_map.get(b["id"]))
        return formatted_books

    def count_increase(self, book_id, **kwargs):
        if demo_mode.is_demo_restricted(CONF, self.current_user):
            return
        try:
            item = self.session.query(Item).filter(Item.book_id == book_id).one()
        except:
            item = Item()
            item.book_id = book_id
            try:
                item.create_time = self.cache.field_for("timestamp", book_id)
            except Exception:
                item.create_time = datetime.datetime.now()

        item.count_guest += kwargs.get("count_guest", 0)
        item.count_visit += kwargs.get("count_visit", 0)
        item.count_download += kwargs.get("count_download", 0)
        item.save()

    def use_simplified_keywords(self, query):
        return supports_simplified_keywords(query)

    async def search_library(self, query):
        return await search_books(self.cache, query)

    def search_for_books(self, query):
        self.search_restriction = ""
        return self.db.search_getting_ids(
            (query or "").strip(),
            self.search_restriction,
            sort_results=False,
            use_virtual_library=False,
        )

    def _sql_exclude_private_books(self, column="book"):
        """返回用于排除当前用户不可见私有书籍的 SQL WHERE 片段与参数。"""
        private_book_ids = self._get_private_book_ids()
        if not private_book_ids:
            return "", ()
        return (
            " WHERE %s NOT IN (SELECT value FROM json_each(?))" % column,
            (json.dumps(sorted(private_book_ids)),),
        )

    def all_tags_with_count(self):
        where, params = self._sql_exclude_private_books("book")
        sql = (
            """SELECT tags.name, count(distinct book) as count
        FROM tags left join books_tags_link on tags.id = books_tags_link.tag
        %s group by tags.id"""
            % where
        )
        with self._db_lock:
            rows = self.cache.backend.conn.get(sql, params) if params else self.cache.backend.conn.get(sql)
            tags = dict((i[0], i[1]) for i in rows)
        return tags

    def get_category_with_count(self, field):
        table = field if field in ["series"] else field + "s"
        name_column = "A.rating as name" if field in ["rating"] else "A.name"
        where, params = self._sql_exclude_private_books("B.book")
        args = {"table": table, "field": field, "name_column": name_column, "where": where}
        sql = (
            """SELECT A.id, %(name_column)s, count(distinct book) as count
            FROM %(table)s as A left join books_%(table)s_link as B
            on A.id = B.%(field)s%(where)s group by A.id"""
            % args
        )
        logging.debug(sql)
        with self._db_lock:
            rows = self.cache.backend.conn.get(sql, params) if params else self.cache.backend.conn.get(sql)
        items = [{"id": a, "name": b, "count": c} for a, b, c in rows]
        if field == "author":
            # Calibre stores commas in author names as pipes; its public API
            # and search use the decoded name, as do book-detail author links.
            for item in items:
                item["name"] = item["name"].replace("|", ",")
        return items

    def books_by_id(self):
        sql = "SELECT id FROM books order by id desc"
        with self._db_lock:
            ids = [v[0] for v in self.cache.backend.conn.get(sql)]
        return ids

    def get_argument_start(self):
        start = self.get_argument("start", 0)
        try:
            start = int(start)
        except:
            start = 0
        return max(0, start)


class ListHandler(BaseHandler):
    def get_item_books(self, category, name):
        books = []
        item_id = self.cache.get_item_id(category, name)
        if item_id:
            ids = self.db.get_books_for_category(category, item_id)
            books = self.db.get_data_as_dict(ids=ids)
        return books

    def do_sort(self, items, field, ascending):
        items.sort(key=lambda x: x[field], reverse=not ascending)

    def sort_books(self, items, field):
        fm = self.db.field_metadata
        keys = frozenset(fm.sortable_field_keys())
        if field in keys:
            ascending = fm[field]["datatype"] not in (
                "rating",
                "datetime",
                "series",
                "timestamp",
            )
            self.do_sort(items, field, ascending)
        else:
            self.do_sort(items, "id", False)
        return None

    def render_book_list(self, all_books, ids=None, title=None, sort_by_id=False):
        start = self.get_argument_start()
        max_size = max(int(CONF.get("DEFAULT_PAGE_SIZE", 60)), 60)
        try:
            size = int(self.get_argument("size"))
        except:
            size = max_size
        delta = min(max(size, 1), max_size)

        private_book_ids = self._get_private_book_ids()
        if ids:
            ids = [book_id for book_id in ids if book_id not in private_book_ids]
            count = len(ids)
            page_ids = ids[start : start + delta]
            books = self.get_books(ids=page_ids, check_permission=False) if page_ids else []
            if sort_by_id:
                # 归一化，按照 id 从大到小排列。
                self.do_sort(books, "id", False)
            else:
                # Calibre can return books in the shared library view's order.
                positions = {book_id: index for index, book_id in enumerate(page_ids)}
                books.sort(key=lambda book: positions[book["id"]])
        else:
            all_books = [b for b in all_books if b["id"] not in private_book_ids]
            count = len(all_books)
            books = all_books[start : start + delta]
        return {
            "err": "ok",
            "title": title,
            "total": count,
            "books": self.format_books(books),
        }

    async def stream_book_list(self, all_books, ids=None, title=None, sort_by_id=False):
        import json

        start = self.get_argument_start()
        delta = 60

        private_book_ids = self._get_private_book_ids()
        if ids:
            ids = [book_id for book_id in ids if book_id not in private_book_ids]
            count = len(ids)
            books = self.get_books(ids=ids[start : start + delta], check_permission=False)
            if sort_by_id:
                self.do_sort(books, "id", False)
        else:
            all_books = [b for b in all_books if b["id"] not in private_book_ids]
            count = len(all_books)
            books = all_books[start : start + delta]

        self.set_cors_headers()
        self.set_header("Cache-Control", "max-age=0")
        self.set_header("Content-Type", "application/x-ndjson")
        self.set_header("X-Accel-Buffering", "no")

        meta = {
            "err": "ok",
            "title": title,
            "total": count,
        }
        self.write(json.dumps(meta, ensure_ascii=False) + "\n")
        await self.flush()
        logging.info("[STREAM] 书单元信息已发送 (total=%d)", count)

        formatted_books = self.format_books(books)
        for b in formatted_books:
            title_val = b.get("title", "?")
            book_json = json.dumps(b, ensure_ascii=False)
            self.write(book_json + "\n")
            await self.flush()
            logging.info("[STREAM] 已发送: %s", title_val)

        self.finish()

    def format_books(self, books):
        return self.attach_reading_states([self.fmt(book) for book in books])

    def fmt(self, b):
        return utils.BookFormatter(self, b).format()
