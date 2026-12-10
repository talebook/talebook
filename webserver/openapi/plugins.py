"""Plugin management, runs and capability dispatch."""

from .schema import ADMIN, BOOLEAN, INTEGER, LOGIN, NUMBER, OBJECT, STRING, array, enum, object_schema, operation, request_body


PLUGIN = object_schema(
    {
        "plugin_key": STRING,
        "name": STRING,
        "version": STRING,
        "protocol_version": STRING,
        "runtime_kind": STRING,
        "description": STRING,
        "capabilities": array(STRING),
        "connection_owners": array(STRING),
        "config_schema": OBJECT,
        "secret_fields": array(OBJECT),
        "extra_features": OBJECT,
        "ui": OBJECT,
    }
)
INSTALLATION = object_schema({"id": INTEGER, "plugin_key": STRING, "version": STRING, "enabled": BOOLEAN, "status": STRING})
CONNECTION = object_schema(
    {
        "id": INTEGER,
        "installation_id": INTEGER,
        "owner_type": enum("instance", "user"),
        "owner_id": INTEGER,
        "role": STRING,
        "name": STRING,
        "config": OBJECT,
        "scopes": array(STRING),
        "schedule": STRING,
        "cursor": OBJECT,
        "enabled": BOOLEAN,
        "health": STRING,
        "health_message": STRING,
        "secret": object_schema(
            {
                "configured": BOOLEAN,
                "mask": STRING,
            }
        ),
    }
)
RUN_FIELDS = {
    "id": INTEGER,
    "connection_id": INTEGER,
    "parent_run_id": {**INTEGER, "nullable": True},
    "action": {**STRING, "example": "run"},
    "trigger": {**STRING, "example": "manual"},
    "status": {**STRING, "example": "running"},
    "requested_by": INTEGER,
    "counts": OBJECT,
    "cursor_before": OBJECT,
    "cursor_after": OBJECT,
    "error_code": STRING,
    "error_message": STRING,
    "attempt": INTEGER,
    "duration_ms": INTEGER,
    "created_at": {**STRING, "nullable": True},
    "started_at": {**STRING, "nullable": True},
    "finished_at": {**STRING, "nullable": True},
}
RUN = object_schema(RUN_FIELDS)
ITEM = object_schema(
    {
        "id": INTEGER,
        "run_id": INTEGER,
        "external_id": STRING,
        "entity_type": STRING,
        "status": STRING,
        "operation": STRING,
        "error_code": STRING,
        "error_message": STRING,
        "payload_hash": STRING,
        "data": OBJECT,
    }
)
RUN_DETAIL = {"run": RUN, "items": array(ITEM)}
RUN_SAMPLE = {
    "id": 42,
    "connection_id": 7,
    "action": "run",
    "trigger": "manual",
    "status": "running",
    "requested_by": 1,
    "parent_run_id": None,
    "created_at": "2026-12-10T09:00:00",
    "finished_at": None,
}
RUN_REQUEST = request_body(
    {
        "trigger": {**STRING, "default": "manual"},
        "parent_run_id": INTEGER,
        "input_data": {**OBJECT, "description": "提供方特定的输入，例如导入内容或待确认的书籍匹配。"},
    },
    description="retry 和 rollback 通过 parent_run_id 指向原运行，其他输入随插件能力变化。",
)
RUN_ERRORS = (
    "plugin.request_invalid",
    "plugin.connection_forbidden",
    "plugin.action_not_supported",
    "plugin.run_missing",
)
CONNECTION_REQUEST = {
    "installation_id": INTEGER,
    "name": STRING,
    "role": STRING,
    "credentials": OBJECT,
    "config": OBJECT,
    "scopes": array(STRING),
    "schedule": STRING,
}
CONNECTION_ERRORS = (
    "plugin.request_invalid",
    "plugin.installation_missing",
    "plugin.owner_forbidden",
    "plugin.credentials_invalid",
)
STATE = request_body({"enabled": BOOLEAN}, ("enabled",))
TOOL_DESCRIBE = {
    "plugin_key": STRING,
    "name": STRING,
    "formats": array(STRING),
    "output_modes": array(STRING),
    "options": OBJECT,
}
TOOL_BOOK = object_schema({"id": INTEGER, "title": STRING, "author": STRING, "formats": array(STRING)})
MODES = enum("new", "overwrite", default="new")
BOOK_ID = {**INTEGER, "minimum": 1, "example": 42}
TOOL_WRITE = {"book_id": BOOK_ID, "output_mode": MODES, "format": STRING, "run_id": INTEGER}
BOOK_QUERY = object_schema({"title": STRING, "isbn": STRING, "publisher": STRING, "authors": array(STRING)})
LOOKUP = {"capability": STRING, "items": array(OBJECT)}
LOOKUP_PAGE = {**LOOKUP, "failures": array(OBJECT), "has_more": BOOLEAN, "health_message": STRING}
TOOL_ERRORS = (
    "booktools.failed",
    "params.not_found",
    "permission.not_permit",
    "captcha.required",
)
EPUB_OPTIONS = {"presets": array(OBJECT), "toc_styles": array(OBJECT), "textures": array(OBJECT)}
EPUB_FORMAT = {
    "preset": STRING,
    "toc_style": {**STRING, "default": "elegant"},
    "use_system_fonts": {**BOOLEAN, "default": True},
    "font_overrides": OBJECT,
    "toc_depth": INTEGER,
    "cleanup": OBJECT,
    "palette_overrides": OBJECT,
    "page_tint": OBJECT,
    "bg_texture": STRING,
    "dialogue": BOOLEAN,
    "title_split": BOOLEAN,
    "toc_columns": BOOLEAN,
    "para_mode": STRING,
    "para_indent": NUMBER,
    "para_gap": NUMBER,
    "notes": BOOLEAN,
    "note_mark": STRING,
}
TEXT_REPLACE = {"pattern": STRING, "replacement": STRING, "use_regex": BOOLEAN}
TXT_ANALYZE = {"encoding": STRING, "garbage": BOOLEAN, "mojibake": BOOLEAN, "unrecoverable": BOOLEAN}
PLUGIN_CONFIG_ERRORS = ("plugin.request_invalid", "plugin.installation_missing")

OPERATIONS = {
    "AdminPlugins.get": operation(
        "列出插件定义、安装和内置能力状态",
        ADMIN,
        fields={"definitions": array(PLUGIN), "installations": array(INSTALLATION), "builtin_state": OBJECT},
    ),
    "AdminPluginInstall.post": operation(
        "安装内置插件",
        ADMIN,
        body=request_body({"plugin_key": STRING, "config": OBJECT, "permissions": array(STRING)}, ("plugin_key",)),
        fields={"installation": INSTALLATION},
        errors=PLUGIN_CONFIG_ERRORS,
    ),
    "AdminPluginOpdsService.post": operation(
        "启用或停用内置 OPDS 服务",
        ADMIN,
        body=STATE,
        fields={"enabled": BOOLEAN},
        errors=PLUGIN_CONFIG_ERRORS,
    ),
    "AdminPluginPreferences.get": operation(
        "获取插件相关站点偏好",
        ADMIN,
        fields={"metadata": object_schema({"auto_fill_meta": BOOLEAN}), "devices": array(OBJECT)},
    ),
    "AdminPluginPreferences.post": operation(
        "保存插件相关站点偏好",
        ADMIN,
        body=request_body(
            {
                "metadata": object_schema({"auto_fill_meta": BOOLEAN}),
                "devices": array(OBJECT),
            }
        ),
        errors=PLUGIN_CONFIG_ERRORS,
    ),
    "AdminPluginInstallationState.post": operation(
        "启用或停用插件安装",
        ADMIN,
        body=STATE,
        fields={"installation": INSTALLATION},
        errors=PLUGIN_CONFIG_ERRORS,
    ),
    "AdminPluginConnections.get": operation(
        "列出站点插件连接",
        ADMIN,
        fields={
            "connections": array(CONNECTION),
            "user_connection_health": array(object_schema({"installation_id": INTEGER, "health": STRING, "count": INTEGER})),
        },
    ),
    "AdminPluginConnections.post": operation(
        "保存站点插件连接",
        ADMIN,
        body=request_body(
            {
                **CONNECTION_REQUEST,
                "owner_type": enum("instance", default="instance"),
            },
            ("installation_id",),
        ),
        fields={"connection": CONNECTION},
        errors=CONNECTION_ERRORS,
    ),
    "AdminPluginConnectionState.post": operation(
        "启用或停用站点插件连接",
        ADMIN,
        body=STATE,
        fields={"connection": CONNECTION},
        errors=CONNECTION_ERRORS,
    ),
    "AdminPluginRuns.get": operation(
        "查看站点插件运行历史",
        ADMIN,
        query={"connection_id": INTEGER, "include_items": enum("true", "false", default="false")},
        fields={"runs": array(object_schema({**RUN_FIELDS, "items": array(ITEM)}))},
        description="最多返回最近 100 条站点连接运行记录。include_items=true 时每条运行附带逐项摘要。",
        errors=("plugin.request_invalid",),
        example={"err": "ok", "runs": [RUN_SAMPLE], "msg": ""},
    ),
    "AdminPluginRunDetail.get": operation(
        "查看站点插件运行详情",
        ADMIN,
        fields=RUN_DETAIL,
        errors=("plugin.run_missing",),
    ),
    "UserPlugins.get": operation(
        "列出当前用户可用的插件",
        LOGIN,
        fields={
            "plugins": array(
                object_schema(
                    {
                        **PLUGIN["properties"],
                        "installation": INSTALLATION,
                        "connections": array(CONNECTION),
                        "latest_run": {**RUN, "nullable": True},
                    }
                )
            )
        },
    ),
    "UserPluginConnections.get": operation("列出个人插件连接", LOGIN, fields={"connections": array(CONNECTION)}),
    "UserPluginConnections.post": operation(
        "保存个人插件连接",
        LOGIN,
        body=request_body(
            {**CONNECTION_REQUEST, "plugin_key": STRING},
            description="plugin_key 和 installation_id 二选一。credentials 的字段由所选插件定义。",
        ),
        fields={"connection": CONNECTION},
        errors=CONNECTION_ERRORS,
    ),
    "UserPluginState.get": operation(
        "查看指定插件的个人连接与运行",
        LOGIN,
        fields={
            "plugin": PLUGIN,
            "installation": {**INSTALLATION, "nullable": True},
            "connections": array(CONNECTION),
            "runs": array(RUN),
        },
        errors=CONNECTION_ERRORS,
    ),
    "UserPluginRuns.get": operation(
        "查看个人插件运行历史",
        LOGIN,
        fields={"runs": array(RUN)},
        description="按运行 ID 倒序返回自己的最近 100 条运行记录，包含排队中、运行中和已结束的任务。",
        example={"err": "ok", "runs": [RUN_SAMPLE], "msg": ""},
    ),
    "UserPluginRunDetail.get": operation(
        "查看个人插件运行详情",
        LOGIN,
        fields=RUN_DETAIL,
        errors=("plugin.run_missing",),
    ),
    "AdminBookToolActions.get": operation(
        "列出书籍可执行的管理工具动作",
        ADMIN,
        query={"book_id": BOOK_ID},
        required_query=("book_id",),
        fields={
            "actions": array(
                object_schema({"plugin_key": STRING, "name": STRING, "formats": array(STRING), "output_modes": array(STRING)})
            )
        },
        errors=TOOL_ERRORS,
    ),
    "UserBookToolsBooks.get": operation(
        "搜索可用于插件处理的书籍",
        LOGIN,
        query={"book_id": BOOK_ID, "query": STRING},
        fields={"books": array(TOOL_BOOK), "total": INTEGER},
        errors=TOOL_ERRORS,
        description="按 book_id 查询单本，或按 query 搜索。结果只包含当前用户可见、且格式可用的书。",
    ),
    "PluginExec.post": operation(
        "执行插件能力或插件自有动作",
        LOGIN,
        body=request_body(
            {
                "book_id": BOOK_ID,
                "params": {**OBJECT, "description": "书籍工具参数或插件动作定义的参数。"},
                "output_mode": MODES,
                "suffix": STRING,
                "connection_id": INTEGER,
                "credentials": OBJECT,
            },
            description="tool.describe 不需要请求体。tool.preview 需要 book_id 和可选 params。tool.run 还可指定 "
            "output_mode 和 suffix。metadata.search 与 review.lookup 的 params 接受 title、isbn、publisher、authors。"
            "source.search 使用 params.query。三个探测动作均可指定 connection_id。插件自有动作接受 params，"
            "只读动作还可以传入 credentials。",
        ),
        fields={**TOOL_DESCRIBE, **TOOL_WRITE, **LOOKUP_PAGE, "data": OBJECT, "connection": CONNECTION},
        errors=(
            "plugin.action_not_supported",
            "plugin.request_invalid",
            "plugin.feature_not_supported",
            "permission.not_admin",
            *TOOL_ERRORS,
        ),
        description="tool.run、metadata.search、source.search 和 review.lookup 仅限管理员。"
        "其他动作检查用户连接或书籍访问权限。动作与参数由安装的插件能力决定。",
        example={
            "err": "ok",
            "plugin_key": "talebook.tool.epub-beautify",
            "name": "EPUB 排版美化",
            "formats": ["EPUB"],
            "output_modes": ["new"],
            "options": {"presets": [], "toc_styles": [], "textures": []},
        },
    ),
    "LegacyPluginFeature.post": operation(
        "执行旧版插件扩展动作",
        LOGIN,
        body=request_body({"params": OBJECT, "credentials": OBJECT}),
        fields={"data": OBJECT, "connection": CONNECTION},
        deprecated=True,
        errors=("plugin.feature_not_supported", "plugin.request_invalid"),
        description="迁移到 POST /api/plugins/{plugin_key}/exec/{action}，动作名为原 feature。",
    ),
    "LegacyEpubPresets.get": operation(
        "获取旧版 EPUB 排版预设",
        LOGIN,
        fields=EPUB_OPTIONS,
        deprecated=True,
        description="迁移到 POST /api/plugins/talebook.tool.epub-beautify/exec/tool.describe。",
    ),
}

for audience, access, owner in (("Admin", ADMIN, "站点"), ("User", LOGIN, "个人")):
    for verb, label in (("test", "测试"), ("preview", "预览"), ("run", "运行"), ("retry", "重试"), ("rollback", "回滚")):
        prefix = "/api/admin/plugins" if audience == "Admin" else "/api/plugins"
        OPERATIONS[f"post {prefix}/connections/{{connection_id}}/{verb}"] = operation(
            f"{label}{owner}插件连接",
            access,
            body=RUN_REQUEST,
            fields={"run": RUN},
            errors=RUN_ERRORS,
            description=f"创建 {verb} 运行记录，可通过 {prefix}/runs/{{run_id}} 查询结果。",
        )

for path, action, query, fields, label in (
    ("metadata/search", "metadata.search", BOOK_QUERY, LOOKUP, "元数据搜索"),
    ("source/search", "source.search", STRING, LOOKUP_PAGE, "书源搜索"),
    ("reviews/lookup", "review.lookup", BOOK_QUERY, LOOKUP_PAGE, "评论查询"),
):
    OPERATIONS[f"post /api/admin/plugins/{{plugin_key}}/{path}"] = operation(
        f"旧版{label}探测",
        ADMIN,
        body=request_body({"query": query}, ("query",)),
        fields=fields,
        errors=("plugin.request_invalid", "plugin.connection_missing"),
        deprecated=True,
        description=f"迁移到 POST /api/plugins/{{plugin_key}}/exec/{action} 并使用 params。",
    )

for tool, verb, action, title, params, fields in (
    ("text-replace", "preview", "tool.preview", "预览文本替换", TEXT_REPLACE, {"matches": INTEGER, "samples": array(OBJECT)}),
    (
        "text-replace",
        "run",
        "tool.run",
        "执行文本替换",
        {**TEXT_REPLACE, "suffix": STRING, "output_mode": MODES},
        {"matches": INTEGER, "format": STRING, "output_mode": MODES, "path": STRING},
    ),
    ("txt-fixer", "analyze", "tool.preview", "分析 TXT 编码", {}, TXT_ANALYZE),
    (
        "txt-fixer",
        "run",
        "tool.run",
        "修复 TXT 编码",
        {"output_mode": MODES},
        {"encoding": STRING, "report": OBJECT, "output_mode": MODES, "format": STRING, "path": STRING},
    ),
    (
        "zh-converter",
        "run",
        "tool.run",
        "转换繁简中文",
        {"direction": STRING, "use_a5": BOOLEAN, "convert_title": BOOLEAN, "output_mode": enum("new", "replace")},
        {"format": STRING, "output_mode": enum("new", "replace"), "path": STRING},
    ),
    (
        "epub-beautify",
        "preview",
        "tool.preview",
        "预览 EPUB 排版美化",
        {},
        {"analysis": OBJECT, "presets": array(OBJECT), "toc_styles": array(OBJECT)},
    ),
    (
        "epub-beautify",
        "run",
        "tool.run",
        "执行 EPUB 排版美化",
        {**EPUB_FORMAT, "suffix": STRING},
        {"format": STRING, "preset": STRING, "stats": OBJECT, "output_mode": MODES, "path": STRING},
    ),
):
    OPERATIONS[f"post /api/plugins/tools/{tool}/{verb}"] = operation(
        "旧版" + title,
        ADMIN if action == "tool.run" else LOGIN,
        body=request_body({"book_id": BOOK_ID, **params}, ("book_id",)),
        fields={"book_id": BOOK_ID, **fields},
        errors=TOOL_ERRORS,
        deprecated=True,
        description=f"迁移到 POST /api/plugins/talebook.tool.{tool}/exec/{action}，将工具专有参数放入 params。",
    )
