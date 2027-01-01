"""Dispatch plugin capabilities through the unified HTTP entry point.

所有能力调用统一走 ``/api/plugins/<plugin_key>/exec/<action>``：插件 ID 决定交给谁，
动作名决定做什么。新增工具只登记 Provider，不扩展路由。
"""

from collections.abc import Callable
from typing import NamedTuple

from webserver.handlers import plugin_booktools, plugins
from webserver.handlers.base import BaseHandler, auth, js
from webserver.handlers.plugins_common import body, error
from webserver.i18n import _
from webserver.plugins.runtime.protocol import EXTRA_FEATURE_ACTION_RE
from webserver.services.plugin_runtime import PluginRuntimeError


class ExecAction(NamedTuple):
    call: Callable
    fields: tuple[str, ...] = ()
    admin_only: bool = False


PROBE_FIELDS = ("params", "connection_id")
EXEC_ACTIONS = {
    "tool.describe": ExecAction(plugin_booktools.tool_describe),
    "tool.preview": ExecAction(plugin_booktools.tool_preview, ("book_id", "book_ids", "params")),
    "tool.run": ExecAction(plugin_booktools.tool_run, ("book_id", "book_ids", "output_mode", "suffix", "params"), True),
    "metadata.search": ExecAction(plugins.metadata_search, PROBE_FIELDS, True),
    "source.search": ExecAction(plugins.source_search, PROBE_FIELDS, True),
    "review.lookup": ExecAction(plugins.review_lookup, PROBE_FIELDS, True),
}


def _validate_request(request, fields):
    unknown = request.keys() - fields
    if unknown:
        raise PluginRuntimeError("plugin.request_invalid", "Unknown request fields: %s" % ", ".join(sorted(unknown)))
    if "params" in request and not isinstance(request["params"], dict):
        raise PluginRuntimeError("plugin.request_invalid", "params must be an object")
    for key in ("book_id", "connection_id"):
        if key in request and (type(request[key]) is not int or request[key] <= 0):
            raise PluginRuntimeError("plugin.request_invalid", "%s must be a positive integer" % key)
    for key in ("output_mode", "suffix"):
        if key in request and not isinstance(request[key], str):
            raise PluginRuntimeError("plugin.request_invalid", "%s must be a string" % key)


def _dispatch(handler, plugin_key, action):
    spec = EXEC_ACTIONS.get(action)
    if spec is None and not EXTRA_FEATURE_ACTION_RE.fullmatch(action):
        return {"err": "plugin.action_not_supported", "msg": "Plugin action is not supported: %s" % action}
    if spec is not None and spec.admin_only and not handler.admin_user:
        return {"err": "permission.not_admin", "msg": _("当前用户非管理员")}
    try:
        request = body(handler)
        _validate_request(request, spec.fields if spec is not None else ("params", "credentials"))
        if spec is not None:
            result = spec.call(handler, plugin_key, request)
            if action == "tool.run" and result["err"] == "ok":
                result.pop("path", None)
                result.pop("backup_path", None)
            return result
        return plugins.run_feature(handler, plugin_key, action, request)
    except PluginRuntimeError as exc:
        return error(exc)


class PluginExec(BaseHandler):
    @js
    @auth(forbidden=True)
    def post(self, plugin_key, action):
        return _dispatch(self, plugin_key, action)


def routes():
    return [
        (r"/api/plugins/([a-z0-9.-]+)/exec/([a-z0-9_.]+)", PluginExec),
    ]
