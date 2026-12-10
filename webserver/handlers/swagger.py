"""OpenAPI route catalogue for the Talebook development image."""

import re

from tornado import web

from webserver.base_path import public_url
from webserver.handlers.base import BaseHandler
from webserver.openapi import CONTRACTS
from webserver.openapi.schema import SECURITY_SCHEMES
from webserver.openapi.sources import ALIASES, MOKE_NETWORK_ALIASES


ASSETS_PATH = "/opt/talebook-swagger/node_modules/swagger-ui-dist"
HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")
# Document management operations mounted outside /api/admin/.
MANAGEMENT_OPERATIONS = {
    ("/api/audio/{edition_id}", "patch"),
    ("/api/audio/{edition_id}/revisions", "post"),
    ("/api/author/{name}/alias", "post"),
    ("/api/book/{book_id}/audio-backups", "delete"),
    ("/api/book/{book_id}/audios", "delete"),
    ("/api/plugins/tools/book-actions", "get"),
    *{(f"/api/plugins/tools/{tool}/run", "post") for tool in ("epub-beautify", "text-replace", "txt-fixer", "zh-converter")},
    ("/api/themes/activate", "post"),
    ("/api/upgrade/health", "get"),
}
DEPRECATED_ALIASES = {
    ("/api/book/{book_id}/favorite", "get"): "GET /api/favorites",
    ("/api/book/{book_id}/shelf", "get"): "GET /api/shelf",
    ("/api/active/{username}/{code}", "post"): "GET /api/active/{username}/{code}",
    ("/api/audio-session/{session_id}/close", "patch"): "PATCH /api/audio-session/{session_id}",
}
TAG_TOPICS = {
    "account": "account | 账户",
    "admin": "system | 系统管理",
    "annotations": "annotations | 笔记与评论",
    "audiobook": "audiobook | 有声书",
    "book": "book | 书库与上传",
    "book_detail": "book_detail | 书籍详情与操作",
    "book_reading": "book_reading | 书籍阅读",
    "booksource_admin": "booksource | 书源管理",
    "captcha": "captcha | 验证码",
    "library": "library | 书库管理",
    "meta": "meta | 分类与作者",
    "network_comic": "network_comic | 在线漫画",
    "network_library": "network_library | 网络书库",
    "opds": "opds | OPDS 订阅源与导入",
    "plugins": "plugins | 插件",
    "reading_state": "reading_state | 书架（包含阅读状态）",
    "scan": "scan | 扫描与导入",
    "theme": "theme | 主题",
    "upgrade": "upgrade | 版本与升级",
}
MODULE_TOPICS = {
    "admin_opds_sources": "opds",
    "comic": "book_reading",
    "kosync": "book_reading",
    "plugin_booktools": "plugins",
    "plugin_exec": "plugins",
    "reading_progress": "book_reading",
    "user": "account",
}
PATH_TOPICS = {
    "/api/admin/book": "library",
    "/api/admin/library": "library",
    "/api/admin/opds": "opds",
    "/api/admin/trash": "library",
    "/api/admin/update": "upgrade",
    "/api/admin/users": "account",
    "/api/book/txt": "book_reading",
    "/api/book/{book_id}/reader-bootstrap": "book_reading",
    "/api/book/{book_id}/readstate": "reading_state",
    "/api/favorites": "reading_state",
    "/api/read/txt": "book_reading",
    "/api/read-done": "reading_state",
    "/api/reading": "reading_state",
    "/api/shelf": "reading_state",
}
LITERAL_PATH = re.compile(r"[A-Za-z0-9_./-]*")
CAPTURE_SCHEMAS = {
    "[0-9]+": {"type": "integer", "minimum": 0},
    ".*": {"type": "string"},
    **{
        pattern: {"type": "string", "pattern": f"^{pattern}$"}
        for pattern in ("[A-Za-z0-9]+", "[a-f0-9]+", "[a-z0-9.-]+", "[a-z0-9_.]+", "[a-z0-9_]+")
    },
}
PATH_NAMES = {
    "audio": "edition_id",
    "audio-job": "job_id",
    "audio-session": "session_id",
    "annotations": "annotation_id",
    "book": "book_id",
    "chapter": "chapter_number",
    "conditional": "book_format",
    "connections": "connection_id",
    "exec": "action",
    "features": "feature",
    "installations": "installation_id",
    "pages": "page_index",
    "plugins": "plugin_key",
    "runs": "run_id",
    "": "name",
    "author": "name",
    "publisher": "name",
}


PATH_DESCRIPTIONS = {
    "action": "插件执行动作，例如 tool.describe。",
    "annotation_id": "笔记、划线或评论 ID。",
    "book_id": "书库中的书籍 ID。",
    "book_format": "书籍格式，例如 EPUB。",
    "chapter_number": "有声版本内的章节编号。",
    "code": "邮件链接中的激活码。",
    "connection_id": "插件连接 ID。",
    "edition_id": "有声书版本 ID。",
    "feature": "插件声明的扩展动作名。",
    "format": "请求下载的文件格式，例如 epub。",
    "installation_id": "插件安装记录 ID。",
    "job_id": "有声书生成任务 ID。",
    "name": "分类项的名称。",
    "page_index": "从 0 开始的漫画页编号。",
    "plugin_key": "插件唯一标识，例如 talebook.tool.epub-beautify。",
    "run_id": "插件运行记录 ID。",
    "session_id": "创建会话时返回的播放会话 ID。",
    "username": "待激活账号的用户名。",
}


def path_parameter(name, schema):
    return {
        "name": name,
        "in": "path",
        "required": True,
        "description": PATH_DESCRIPTIONS[name],
        "schema": schema,
    }


def route_paths(route):
    parts = re.split(r"\(([^()]*)\)", route)
    if any(not LITERAL_PATH.fullmatch(literal) for literal in parts[::2]):
        raise ValueError(f"Unsupported API route: {route}")

    paths = [parts[0]]
    parameters = []
    for index, (capture, suffix) in enumerate(zip(parts[1::2], parts[2::2], strict=True), start=1):
        if re.fullmatch(r"[a-z/-]+(?:\|[a-z/-]+)+", capture):
            # Some alternatives contain slashes, so preserve them as literal paths.
            paths = [path + option + suffix for path in paths for option in capture.split("|")]
            continue
        if capture == r"[0-9]+\..+":
            paths = [path + "{book_id}.{format}" + suffix for path in paths]
            parameters += [
                path_parameter("book_id", CAPTURE_SCHEMAS["[0-9]+"]),
                path_parameter("format", CAPTURE_SCHEMAS[".*"]),
            ]
            continue
        segment = parts[index * 2 - 2].rsplit("/", 2)[-2]
        name = PATH_NAMES.get(segment, f"param_{index}")
        if route == "/api/active/(.*)/(.*)":
            name = ("username", "code")[index - 1]
        paths = [path + "{" + name + "}" + suffix for path in paths]
        parameters.append(path_parameter(name, CAPTURE_SCHEMAS[capture]))
    return paths, parameters


def build_openapi(api_routes):
    paths = {}
    book_paths = {}
    used_contracts = set()
    for route, handler, *_ in api_routes:
        if not route.startswith("/api/"):
            continue
        templates, parameters = route_paths(route)
        methods = [
            method
            for method in HTTP_METHODS
            if method.upper() in handler.SUPPORTED_METHODS
            and getattr(handler, method, None) is not getattr(web.RequestHandler, method, None)
        ]
        if "head" in methods and handler.head is BaseHandler.head and f"{handler.__name__}.head" not in CONTRACTS:
            methods.remove("head")
        if route in ("/api/favorites", "/api/shelf"):
            methods = ["get"]  # Their shared write handlers require a book ID.
        module = handler.__module__.rsplit(".", 1)[-1]
        module_topic = MODULE_TOPICS.get(module, module)
        for template in templates:
            is_book_resource = template.startswith("/api/book/{book_id}")
            catalogue = book_paths if is_book_resource else paths
            default_topic = module_topic
            if is_book_resource and module_topic not in ("audiobook", "book_reading"):
                default_topic = "book_detail"
            topic_key = next(
                (key for prefix, key in PATH_TOPICS.items() if template == prefix or template.startswith(prefix + "/")),
                default_topic,
            )
            topic = TAG_TOPICS[topic_key]
            operations = {"x-talebook-route": route}
            if parameters:
                operations["parameters"] = parameters
            for method in methods:
                is_management = template.startswith("/api/admin/") or (template, method) in MANAGEMENT_OPERATIONS
                audience = "admin" if is_management else "user"
                contract_key = f"{method} {template}"
                if contract_key not in CONTRACTS:
                    contract_key = f"{handler.__name__}.{method}"
                if contract_key not in CONTRACTS:
                    raise ValueError(f"Missing OpenAPI contract for {method.upper()} {template}: {contract_key}")
                used_contracts.add(contract_key)
                operation = {**CONTRACTS[contract_key], "tags": [f"{audience} - {topic}"]}
                replacement = DEPRECATED_ALIASES.get((template, method))
                if template in ALIASES:
                    replacement = f"{method.upper()} {ALIASES[template]}"
                if replacement:
                    operation["deprecated"] = True
                    operation["description"] += f" 此兼容操作仍可调用，请迁移到 {replacement}。"
                if template in MOKE_NETWORK_ALIASES:
                    operation["description"] += " 审查时的 Moke 版本 f7fcaf3 仍调用此路径。"
                operations[method] = operation
            if template in catalogue:
                raise ValueError(f"Duplicate OpenAPI path: {template}")
            catalogue[template] = operations

    if unused_contracts := CONTRACTS.keys() - used_contracts:
        raise ValueError(f"Unused OpenAPI contracts: {', '.join(sorted(unused_contracts))}")

    paths = {**dict(sorted(book_paths.items())), **paths}
    tag_names = dict.fromkeys(path[method]["tags"][0] for path in paths.values() for method in HTTP_METHODS if method in path)
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Talebook API",
            "version": "1.0",
            "description": (
                "展开接口查看参数、请求体、权限和响应。业务错误通常使用 HTTP 200 与 err 字段。"
                "调用方可传 X-Talebook-App-Version 检测版本变更。版本不一致时返回 HTTP 409，"
                "维护期间返回 HTTP 503（内部就绪接口除外）。"
            ),
        },
        "servers": [{"url": public_url("/").rstrip("/") or "/"}],
        "tags": [{"name": tag} for tag in sorted(tag_names, key=lambda name: name.startswith("admin - "))],
        "paths": paths,
        "components": {"securitySchemes": SECURITY_SCHEMES},
    }


class OpenApiDocument(web.RequestHandler):
    def initialize(self, api_routes):
        self.api_routes = api_routes

    def get(self):
        self.finish(build_openapi(self.api_routes))


def routes(api_routes):
    return [
        (r"/docs/api", web.RedirectHandler, {"url": public_url("/docs/api/"), "permanent": False}),
        (
            r"/docs/api/(index\.html|index\.css|swagger-initializer\.js|swagger-ui\.css"
            r"|swagger-ui-(?:bundle|standalone-preset)\.js|favicon-(?:16x16|32x32)\.png|api-contents\.(?:css|js)|)",
            web.StaticFileHandler,
            {"path": ASSETS_PATH, "default_filename": "index.html"},
        ),
        (r"/docs/api/definition.json", OpenApiDocument, {"api_routes": api_routes}),
    ]
