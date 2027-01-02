#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import datetime
import hashlib
import json
import logging
import re
import time
from collections import deque
from functools import lru_cache

import tornado.escape
from sqlalchemy.exc import IntegrityError
from tornado import web

from webserver import demo_mode, loader, utils
from webserver.base_path import public_url
from webserver.handlers.base import BaseHandler, auth, js, reader_identity_error
from webserver.handlers.captcha import check_captcha
from webserver.i18n import UI_LANGUAGES, _
from webserver.models import Device, Message, Reader, is_duplicate_key_error
from webserver.plugins.push.base import PUSH_CAPABILITY
from webserver.services.mail import MailService
from webserver.services.plugin_runtime import PluginRuntime, ensure_runtime_installations
from webserver.settings import settings as default_settings
from webserver.version import VERSION


CONF = loader.get_settings()
COOKIE_REDIRECT = "login_redirect"


class Done(BaseHandler):
    def update_userinfo(self):
        if int(CONF.get("auto_login", 0)):
            return

        user_id = self.get_secure_cookie("user_id")
        user = self.session.query(Reader).get(int(user_id)) if user_id else None
        if not user:
            return None
        if not user.is_active():
            return user
        socials = user.social_auth.all()
        if not socials:
            return None

        si = socials[0]
        user.check_and_update(si)
        if not user.extra:
            logging.info("init new user %s", user.id)
            user.init(si, set_username=False)
        return user

    def get(self):
        user = self.update_userinfo()
        if not user:
            raise web.HTTPError(403, reason=_("请先登录"))
        if not demo_mode.can_login(CONF, user):
            raise web.HTTPError(403, reason=_("演示模式仅允许指定账号登录"))
        if not user:
            raise web.HTTPError(403, reason=_("请先登录"))
        if not user.is_active():
            raise web.HTTPError(403, reason=_("账号尚未激活"))
        if not user.can_login():
            raise web.HTTPError(403, reason=_("无权登录"))
        error = self.complete_login(user)
        if error:
            raise web.HTTPError(403, reason=error.get("msg", _("请先登录")))
        url = self.get_secure_cookie(COOKIE_REDIRECT)
        self.clear_cookie(COOKIE_REDIRECT)
        redirect = self.get_query_argument("redirect", "")
        if redirect.startswith("/") and not redirect.startswith("//") and not re.search(r"[\\\x00-\x1f\x7f]", redirect):
            return self.redirect(redirect)
        return self.redirect(url or "/")


class UserUpdate(BaseHandler):
    @js
    @auth
    def post(self):
        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数无效")}

        fields = {}
        for key in ("nickname", "password0", "password1", "password2", "kindle_email"):
            value = data.get(key, "")
            if not isinstance(value, str):
                return {"err": "params.invalid", "msg": _("参数无效")}
            fields[key] = value

        user = self.current_user
        nickname = fields["nickname"]
        if nickname:
            nickname = nickname.strip()
            if len(nickname) > 0:
                if len(nickname) < 3:
                    return {"err": "params.nickname.invald", "msg": _("昵称无效")}
                user.name = nickname

        p0 = fields["password0"].strip()
        p1 = fields["password1"].strip()
        p2 = fields["password2"].strip()
        password_changed = False
        if len(p0) > 0:
            if user.get_secure_password(p0) != user.password:
                return {"err": "params.password.error", "msg": _("密码错误")}
            if p1 != p2 or len(p1) < 8 or len(p1) > 20 or not re.match(Reader.RE_PASSWORD, p1):
                return {"err": "params.password.invalid", "msg": _("密码无效")}
            user.set_secure_password(p1)
            user.invalidate_sessions()
            password_changed = True

        ke = fields["kindle_email"].strip()
        if len(ke) > 0:
            if not Reader.is_valid_email(ke):
                return {"err": "params.email.invalid", "msg": _("Kindle地址无效")}
            user.editable_extra()["kindle_email"] = ke

        try:
            user.save()
            if password_changed:
                self.set_secure_cookie("session_version", self.session_version_claim(user.id, user.session_version))
            self.add_msg("success", _("Settings saved."))
            return {"err": "ok"}
        except:
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


class SignUp(BaseHandler):
    async def send_active_email(self, user):
        code = user.issue_activation_code()
        if not code:
            return
        link = "%s/api/active/%s/%s" % (self.site_url, user.username, code)
        args = {
            "site_title": CONF["site_title"],
            "username": user.username,
            "active_link": link,
        }
        mail_subject = CONF["SIGNUP_MAIL_TITLE"] % args
        mail_to = user.email
        mail_from = CONF["smtp_username"]
        mail_body = CONF["SIGNUP_MAIL_CONTENT"] % args
        self.session.commit()
        await asyncio.to_thread(MailService().send_mail, mail_from, mail_to, mail_subject, mail_body)

    @js
    async def post(self):
        # 检查是否允许注册
        if not CONF["ALLOW_REGISTER"]:
            return {"err": "register.disabled", "msg": _("注册功能已关闭")}

        # 检查人机验证
        passed, msg = check_captcha(self, "register")
        if not passed:
            return {"err": "captcha.invalid", "msg": msg}

        email = self.get_argument("email", "").strip()
        nickname = self.get_argument("nickname", "").strip()
        username = self.get_argument("username", "").strip().lower()
        password = self.get_argument("password", "").strip()
        if not nickname or not username or not password:
            return {"err": "params.invalid", "msg": _("用户名或密码无效")}

        if not Reader.is_valid_email(email):
            return {"err": "params.email.invalid", "msg": _("Email无效")}
        if len(username) < 2 or len(username) > 20 or not re.match(Reader.RE_USERNAME, username):
            return {"err": "params.username.invalid", "msg": _("用户名无效")}
        if len(password) < 8 or len(password) > 20 or not re.match(Reader.RE_PASSWORD, password):
            return {"err": "params.password.invalid", "msg": _("密码无效")}

        identity = {"username": username, "email": email}
        field = Reader.identity_conflict(self.session, **identity)
        if field:
            return reader_identity_error(field)
        user = Reader()
        user.username = username
        user.name = nickname
        user.email = email
        user.avatar = CONF["avatar_service"] + "/avatar/" + hashlib.md5(email.encode("UTF-8")).hexdigest()
        user.create_time = datetime.datetime.now()
        user.update_time = datetime.datetime.now()
        user.access_time = datetime.datetime.now()
        user.active = False
        user.extra = {"kindle_email": ""}
        user.set_secure_password(password)
        default_perm = CONF.get("DEFAULT_USER_PERMISSION", "")
        if default_perm:
            user.set_permission(default_perm)
        try:
            self.session.add(user)
            user.save()
        except Exception as error:
            self.session.rollback()
            if is_duplicate_key_error(error):
                field = Reader.identity_conflict(self.session, **identity)
                if field:
                    return reader_identity_error(field)
            logging.exception("Unable to save registered reader")
            return {"err": "db.error", "msg": _("系统异常，请重试或更换注册信息")}
        try:
            await self.send_active_email(user)
        except Exception:
            logging.exception("Unable to send activation email to new reader %s", user.username)
            return {
                "err": "email.server_error",
                "msg": _("账号已创建，但激活邮件发送失败，请稍后重发激活邮件或联系管理员"),
            }
        return {"err": "ok"}


class UserSendActive(SignUp):
    @js
    async def get(self):
        # An inactive account may resend its own activation email even though it
        # cannot pass @auth or use any other protected endpoint.
        user = self.current_user or getattr(self, "inactive_user", None)
        if not user:
            return {"err": "user.need_login", "msg": _("请先登录")}
        try:
            await self.send_active_email(user)
        except Exception:
            logging.exception("Unable to resend activation email to reader %s", user.username)
            return {"err": "email.server_error", "msg": _("激活邮件发送失败，请稍后重试或联系管理员")}
        return {"err": "ok"}

    def post(self):
        return self.get()


@lru_cache(maxsize=4096)
def activation_attempts(ip):
    # shortcut: per-process quota, use a shared limiter for multi-worker deployments.
    return deque()


class UserActive(BaseHandler):
    def _request_summary(self):
        return f"{self.request.method} /api/active/[redacted] ({self.request.remote_ip})"

    def get(self, username, code):
        attempts = activation_attempts(self.request.remote_ip)
        now = time.monotonic()
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 10:
            raise web.HTTPError(429)
        attempts.append(now)

        if not Reader.activate(self.session, username, code):
            self.session.rollback()
            raise web.HTTPError(403, reason=_("激活码无效"))
        self.session.commit()
        self.redirect("/active/success")

    post = get


class SignIn(BaseHandler):
    @js
    def post(self):
        return self.sign_in()

    def sign_in(self):
        # 检查人机验证
        passed, msg = check_captcha(self, "login")
        if not passed:
            return {"err": "captcha.invalid", "msg": msg}

        username = self.get_argument("username", "").strip().lower()
        password = self.get_argument("password", "").strip()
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
        if not user.is_active():
            return {"err": "user.activation_required", "msg": _("账号尚未激活")}
        if not user.can_login():
            return {"err": "permission", "msg": _("无权登录")}
        logging.debug("PERM = %s", user.permission)

        # 检查并迁移密码从 SHA256 到 bcrypt
        if not demo_mode.is_demo_restricted(CONF, user) and user.migrate_password(password):
            user.save()
            logging.info("User (id=%d, username=%s) has been migrated from SHA256 to bcrypt", user.id, user.username)

        error = self.complete_login(user)
        if error:
            return error
        return {"err": "ok", "msg": "ok"}


class UserReset(BaseHandler):
    @js
    async def post(self):
        # 检查人机验证
        passed, msg = check_captcha(self, "reset")
        if not passed:
            return {"err": "captcha.invalid", "msg": msg}

        email = self.get_argument("email", "").strip().lower()
        username = self.get_argument("username", "").strip().lower()
        if not username or not email:
            return {"err": "params.invalid", "msg": _("用户名或邮箱错误")}
        user = self.session.query(Reader).filter(Reader.username == username, Reader.email == email).first()
        if not user:
            return {"err": "params.no_user", "msg": _("无此用户")}

        old_password = user.password
        old_salt = user.salt
        new_password = user.reset_password()

        args = {
            "site_title": CONF["site_title"],
            "username": user.username,
            "password": new_password,
        }
        mail_subject = CONF["RESET_MAIL_TITLE"] % args
        mail_to = user.email
        mail_from = CONF["smtp_username"]
        mail_body = CONF["RESET_MAIL_CONTENT"] % args

        # 等待真实发送结果后再保存新密码，避免发送失败时旧密码失效且新密码未知
        try:
            await asyncio.to_thread(MailService().send_mail, mail_from, mail_to, mail_subject, mail_body)
        except Exception:
            logging.exception("Unable to send password reset email to reader %s", user.username)
            user.password = old_password
            user.salt = old_salt
            return {"err": "email.server_error", "msg": _("邮件发送失败，密码未重置，请稍后重试")}

        try:
            user.save()
        except Exception:
            logging.exception("Unable to save reset password for reader %s", user.username)
            self.session.rollback()
            return {"err": "db.error", "msg": _("系统繁忙")}

        self.add_msg("success", _("你刚刚重置了密码"))
        return {"err": "ok"}


class SignOut(BaseHandler):
    @js
    def get(self):
        if not self.current_user and getattr(self, "inactive_user", None) is None:
            return {"err": "user.need_login", "msg": _("请先登录")}
        self.sign_out()
        return {"err": "ok", "msg": _("你已成功退出登录。")}

    def sign_out(self):
        user_id = self.user_id()
        if user_id is not None:
            from webserver.handlers.assistant import close_user_assistant_sockets

            close_user_assistant_sockets(user_id, reason="signed out")
        self.clear_auth_cookies()


class UserMessages(BaseHandler):
    @js
    def get(self):
        user = self.current_user
        rsp = {
            "err": "ok",
            "messages": [],
        }

        if user:
            for msg in user.messages:
                if not msg.unread:
                    continue
                m = {
                    "id": msg.id,
                    "title": msg.title,
                    "status": msg.status,
                    "create_time": msg.create_time.strftime("%Y-%m-%d %H:%M:%S"),
                    "data": msg.data,
                }
                rsp["messages"].append(m)
        return rsp

    @js
    @auth
    def post(self):
        data = tornado.escape.json_decode(self.request.body)
        if "id" not in data:
            return {"err": "params.invalid", "msg": _("ID错误")}
        msg = self.session.query(Message).filter(Message.id == data["id"], Message.reader_id == self.user_id()).first()
        if not msg:
            return {"err": "params.not_found", "msg": _("查无此ID")}

        msg.unread = False
        msg.update_time = datetime.datetime.now()
        msg.save()
        return {"err": "ok"}


class UserInfo(BaseHandler):
    def get_sys_info(self):
        from sqlalchemy import func

        db = self.db
        last_week = datetime.datetime.now() - datetime.timedelta(days=7)
        count_all_users = self.session.query(func.count(Reader.id)).scalar()
        count_hot_users = self.session.query(func.count(Reader.id)).filter(Reader.access_time > last_week).scalar()
        if not self.can_view_books():
            books_count = tags_count = authors_count = publishers_count = series_count = formats_count = 0
            with self._db_lock:
                last_modified = db.last_modified().strftime("%Y-%m-%d")
        else:
            private_book_ids = self._get_private_book_ids()
            # 使用BaseHandler的锁来保护数据库连接的访问
            with self._db_lock:
                books_count = len(self.cache.all_book_ids() - private_book_ids)
                if private_book_ids:
                    # 与分类列表一致：只统计当前访问者可见书籍关联的分类与格式。
                    where = " WHERE book NOT IN (SELECT value FROM json_each(?))"
                    params = (json.dumps(sorted(private_book_ids)),)
                    counts = {}
                    for key, table, column in (
                        ("tags", "books_tags_link", "tag"),
                        ("authors", "books_authors_link", "author"),
                        ("publishers", "books_publishers_link", "publisher"),
                        ("series", "books_series_link", "series"),
                        ("formats", "data", "format"),
                    ):
                        sql = "SELECT COUNT(DISTINCT %s) FROM %s%s" % (column, table, where)
                        counts[key] = self.cache.backend.conn.get(sql, params)[0][0]
                    formats_count = counts["formats"]
                    tags_count = counts["tags"]
                    authors_count = counts["authors"]
                    publishers_count = counts["publishers"]
                    series_count = counts["series"]
                else:
                    # 获取格式数量
                    sql = "SELECT COUNT(DISTINCT format) FROM data"
                    formats_count = self.cache.backend.conn.get(sql)[0][0]
                    tags_count = len(db.all_tags())
                    authors_count = len(db.all_authors())
                    publishers_count = len(db.all_publishers())
                    series_count = len(db.all_series())
                last_modified = db.last_modified().strftime("%Y-%m-%d")

        from webserver.services.ai_assistant import ai_configured, assistant_enabled, effective_ai_settings

        ai_settings = effective_ai_settings(CONF, self.session)
        sidebar_html = CONF["SIDEBAR_EXTRA_HTML"]
        if sidebar_html == default_settings["SIDEBAR_EXTRA_HTML"]:
            # Prefix only the built-in logo; administrator HTML stays untouched.
            sidebar_html = sidebar_html.replace('src="/logo/link.png"', f'src="{public_url("/logo/link.png")}"')

        return {
            "books": books_count,
            "tags": tags_count,
            "authors": authors_count,
            "publishers": publishers_count,
            "series": series_count,
            "formats": formats_count,
            "mtime": last_modified,
            "users": count_all_users,
            "active": count_hot_users,
            "version": VERSION,
            "title": CONF["site_title"],
            "socials": [] if demo_mode.is_demo_mode(CONF) else CONF["SOCIALS"],
            "friends": CONF["FRIENDS"],
            "footer": CONF["FOOTER"],
            "footer_extra_html": CONF["FOOTER_EXTRA_HTML"],
            "sidebar_extra_html": sidebar_html,
            "header": CONF["HEADER"],
            "show_sidebar_sys": CONF.get("SHOW_SIDEBAR_SYS", True),
            "show_network_library": CONF.get("SHOW_NETWORK_LIBRARY", True),
            "main_page_require_login": CONF.get("MAIN_PAGE_REQUIRE_LOGIN", False),
            "opds_enabled": CONF.get("OPDS_ENABLED", True),
            "webdav_enabled": CONF.get("ENABLE_WEBDAV_SERVICE", True),
            "ai_enabled": CONF.get("AI_ENABLED", False) is True,
            "mcp_enabled": CONF.get("AI_ENABLED", False) is True,
            "FEEDBACK_URL": CONF["FEEDBACK_URL"],
            "allow": {
                "register": CONF["ALLOW_REGISTER"] and not demo_mode.is_demo_mode(CONF),
                "download": CONF["ALLOW_GUEST_DOWNLOAD"],
                "push": CONF["ALLOW_GUEST_PUSH"],
                "read": CONF["ALLOW_GUEST_READ"],
                "FEEDBACK": CONF["ALLOW_FEEDBACK"],
            },
            "upload": {
                "max_books": CONF["MAX_UPLOAD_BOOKS"],
                "chunk_enabled": CONF.get("UPLOAD_CHUNK_ENABLED", True),
                "chunk_threshold": utils.parse_size_safe(CONF.get("UPLOAD_CHUNK_THRESHOLD", "8MB"), "8MB"),
                "chunk_size": utils.parse_size_safe(CONF.get("UPLOAD_CHUNK_SIZE", "4MB"), "4MB"),
            },
            "security": {
                "fingerprint_binding": bool(CONF.get("SECURITY_FINGERPRINT_BINDING", False)),
                "crawl_challenge": bool(
                    CONF.get("SECURITY_CRAWL_ENABLED", False) and CONF.get("SECURITY_CRAWL_MODE") == "challenge"
                ),
            },
            "demo_mode": demo_mode.is_demo_mode(CONF),
            "ai_assistant_enabled": assistant_enabled(ai_settings),
            "ai_assistant_configured": assistant_enabled(ai_settings) and ai_configured(ai_settings),
        }

    def get_user_info(self, detail):
        user = self.current_user
        d = {
            "avatar": "https://tva1.sinaimg.cn/default/images/default_avatar_male_50.gif",
            "is_login": False,
            "can_use_audio_studio": False,
            "is_admin": False,
            "can_merge_books": False,
            "nickname": "",
            "email": "",
            "kindle_email": "",
            "extra": {},
        }

        if not user:
            return d

        created = user.create_time
        # SQLite can reuse a deleted reader's primary key.
        account_origin = created.isoformat() if created else user.username
        account_key = f"user-info:{user.id}:{account_origin}"

        # 演示模式下，配置的 demo 账号即使数据库中不是真实管理员，也展示“管理员面板”
        # 入口，用于呈现只读的伪造管理员体验；handler 层单独保证不会暴露真实数据或写入。
        is_demo_fake_admin = demo_mode.is_demo_mode(CONF) and demo_mode.is_demo_user(CONF, user)
        d.update(
            {
                "is_login": True,
                "id": hashlib.sha256(account_key.encode("utf-8")).hexdigest(),
                "is_admin": user.is_admin() or is_demo_fake_admin,
                "can_merge_books": user.can_edit() and user.can_delete() and not is_demo_fake_admin,
                "can_use_audio_studio": self.can_use_audio_studio(),
                "is_active": user.is_active(),
                "nickname": user.name or "",
                "username": user.username,
                "email": user.email,
                "extra": {},
                "create_time": created.strftime("%Y-%m-%d %H:%M:%S") if created else "",
            }
        )
        if user and user.avatar:
            gravatar_url = "https://www.gravatar.com"
            d["avatar"] = user.avatar.replace("http://", "https://").replace(gravatar_url, CONF["avatar_service"])
        if user and user.extra:
            d["kindle_email"] = user.extra.get("kindle_email", "")
            if detail:
                for k, v in user.public_extra().items():
                    if k.endswith("_history"):
                        ids = [b["id"] for b in v][:24]
                        books = self.get_books(ids=ids)
                        visible_books = {b["id"]: b for b in books}
                        n = []
                        for b in v:
                            if b["id"] not in visible_books:
                                continue
                            b = dict(b, comments=visible_books[b["id"]].get("comments") or "")
                            b["img"] = self.cdn_url + "/get/cover/%(id)s.jpg?t=%(timestamp)s" % b
                            b["href"] = "/book/%(id)s" % b
                            n.append(b)
                        v = n[:12]

                    d["extra"][k] = v

        return d

    @js
    def get(self):
        if CONF.get("installed", None) is False:
            return {"err": "not_installed"}

        detail = self.get_argument("detail", "")
        rsp = {
            "err": "ok",
            "cdn": self.cdn_url,
            "sys": self.get_sys_info() if not detail else {},
            "user": self.get_user_info(detail),
        }
        return rsp


class SiteLocale(web.RequestHandler):
    @js
    def get(self):
        self.set_header("Cache-Control", "no-store")
        locale = CONF.get("site_default_locale")
        return {"err": "ok", "site_default_locale": locale if locale in UI_LANGUAGES else ""}


class Welcome(BaseHandler):
    def should_be_invited(self):
        pass

    @js
    def get(self):
        if not self.need_invited():
            return {"err": "free", "msg": _("无需访问码")}
        if self.invited_code_is_ok():
            return {"err": "free", "msg": _("已输入访问码")}
        return {"err": "ok", "msg": "", "welcome": CONF["INVITE_MESSAGE"]}

    @js
    def post(self):
        return self.submit_invite_code()

    def submit_invite_code(self):
        # 检查人机验证
        passed, msg = check_captcha(self, "welcome")
        if not passed:
            return {"err": "captcha.invalid", "msg": msg}

        code = self.get_argument("invite_code", None)
        if not code or code != CONF["INVITE_CODE"]:
            return {"err": "params.invalid", "msg": _("访问码无效")}
        self.mark_invited()
        return {"err": "ok", "msg": ""}


class UserDevices(BaseHandler):
    """管理当前用户的阅读设备"""

    @js
    @auth
    def get(self):
        ensure_runtime_installations(self.session, CONF)
        user_id = self.user_id()
        devices = self.session.query(Device).filter(Device.reader_id == user_id).all()
        personal = [d.to_dict() for d in devices]
        # Merge global devices from admin settings (not cached, so changes take effect immediately)
        global_devices = CONF.get("DEVICES", []) or []
        used_names = {d["name"] for d in personal}
        result = personal + [g for g in global_devices if g.get("name") not in used_names]
        device_types = []
        for provider in PluginRuntime(self.session, CONF).enabled_providers(PUSH_CAPABILITY):
            device_type = (provider.manifest.get("ui") or {}).get("device_type")
            if not device_type:
                continue
            device_types.append(
                {
                    "text": provider.manifest["name"],
                    "value": device_type,
                    "default_port": provider.default_port,
                }
            )
        return {"err": "ok", "devices": result, "device_types": device_types}

    def _zero_port_device_types(self):
        """返回默认端口为 0 的设备类型（如 Kindle 邮箱推送）。"""
        providers = PluginRuntime(self.session, CONF).registry.providers()
        return {
            (provider.manifest.get("ui") or {}).get("device_type")
            for provider in providers
            if PUSH_CAPABILITY in (provider.manifest.get("capabilities") or [])
            and (provider.manifest.get("ui") or {}).get("default_port") == 0
        } - {None, ""}

    @js
    @auth
    def post(self):
        user_id = self.user_id()
        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}

        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数无效")}

        devices_data = data.get("devices", [])
        if not isinstance(devices_data, list) or len(devices_data) > 50:
            return {"err": "params.invalid", "msg": _("参数无效")}

        zero_port_types = self._zero_port_device_types()
        validated_devices = []
        for d in devices_data:
            if not isinstance(d, dict):
                return {"err": "params.invalid", "msg": _("参数无效")}

            fields = {}
            for key, default, max_length in (
                ("name", "", 64),
                ("type", "duokan", 32),
                ("ip", "", 128),
                ("schema", "http", 8),
                ("mailbox", "", 256),
            ):
                value = d.get(key, default)
                if not isinstance(value, str) or len(value) > max_length:
                    return {"err": "params.invalid", "msg": _("参数无效")}
                fields[key] = value

            raw_port = d.get("port", 12121)
            if isinstance(raw_port, bool) or not isinstance(raw_port, (int, str)):
                return {"err": "params.invalid", "msg": _("参数无效")}
            try:
                port = int(raw_port)
            except (TypeError, ValueError):
                return {"err": "params.invalid", "msg": _("参数无效")}
            min_port = 0 if fields["type"].lower() in zero_port_types else 1
            if not min_port <= port <= 65535:
                return {"err": "params.invalid", "msg": _("参数无效")}

            validated_devices.append(
                {
                    "name": fields["name"],
                    "device_type": fields["type"],
                    "ip": fields["ip"],
                    "port": port,
                    "schema": fields["schema"],
                    "mailbox": fields["mailbox"],
                }
            )

        # Replace all existing devices for this user only after every item passes validation
        self.session.query(Device).filter(Device.reader_id == user_id).delete()
        result = []
        for fields in validated_devices:
            device = Device(reader_id=user_id, **fields)
            self.session.add(device)
            result.append(device.to_dict())
        try:
            self.session.commit()
            return {"err": "ok", "msg": _("设备保存成功")}
        except Exception as e:
            logging.error("Save user devices failed: %s", e)
            self.session.rollback()
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


def routes():
    return [
        (r"/api/site/locale", SiteLocale),
        (r"/api/welcome", Welcome),
        (r"/api/user/info", UserInfo),
        (r"/api/user/messages", UserMessages),
        (r"/api/user/sign_in", SignIn),
        (r"/api/user/sign_up", SignUp),
        (r"/api/user/sign_out", SignOut),
        (r"/api/user/update", UserUpdate),
        (r"/api/user/reset", UserReset),
        (r"/api/user/devices", UserDevices),
        (r"/api/user/active/send", UserSendActive),
        (r"/api/active/(.*)/(.*)", UserActive),
        (r"/api/done/", Done),
    ]
