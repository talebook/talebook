"""Dispatch plugin capabilities and adapt the previously published HTTP routes."""

from collections.abc import Callable
from typing import NamedTuple

from webserver.handlers import plugin_booktools, plugins
from webserver.handlers.base import BaseHandler, auth, js
from webserver.handlers.plugins_common import body, error
from webserver.i18n import _
from webserver.plugins.runtime.protocol import EXTRA_FEATURE_ACTION_RE
from webserver.services.plugin_runtime import REGISTRY, PluginRuntimeError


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

# 兼容已发布的接口。新增工具只登记 Provider，不扩展此表。
LEGACY_TOOLS = (
    ("text-replace", "preview", "tool.preview"),
    ("text-replace", "run", "tool.run"),
    ("txt-fixer", "analyze", "tool.preview"),
    ("txt-fixer", "run", "tool.run"),
    ("zh-converter", "run", "tool.run"),
    ("epub-beautify", "preview", "tool.preview"),
    ("epub-beautify", "run", "tool.run"),
)
LEGACY_PROBES = {
    "metadata/search": "metadata.search",
    "source/search": "source.search",
    "reviews/lookup": "review.lookup",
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


def _dispatch(handler, plugin_key, action, adapt=None):
    spec = EXEC_ACTIONS.get(action)
    if spec is None and not EXTRA_FEATURE_ACTION_RE.fullmatch(action):
        return {"err": "plugin.action_not_supported", "msg": "Plugin action is not supported: %s" % action}
    if spec is not None and spec.admin_only and not handler.admin_user:
        return {"err": "permission.not_admin", "msg": _("当前用户非管理员")}
    try:
        request = body(handler)
        if adapt is None:
            _validate_request(request, spec.fields if spec is not None else ("params", "credentials"))
        else:
            request = adapt(request)
        if spec is not None:
            result = spec.call(handler, plugin_key, request)
            if adapt is None and action == "tool.run" and result["err"] == "ok":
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


class LegacyPluginProbe(BaseHandler):
    @js
    @auth(forbidden=True)
    def post(self, plugin_key, legacy_action):
        action = LEGACY_PROBES[legacy_action]

        def adapt(request):
            query = request.get("query", "" if action == "source.search" else {})
            return {"params": {"query": query} if action == "source.search" else query}

        return _dispatch(self, plugin_key, action, adapt)


class LegacyPluginFeature(BaseHandler):
    @js
    @auth(forbidden=True)
    def post(self, plugin_key, action):
        return _dispatch(self, plugin_key, action, lambda request: request)


class LegacyBookTool(BaseHandler):
    def initialize(self, tool, action):
        super().initialize()
        self.tool = tool
        self.action = action

    @js
    @auth(forbidden=True)
    def post(self):
        def adapt(request):
            payload = {"book_id": request.get("book_id"), "params": {}}
            if self.tool == "text-replace":
                payload["params"] = {key: request[key] for key in ("pattern", "replacement", "use_regex") if key in request}
                if self.action == "tool.run":
                    payload["suffix"] = request.get("suffix")
            elif self.tool == "zh-converter":
                payload["params"] = {key: request[key] for key in ("direction", "use_a5", "convert_title") if key in request}
                mode = request.get("output_mode")
                if mode and mode not in ("new", "replace"):
                    raise PluginRuntimeError("booktools.failed", "参数错误：output_mode 必须为 new 或 replace")
                payload["output_mode"] = "overwrite" if mode == "replace" else mode
            elif self.tool == "epub-beautify" and self.action == "tool.run":
                payload["suffix"] = request.get("suffix")
                payload["params"] = request
            if self.action == "tool.run" and self.tool in ("text-replace", "txt-fixer"):
                payload["output_mode"] = request.get("output_mode")
            return payload

        result = _dispatch(self, "talebook.tool." + self.tool, self.action, adapt)
        if result is not None and result["err"] == "ok":
            result.pop("run_id", None)
            if self.tool == "zh-converter" and result.get("output_mode") == "overwrite":
                result["output_mode"] = "replace"
            if self.tool == "epub-beautify":
                result.pop("backup_path", None)
        return result


class LegacyEpubPresets(BaseHandler):
    @js
    @auth(forbidden=True)
    def get(self):
        # 旧静态预设接口在插件停用时也返回选项。
        provider = REGISTRY.get("talebook.tool.epub-beautify")
        return {"err": "ok", **provider.describe()}


def routes():
    return [
        (r"/api/plugins/([a-z0-9.-]+)/exec/([a-z0-9_.]+)", PluginExec),
        (r"/api/admin/plugins/([a-z0-9.-]+)/(metadata/search|source/search|reviews/lookup)", LegacyPluginProbe),
        (r"/api/plugins/([a-z0-9.-]+)/features/([a-z0-9_]+)", LegacyPluginFeature),
        (r"/api/plugins/tools/epub-beautify/presets", LegacyEpubPresets),
        *[
            ("/api/plugins/tools/%s/%s" % (tool, verb), LegacyBookTool, {"tool": tool, "action": action})
            for tool, verb, action in LEGACY_TOOLS
        ],
    ]
