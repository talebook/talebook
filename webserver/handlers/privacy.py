#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Reader-facing personal data inventory, export and selective deletion."""

import json

from webserver.handlers.base import BaseHandler, auth, js
from webserver.i18n import _
from webserver.services.privacy_console import (
    DOMAINS,
    PrivacyError,
    delete_domains,
    export_data,
    inventory,
)


class PrivacyHandler(BaseHandler):
    def prepare(self):
        self.set_header("Cache-Control", "private, no-store")
        return super().prepare()


def _json_body(handler):
    try:
        data = json.loads(handler.request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


class UserPrivacyInventory(PrivacyHandler):
    @js
    @auth
    def get(self):
        return inventory(self.session, self.current_user.id)


class UserPrivacyExport(PrivacyHandler):
    @js
    @auth
    def get(self):
        raw = self.get_argument("domains", "").strip()
        domains = None
        if raw:
            domains = [item.strip() for item in raw.split(",") if item.strip()]
            if not domains:
                domains = None
        try:
            return export_data(self.session, self.current_user.id, domains)
        except PrivacyError as err:
            return {"err": err.code, "msg": err.message}


class UserPrivacyDelete(PrivacyHandler):
    @js
    @auth
    def post(self):
        data = _json_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        if data.get("confirm") is not True:
            return {"err": "params.confirm", "msg": _("请确认删除所选个人数据")}
        domains = data.get("domains")
        if not isinstance(domains, list) or not domains:
            return {"err": "params.domains.empty", "msg": _("请至少选择一个数据域")}
        try:
            result = delete_domains(self.session, self.current_user.id, domains)
        except PrivacyError as err:
            return {"err": err.code, "msg": err.message}
        return {
            **result,
            "msg": _("已删除所选个人数据"),
            "available_domains": list(DOMAINS),
        }


def routes():
    return [
        (r"/api/user/privacy", UserPrivacyInventory),
        (r"/api/user/privacy/export", UserPrivacyExport),
        (r"/api/user/privacy/delete", UserPrivacyDelete),
    ]
