"""Web library, remote sources and source administration."""

from .schema import (
    ADMIN,
    BINARY,
    BOOK_LIST,
    BOOLEAN,
    INTEGER,
    LOGIN,
    OBJECT,
    PAGING,
    STRING,
    array,
    enum,
    media_response,
    object_schema,
    operation,
    request_body,
)


SOURCE_ID = {**STRING, "description": "书源键，兼容已保存的数字书源 ID。", "example": "42"}
BOOK_URL = {**STRING, "description": "书源返回的书籍标识或 URL。", "example": "https://example.org/book/42"}
REMOTE_BOOK = object_schema(
    {
        "external_id": STRING,
        "title": STRING,
        "name": STRING,
        "authors": array(STRING),
        "author": STRING,
        "description": STRING,
        "cover_url": STRING,
        "format": STRING,
        "book_url": STRING,
        "toc_url": STRING,
        "last_chapter": STRING,
        "downloadable": BOOLEAN,
    }
)
SOURCE = object_schema(
    {
        "id": {"oneOf": [INTEGER, STRING]},
        "source_key": STRING,
        "name": STRING,
        "group": STRING,
        "plugin_key": STRING,
        "capabilities": array(STRING),
        "download_mode": STRING,
    }
)
RAW = object_schema(
    {
        "bookSourceName": {**STRING, "example": "示例书源"},
        "bookSourceUrl": {**STRING, "example": "https://example.org"},
        "bookSourceGroup": STRING,
        "bookSourceType": INTEGER,
        "enabled": BOOLEAN,
        "weight": INTEGER,
    },
    ("bookSourceName", "bookSourceUrl"),
)
CHECK = {
    "running": BOOLEAN,
    "total": INTEGER,
    "done": INTEGER,
    "pending": INTEGER,
    "last_start": {**STRING, "nullable": True},
    "last_end": {**STRING, "nullable": True},
    "last_error": STRING,
}
IMPORT = {
    "added": INTEGER,
    "updated": INTEGER,
    "skipped": INTEGER,
    "disabled": INTEGER,
    "failed": array(OBJECT),
    "checking": INTEGER,
    "check_task": STRING,
}
SOURCE_GONE = ("params.not_found", "source.fetch_failed")
BOOK_QUERY = {"source_id": SOURCE_ID, "book_url": BOOK_URL}
ONLINE_META = object_schema(
    {
        "book_id": INTEGER,
        "source_url": STRING,
        "origin_book_url": STRING,
        "serialize_status": enum("unknown", "serial", "finished"),
        "status_manual": BOOLEAN,
        "last_chapter": STRING,
    }
)
SELECTION = object_schema(
    {
        "before": STRING,
        "through_id": {**INTEGER, "nullable": True},
        "enabled": STRING,
        "q": STRING,
    }
)
SELECT_BODY = {"id": INTEGER, "ids": array(INTEGER), "selection_filter": SELECTION}
CHECK_ALL = {"checked": INTEGER, "checking": INTEGER, "started": BOOLEAN, **CHECK}
STATUS = object_schema({"task_id": STRING, "total": INTEGER, "done": INTEGER, "finished": BOOLEAN})
SEARCH_GROUP = object_schema({"source_id": SOURCE_ID, "source_name": STRING, "books": array(REMOTE_BOOK)})

OPERATIONS = {
    "BookSourceList.get": operation(
        "列出书源与分组",
        ADMIN,
        query={
            "enabled": enum("1", "true", "0", "false"),
            "group": STRING,
            "q": STRING,
            "selection": enum("ids"),
            "page": {**INTEGER, "default": 1},
            "size": {**INTEGER, "default": 50, "maximum": 200},
        },
        fields={
            "items": array(
                object_schema(
                    {
                        "id": INTEGER,
                        "name": STRING,
                        "url": STRING,
                        "group": STRING,
                        "enabled": BOOLEAN,
                        "weight": INTEGER,
                        "last_check_status": STRING,
                    }
                )
            ),
            "count": INTEGER,
            "page": INTEGER,
            "size": INTEGER,
            "groups": array(STRING),
            "check_task": object_schema(CHECK),
            "ids": array(INTEGER),
            "selected_before": STRING,
            "selected_through_id": {**INTEGER, "nullable": True},
        },
        description="selection=ids 时只返回匹配的 ID 和快照边界，供批量操作引用。",
    ),
    "BookSourceExport.get": operation("导出 Legado 书源", ADMIN, fields={"sources": array(RAW)}),
    "BookSourceImport.post": operation(
        "导入 Legado 书源",
        ADMIN,
        body=request_body(
            {
                "json": {"oneOf": [STRING, RAW, array(RAW)]},
                "url": {**STRING, "format": "uri"},
            },
            description="提供 json 或 url。url 由服务器获取，已存在的书源默认保留。",
            required_body=True,
        ),
        fields=IMPORT,
        errors=("import.fetch_failed", "params.error", "params.json"),
    ),
    "BookSourceSeed.post": operation("加入内置书源", ADMIN, fields=IMPORT, errors=("seed.load_failed",)),
    "BookSourceToggle.post": operation(
        "启用或停用书源",
        ADMIN,
        body=request_body(
            {**SELECT_BODY, "enabled": BOOLEAN},
            description="指定 id 或 ids。批量操作需要 enabled，单个书源可省略 enabled 以取反。",
            required_body=True,
        ),
        fields={"updated": INTEGER, "enabled": BOOLEAN},
        errors=("params.error", "params.not_found"),
    ),
    "BookSourceCheckStatus.get": operation("查看书源检测进度", ADMIN, fields=CHECK),
    "BookSourceCheckAll.post": operation("检查全部书源", ADMIN, fields=CHECK_ALL),
    "BookSourceCleanInvalid.post": operation(
        "触发旧版书源检测",
        ADMIN,
        deprecated=True,
        fields=CHECK_ALL,
        description="保留原路径兼容旧客户端。当前只安排检测，使用 POST /api/admin/booksource/check。",
    ),
    "BookSourceTest.post": operation(
        "试用一个书源并记录结果",
        ADMIN,
        body=request_body({"id": INTEGER, "key": {**STRING, "default": "剑来"}}, ("id",)),
        fields={
            "js_skipped": BOOLEAN,
            "search": array(REMOTE_BOOK),
            "info": OBJECT,
            "toc_count": INTEGER,
            "sample_content": STRING,
            "elapsed_ms": INTEGER,
        },
        errors=("params.not_found", "test.failed"),
    ),
    "BookSourceCRUD.post": operation(
        "创建书源",
        ADMIN,
        body=request_body({"raw": {"oneOf": [RAW, STRING]}}, ("raw",)),
        fields={"id": INTEGER},
        errors=("params.error", "params.exist"),
    ),
    "BookSourceCRUD.put": operation(
        "更新书源",
        ADMIN,
        body=request_body(
            {"id": INTEGER, "enabled": BOOLEAN, "group": STRING, "raw": {"oneOf": [RAW, STRING]}, "weight": INTEGER}, ("id",)
        ),
        errors=("params.not_found", "params.error"),
    ),
    "BookSourceCRUD.delete": operation(
        "删除指定书源",
        ADMIN,
        query={"id": INTEGER, "ids": array(INTEGER)},
        body=request_body(SELECT_BODY),
        fields={"deleted": INTEGER},
        errors=("params.error",),
        description="以查询参数或 JSON 请求体指定 id 或 ids。查询中的 ids 可重复传入。",
    ),
    "NetworkSources.get": operation(
        "列出可用网络书源",
        LOGIN,
        fields={
            "items": array(SOURCE),
            "availability": object_schema(
                {
                    "state": enum("ready", "no_enabled_plugins", "no_configured_sources"),
                    "enabled_plugins": INTEGER,
                    "configured_sources": INTEGER,
                }
            ),
        },
    ),
    "NetworkSearch.get": operation(
        "发起跨书源搜索",
        LOGIN,
        query={
            "key": {**STRING, "example": "三体"},
            "page": {**INTEGER, "default": 1},
            "sources": {**STRING, "description": "用逗号分隔书源键或数字 ID。"},
            "group": STRING,
            "mode": enum("top", "all", default="top"),
        },
        required_query=("key",),
        fields={"task_id": {**STRING, "example": "sample-task"}, "total": INTEGER, "mode": enum("top", "all")},
        errors=("params.error",),
        description="返回 task_id 后轮询搜索状态。",
    ),
    "NetworkSearchStatus.get": operation(
        "查询跨书源搜索进度",
        LOGIN,
        query={"task_id": {**STRING, "example": "sample-task"}},
        required_query=("task_id",),
        fields={**STATUS["properties"], "results": array(SEARCH_GROUP), "partial": array(OBJECT), "pending": array(OBJECT)},
        errors=("params.error", "task.not_found"),
    ),
    "NetworkExplore.get": operation(
        "浏览书源发现页",
        LOGIN,
        query={
            "source_id": SOURCE_ID,
            "url": {**STRING, "description": "分类接口返回的 url。"},
            "page": {**INTEGER, "default": 1},
        },
        required_query=("source_id", "url"),
        fields={
            "books": array(REMOTE_BOOK),
            "has_more": {**BOOLEAN, "nullable": True},
            "next_cursor": {**STRING, "nullable": True},
        },
        errors=("params.error", "params.not_found", "source.js_unsupported"),
    ),
    "NetworkCategories.get": operation(
        "列出书源发现分类",
        LOGIN,
        query={"source_id": SOURCE_ID},
        required_query=("source_id",),
        fields={"items": array(object_schema({"id": STRING, "name": STRING, "url": STRING}))},
        errors=SOURCE_GONE,
    ),
    "NetworkBook.get": operation(
        "读取网络书籍详情",
        LOGIN,
        query=BOOK_QUERY,
        required_query=("source_id", "book_url"),
        fields={"book": REMOTE_BOOK, "toc_url": STRING, "download_mode": STRING},
        errors=("params.error", *SOURCE_GONE),
    ),
    "NetworkToc.get": operation(
        "读取网络书籍章节目录",
        LOGIN,
        query={**BOOK_QUERY, "toc_url": STRING},
        required_query=("source_id", "book_url"),
        fields={
            "chapters": array(
                object_schema(
                    {
                        "external_id": STRING,
                        "name": STRING,
                        "title": STRING,
                        "url": STRING,
                        "is_vip": BOOLEAN,
                        "updated_at": STRING,
                    }
                )
            ),
            "serialize_status": STRING,
        },
        errors=("params.error", *SOURCE_GONE),
    ),
    "NetworkContent.get": operation(
        "读取网络书籍章节正文",
        LOGIN,
        query={"source_id": SOURCE_ID, "chapter_url": STRING, "title": STRING, "clean": enum("0", "1", default="1")},
        required_query=("source_id", "chapter_url"),
        fields={"title": STRING, "content": STRING},
        errors=("params.error", "permission.not_permit", *SOURCE_GONE),
    ),
    "NetworkSaveStatus.get": operation(
        "查询网络书籍保存进度",
        LOGIN,
        query=BOOK_QUERY,
        required_query=("source_id", "book_url"),
        fields={
            "found": BOOLEAN,
            "status": STRING,
            "progress": INTEGER,
            "done": INTEGER,
            "total": INTEGER,
            "book_id": INTEGER,
            "error": STRING,
        },
        errors=("params.error",),
        description="found=false 时没有任务记录，其余进度字段仅在找到任务时返回。",
    ),
    "NetworkSave.post": operation(
        "保存网络书籍到本地书库",
        LOGIN,
        body=request_body(
            {**BOOK_QUERY, "fmt": {**STRING, "default": "txt"}, "clean": {**BOOLEAN, "default": True}},
            ("source_id", "book_url"),
        ),
        fields={"tag": STRING},
        errors=("params.error", "params.not_found", "permission.not_permit"),
    ),
    "NetworkStatus.get": operation(
        "查询入库书籍的网络来源",
        LOGIN,
        query={"book_id": INTEGER},
        required_query=("book_id",),
        fields={"meta": {**ONLINE_META, "nullable": True}},
        description="没有网络来源记录时返回 meta=null。",
    ),
    "NetworkStatus.post": operation(
        "更新入库书籍的连载状态",
        LOGIN,
        body=request_body(
            {"book_id": INTEGER, "serialize_status": enum("unknown", "serial", "finished")}, ("book_id", "serialize_status")
        ),
        fields={"meta": ONLINE_META},
        errors=("params.error", "params.not_found"),
    ),
    "NetworkLibraryOnline.get": operation(
        "列出从网络书库保存的书",
        LOGIN,
        query={**PAGING, "status": enum("unknown", "serial", "finished")},
        fields=BOOK_LIST,
    ),
    "OnlineComicPages.get": operation(
        "列出在线漫画一章的图片",
        LOGIN,
        query={"source_id": SOURCE_ID, "chapter_url": STRING},
        required_query=("source_id", "chapter_url"),
        fields={"pages": array(object_schema({"id": STRING, "url": STRING}))},
        errors=(
            "params.error",
            "permission.not_permit",
            "user.activation_required",
            "venera.unsupported",
            "source.fetch_failed",
        ),
    ),
    "OnlineComicImage.get": operation(
        "读取在线漫画图片",
        LOGIN,
        query={"token": {**STRING, "description": "章节图片列表中的短期签名令牌，与当前用户绑定。"}},
        required_query=("token",),
        responses={
            "200": media_response("漫画图片。", ("image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"), BINARY),
            "401": {"description": "没有登录或账号无阅读权限。"},
            "403": {"description": "账号未激活或令牌失效。"},
            "502": media_response("书源图片无法获取。", ("text/plain",), STRING),
        },
    ),
}

ALIASES = {
    "/api/network/" + old: "/api/book-sources" + new
    for old, new in {
        "sources": "",
        "search/status": "/search/status",
        "search": "/search",
        "explore": "/browse",
        "categories": "/categories",
        "book": "/book",
        "toc": "/toc",
        "content": "/content",
        "save/status": "/save/status",
        "save": "/save",
    }.items()
}

# Moke main at f7fcaf3 calls these aliases from its library and network-book APIs.
MOKE_NETWORK_ALIASES = {
    "/api/network/book",
    "/api/network/categories",
    "/api/network/explore",
    "/api/network/save",
    "/api/network/save/status",
    "/api/network/search",
    "/api/network/search/status",
    "/api/network/sources",
}
