"""Book discovery, management and reading-library contracts."""

from .schema import (
    BINARY,
    BOOK_LIST,
    BOOK_SUMMARY,
    BOOLEAN,
    INTEGER,
    LOGIN,
    NUMBER,
    OBJECT,
    OWNER,
    PAGING,
    PUBLIC,
    STRING,
    array,
    enum,
    form,
    json_response,
    media_response,
    object_schema,
    operation,
    request_body,
    upload,
)


FORMAT = {**STRING, "example": "EPUB"}
BOOK_ID = {**INTEGER, "minimum": 1}
STREAM = {**enum("0", "1"), "description": "传 1 时返回逐行 JSON。"}
AUTH_UPLOAD = "登录且具有上传权限，或站点允许游客上传。"
CAPTCHA = {"403": json_response(errors=("captcha.required",), err=None, description="需要完成当前书籍的人机验证。")}
BOOK_UPLOAD_RESULTS = {"book_id": INTEGER}
CHUNKS = {"upload_id": STRING, "total_chunks": {**INTEGER, "minimum": 1}}
READ_STATE = {
    "read_state": enum(0, 1, 2),
    "favorite": BOOLEAN,
    "wants": BOOLEAN,
    "online_read": INTEGER,
    "download": INTEGER,
    "read_date": {**STRING, "nullable": True},
    "favorite_date": {**STRING, "nullable": True},
    "wants_date": {**STRING, "nullable": True},
}
META_EDIT = {
    "authors": array(STRING),
    "title": STRING,
    "comments": STRING,
    "tags": array(STRING),
    "publisher": STRING,
    "isbn": STRING,
    "series": STRING,
    "rating": NUMBER,
    "language": STRING,
    "pubdate": STRING,
    "aliases": array(STRING),
}
EDIT_BODY = request_body(META_EDIT, description="提交元数据 JSON，或用 multipart 独立上传封面。")
EDIT_BODY["content"].update(upload({"cover": BINARY}, ("cover",))["content"])


def stream_response(fields, *, errors=(), example='{"err":"ok","title":"书库","total":1}\n{"id":1,"title":"三体"}\n'):
    response = json_response(fields, errors=errors)
    response["content"]["application/x-ndjson"] = {
        "schema": STRING,
        "example": example,
    }
    response["description"] = "默认返回 JSON。stream 为 1 时首行为元数据，随后每行是一条记录。"
    return {"200": response}


BOOK_DETAIL = object_schema(
    {
        **BOOK_SUMMARY["properties"],
        "aliases": array(STRING),
        "scope": enum("public", "private"),
        "author_url": STRING,
        "publisher_url": STRING,
        "is_public": BOOLEAN,
        "is_owner": {**BOOLEAN, "nullable": True},
        "state": object_schema(READ_STATE),
        "files": array(object_schema({"format": FORMAT, "size": INTEGER, "href": STRING, "online_readable": BOOLEAN})),
    }
)
BOOTSTRAP = {
    "schema": enum("talebook.reader.bootstrap.v1"),
    "engine": enum("readest"),
    "book": object_schema(
        {
            "id": BOOK_ID,
            "title": {**STRING, "example": "三体"},
            "format": enum("epub"),
            "revision": STRING,
        }
    ),
    "resource": object_schema(
        {
            "kind": enum("authorized-epub-url"),
            "url": STRING,
            "mime": enum("application/epub+zip"),
            "range": BOOLEAN,
        }
    ),
    "navigation": object_schema({"back": STRING, "fallback": STRING}),
    "capabilities": {
        "type": "object",
        "additionalProperties": BOOLEAN,
        "example": {"readerCore": True, "tableOfContents": True, "annotations": False},
    },
}
REFER_BOOK = object_schema(
    {
        field: STRING
        for field in (
            "cover_url",
            "source",
            "website",
            "title",
            "author",
            "author_sort",
            "publisher",
            "isbn",
            "comments",
            "provider_key",
            "provider_value",
        )
    }
)
REFER_SUMMARY = object_schema({"event": enum("summary"), "failures": array(OBJECT), "total": INTEGER, "completed": INTEGER})
BOOK_DOWNLOAD_TYPES = ("application/octet-stream", "application/epub+zip", "application/pdf", "text/plain")
BOOK_DOWNLOAD_QUERY = {
    "inline": enum("0", "1"),
    "from": {**STRING, "description": "由 OPDS 客户端发起时使用 opds。"},
}
BOOK_DOWNLOAD_HEADERS = {
    "Range": {**STRING, "example": "bytes=0-1023"},
    "If-None-Match": STRING,
    "If-Modified-Since": STRING,
}
BOOK_DOWNLOAD_ERRORS = {
    "302": {"description": "跳转到登录或验证码页面。"},
    "304": {"description": "书籍文件自上次请求后未修改。"},
    "401": {"description": "客户端需要身份验证。"},
    "403": {"description": "账号未激活或缺少下载权限。"},
    "404": {"description": "书籍不可见或指定文件不存在。"},
    "416": {"description": "请求的字节区间无效。"},
}
BOOK_FILE_HEADERS = {
    "ETag": {"schema": STRING},
    "Last-Modified": {"schema": STRING},
    "Content-Length": {"schema": INTEGER},
    "Accept-Ranges": {"schema": enum("bytes")},
}


OPERATIONS = {
    "BookDetail.get": operation(
        "查看一本可见书籍的详情",
        PUBLIC,
        fields={"book": BOOK_DETAIL, "kindle_sender": STRING, "conversion_options": array()},
        errors=("book.not_found",),
        example={
            "err": "ok",
            "msg": "",
            "book": {"id": 1, "title": "三体", "aliases": []},
            "kindle_sender": "",
            "conversion_options": [],
        },
    ),
    "BookConverter.get": operation(
        "查询书籍格式转换任务",
        OWNER,
        query={"task_id": {**INTEGER, "minimum": 1}},
        required_query=("task_id",),
        fields={"task_id": INTEGER, "status": STRING, "progress": NUMBER, "error_message": STRING},
        errors=("params.book.invalid", "params.convert.task_missing", "user.no_permission"),
    ),
    "BookConverter.post": operation(
        "转换书籍格式",
        OWNER,
        body=form({"source_format": FORMAT, "target_format": FORMAT}, ("source_format", "target_format")),
        fields={"task_id": INTEGER, "status": STRING, "progress": NUMBER, "content": STRING},
        errors=(
            "params.book.converting",
            "params.book.invalid",
            "params.convert.media_type",
            "params.convert.source_missing",
            "params.convert.target_exists",
            "params.convert.unsupported",
            "user.no_permission",
        ),
    ),
    "BookDelete.post": operation("将书籍移入回收站", OWNER, errors=("permission",)),
    "BookDeleteFormat.post": operation(
        "删除书籍的一种格式",
        OWNER,
        body=request_body({"format": FORMAT}, ("format",)),
        errors=("format.not_found", "last.format", "params.book.invalid", "params.missing", "permission", "fail"),
    ),
    "BookDownload.get": operation(
        "下载或内联打开指定格式的书籍",
        PUBLIC,
        query=BOOK_DOWNLOAD_QUERY,
        description="按站点设置与书籍可见性鉴权。返回的文件名由站点设置和下载来源决定。",
        responses={
            "200": media_response("书籍原始文件。", BOOK_DOWNLOAD_TYPES),
            "206": media_response("按字节区间返回书籍内容。", BOOK_DOWNLOAD_TYPES),
            **BOOK_DOWNLOAD_ERRORS,
        },
        headers=BOOK_DOWNLOAD_HEADERS,
    ),
    "BookDownload.head": operation(
        "查询书籍文件响应头",
        PUBLIC,
        query=BOOK_DOWNLOAD_QUERY,
        headers=BOOK_DOWNLOAD_HEADERS,
        responses={
            "200": {"description": "返回文件响应头。", "headers": BOOK_FILE_HEADERS},
            "206": {
                "description": "返回指定字节区间的响应头。",
                "headers": {**BOOK_FILE_HEADERS, "Content-Range": {"schema": STRING}},
            },
            **BOOK_DOWNLOAD_ERRORS,
        },
        description="与 GET 使用相同的书籍可见性和下载权限。Moke 使用 ETag 或 Last-Modified 检查离线副本。",
    ),
    "BookEdit.post": operation(
        "编辑书籍元数据或上传封面",
        OWNER,
        body=EDIT_BODY,
        errors=("params.aliases.invalid", "params.pudate.invalid", "permission"),
        description="封面请求使用 cover 文件。部分元数据支持 __DELETE__ 清空值。",
    ),
    "BookFavorite.get": operation(
        "列出个人收藏的书籍", LOGIN, fields=BOOK_LIST, description="带书籍 ID 的路径沿用个人收藏列表行为。"
    ),
    "BookFavorite.post": operation(
        "设置一本书的收藏状态",
        LOGIN,
        body=request_body({"favorite": {**BOOLEAN, "default": False}}),
        errors=("params.book.invalid",),
    ),
    "BookSendToMail.post": operation(
        "将书籍发送到 Kindle 邮箱",
        LOGIN,
        body=request_body({"email": {**STRING, "format": "email"}}, ("email",)),
        errors=(
            "book.not_found",
            "email.invalid",
            "file.missing",
            "file.too_large",
            "format.not_found",
            "params.invalid",
            "params.missing",
            "permission",
        ),
    ),
    "BookSetMediaType.post": operation(
        "设定混合格式书籍的媒体类型",
        OWNER,
        body=request_body({"media_type": enum("ebook", "comic")}, ("media_type",)),
        fields={"media_type": STRING, "media_type_locked": BOOLEAN},
        errors=("db.update.failed", "media_type.not_mixed", "params.book.invalid", "params.media_type", "permission"),
    ),
    "BookReaderBootstrap.get": operation(
        "取得阅读器启动与 EPUB 资源信息",
        PUBLIC,
        query={"engine": enum("readest")},
        required_query=("engine",),
        optional_session=True,
        responses={
            "200": json_response(
                BOOTSTRAP,
                errors=("user.need_login", "user.activation_required", "user.no_permission"),
                description="启动参数包含阅读引擎、资源地址和与当前书籍对应的版本标识。",
            ),
            "400": json_response(errors=("reader.engine_unsupported",), err=None),
            "404": json_response(errors=("book.not_found", "reader.format_unsupported"), err=None),
            "409": json_response(errors=("reader.conversion_pending",), err=None),
            **CAPTCHA,
        },
    ),
    "BookReadingState.get": operation("获取个人书籍阅读状态", LOGIN, fields=READ_STATE),
    "BookReadingState.post": operation(
        "更新个人书籍阅读状态及次数",
        LOGIN,
        body=request_body({"read_state": enum(0, 1, 2, default=0), "download": INTEGER, "online_read": INTEGER}),
        errors=("params.book.invalid", "params.invalid"),
    ),
    "BookRefer.get": operation(
        "查找可用于更新的书籍元数据",
        LOGIN,
        query={"stream": STREAM},
        responses=stream_response(
            {"books": array(REFER_BOOK), "summary": REFER_SUMMARY},
            errors=("user.need_login", "book.not_found"),
            example='{"err":"ok"}\n{"event":"progress","total":1,"completed":0,"failures":[]}\n'
            '{"title":"三体","author":"刘慈欣","source":"示例来源"}\n'
            '{"event":"summary","total":1,"completed":1,"failures":[]}\n',
        ),
    ),
    "BookRefer.post": operation(
        "应用选定来源的书籍元数据",
        OWNER,
        body=form(
            {"provider_key": STRING, "provider_value": STRING, "only_cover": STRING, "only_meta": STRING},
            ("provider_key", "provider_value"),
        ),
        errors=(
            "book.not_found",
            "cover.empty",
            "metadata.not_found",
            "params.book.invalid",
            "params.conflict",
            "params.provider_key.invalid",
            "user.no_permission",
        ),
    ),
    "BookSaveMeta.post": operation(
        "将元数据写入电子书文件", OWNER, body=form({"fmt": FORMAT}), errors=("user.no_permission",)
    ),
    "BookSendToDevice.post": operation(
        "将书籍推送到选定设备",
        LOGIN,
        body=request_body(
            {"device_type": STRING, "device_url": STRING, "mailbox": STRING},
            ("device_type",),
            description="Kindle 使用 mailbox，其他推送设备使用 device_url。",
        ),
        errors=("book.not_found", "device.unsupported", "params.invalid", "params.missing", "permission"),
    ),
    "BookSeparate.post": operation(
        "将指定格式分离为另一本书籍",
        OWNER,
        body=request_body({"format": FORMAT}, ("format",)),
        fields={"original_book_id": INTEGER, "new_book_id": INTEGER},
        errors=(
            "book.create.failed",
            "book.invalid",
            "file.missing",
            "format.not_found",
            "last.format",
            "params.book.invalid",
            "params.invalid",
            "params.missing",
            "permission",
        ),
    ),
    "BookSetScope.post": operation(
        "切换书籍公开或私有状态", OWNER, errors=("db.update.failed", "params.book.invalid", "permission")
    ),
    "BookShelf.get": operation(
        "列出个人书架中的书籍", LOGIN, fields=BOOK_LIST, description="带书籍 ID 的路径沿用个人书架列表行为。"
    ),
    "BookShelf.post": operation(
        "更新一本书的书架收录状态",
        LOGIN,
        body=request_body({"shelf": {**BOOLEAN, "default": False}}),
        errors=("params.book.invalid",),
    ),
    "BookToPDF.post": operation(
        "请求将书籍转换为 PDF",
        OWNER,
        fields={"content": STRING},
        errors=("params.book.converting", "params.book.invalid", "user.no_permission"),
    ),
    "Index.get": operation(
        "获取首页推荐和最近添加的书籍",
        PUBLIC,
        query={
            "random": {**INTEGER, "minimum": 0, "description": "推荐书籍数量，上限由站点配置决定。"},
            "recent": {**INTEGER, "minimum": 0, "maximum": 200},
        },
        fields={
            "visible_books_count": INTEGER,
            "recommendations_enabled": BOOLEAN,
            "random_books_count": INTEGER,
            "new_books_count": INTEGER,
            "random_books": array(BOOK_SUMMARY),
            "new_books": array(BOOK_SUMMARY),
        },
        err=None,
        errors=("params.invalid",),
        example={
            "msg": "",
            "visible_books_count": 1,
            "recommendations_enabled": True,
            "random_books_count": 1,
            "new_books_count": 1,
            "random_books": [{"id": 1, "title": "三体"}],
            "new_books": [{"id": 1, "title": "三体"}],
        },
    ),
    "SearchBook.get": operation(
        "按关键词搜索书籍",
        PUBLIC,
        query={"name": {**STRING, "description": "搜索关键词。", "example": "三体"}, **PAGING},
        required_query=("name",),
        fields=BOOK_LIST,
        errors=("params.invalid",),
    ),
    "SearchSuggestions.get": operation(
        "查询书名或作者的搜索建议",
        PUBLIC,
        query={"name": {**STRING, "example": "三体"}, "field": enum("all", "title", "author", default="all")},
        fields={"items": array(object_schema({"name": STRING, "query": STRING}))},
        description="关键词为空或范围无效时返回空列表。",
    ),
    "RecentBook.get": operation("列出最近入库的书籍", PUBLIC, query=PAGING, fields=BOOK_LIST),
    "LibraryBook.get": operation(
        "按作者、出版社、标签或格式浏览书库",
        PUBLIC,
        query={**PAGING, "publisher": STRING, "author": STRING, "tag": STRING, "format": FORMAT, "stream": STREAM},
        responses=stream_response(BOOK_LIST),
        description="支持分页和逐行 JSON。流式模式每页最多 60 条。",
    ),
    "HotBook.get": operation("查看热门书籍", PUBLIC, query=PAGING, fields=BOOK_LIST),
    "BookScoped.get": operation(
        "查看自己的私有书籍",
        LOGIN,
        query={"start": PAGING["start"], "stream": STREAM},
        responses=stream_response(BOOK_LIST, errors=("user.need_login",)),
        description="每页最多 60 条。",
    ),
    "BookNav.get": operation(
        "获取书库分类导航",
        PUBLIC,
        fields={
            "navs": array(object_schema({"legend": STRING, "tags": array(object_schema({"name": STRING, "count": INTEGER}))}))
        },
    ),
    "BookUpload.post": operation(
        "上传并导入完整书籍文件",
        AUTH_UPLOAD,
        optional_session=True,
        body=upload({"ebook": BINARY}, ("ebook",)),
        fields=BOOK_UPLOAD_RESULTS,
        errors=("user.need_login", "permission", "params.ebook", "params.filename", "params.format"),
    ),
    "BookUploadChunk.post": operation(
        "上传书籍文件的单个分片",
        AUTH_UPLOAD,
        optional_session=True,
        body=upload(
            {**CHUNKS, "chunk_index": {**INTEGER, "minimum": 0}, "chunk": BINARY},
            ("upload_id", "total_chunks", "chunk_index", "chunk"),
        ),
        description="分片从 0 编号。所有分片使用相同的上传标识和总分片数。",
        errors=("user.need_login", "permission", "params.chunk", "params.chunk_disabled", "params.upload_id"),
    ),
    "BookUploadComplete.post": operation(
        "合并分片并导入书籍",
        AUTH_UPLOAD,
        optional_session=True,
        body=form({**CHUNKS, "filename": {**STRING, "example": "三体.epub"}}, ("upload_id", "total_chunks", "filename")),
        fields=BOOK_UPLOAD_RESULTS,
        errors=(
            "user.need_login",
            "permission",
            "params.chunk",
            "params.chunk_disabled",
            "params.filename",
            "params.format",
            "params.upload_id",
        ),
    ),
    "TxtRead.get": operation(
        "读取 TXT 书籍的指定文本范围",
        LOGIN,
        query={"id": BOOK_ID, "start": {**INTEGER, "default": 0}, "end": {**INTEGER, "default": -1}},
        required_query=("id",),
        responses={
            "200": json_response(
                {"content": STRING},
                errors=(
                    "user.need_login",
                    "user.activation_required",
                    "user.no_permission",
                    "format error",
                ),
            ),
            **CAPTCHA,
        },
    ),
    "BookTxtInit.get": operation(
        "开始解析 TXT 或取得解析结果",
        PUBLIC,
        query={"id": BOOK_ID, "test": STRING},
        required_query=("id",),
        responses={
            "200": json_response(
                {
                    "data": object_schema(
                        {"wait": INTEGER, "name": STRING, "path": STRING, "content": array(), "encoding": STRING}
                    )
                },
                errors=("format error",),
            ),
            **CAPTCHA,
        },
    ),
    "BookReading.get": operation("列出个人在读书籍", LOGIN, fields=BOOK_LIST),
    "BookReadDone.get": operation("列出个人已读完书籍", LOGIN, fields=BOOK_LIST),
    "BookReadingStats.get": operation(
        "查看个人阅读统计和书单",
        LOGIN,
        fields={
            "stats": object_schema(
                {
                    "total_reading": INTEGER,
                    "total_read_done": INTEGER,
                    "month_reading": INTEGER,
                    "month_read_done": INTEGER,
                    "current_year": INTEGER,
                    "current_month": INTEGER,
                }
            ),
            "month_read_done_books": array(BOOK_SUMMARY),
            "current_reading_books": array(BOOK_SUMMARY),
        },
    ),
}
