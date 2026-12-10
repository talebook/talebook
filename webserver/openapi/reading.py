"""Annotations, comic pages and reading progress."""

from .schema import (
    BOOLEAN,
    INTEGER,
    LOGIN,
    NUMBER,
    OBJECT,
    PUBLIC,
    STRING,
    array,
    enum,
    json_response,
    media_response,
    object_schema,
    operation,
    request_body,
)


NULLABLE_TIME = {**STRING, "nullable": True}
PROGRESS = {"progress": OBJECT, "update_time": NULLABLE_TIME}
SOURCE_FILTERS = {
    "book_id": INTEGER,
    "source_name": STRING,
    "source_connection_id": STRING,
    "source_annotation_id": STRING,
    "source_run_id": STRING,
    "source_sync_status": STRING,
}
PAGINATION = {
    "cursor": {**INTEGER, "minimum": 0, "default": 0},
    "limit": {**INTEGER, "minimum": 1, "maximum": 100, "default": 20},
}
ANNOTATION_FIELDS = {
    "annotation_type": enum("highlight", "note", "bookmark", "chapter_comment", "book_comment"),
    "cfi": STRING,
    "range_cfi": STRING,
    "chapter": STRING,
    "quote_text": STRING,
    "content": STRING,
    "color": STRING,
    "is_private": {**BOOLEAN, "default": True},
}
ANNOTATION = object_schema(
    {
        "id": INTEGER,
        "book_id": INTEGER,
        "reader_id": INTEGER,
        "root_id": {**INTEGER, "nullable": True},
        **ANNOTATION_FIELDS,
        "sources": array(),
    }
)
ANNOTATION_ERROR = ("annotation.not_found", "params.book.invalid", "params.invalid")
ANNOTATION_PAGE = {"items": array(ANNOTATION), "next_cursor": {**STRING, "nullable": True}, "has_more": BOOLEAN}
DELETE_SOURCES = {k: v for k, v in SOURCE_FILTERS.items() if k != "source_sync_status"}
COMIC_PROGRESS = {
    "kind": enum("comic"),
    "version": enum(1),
    "pageId": STRING,
    "pageIndex": INTEGER,
    "percent": {**NUMBER, "minimum": 0, "maximum": 100},
    "completed": BOOLEAN,
}
COMIC_PROGRESS_SCHEMA = object_schema(COMIC_PROGRESS, tuple(COMIC_PROGRESS))
HASH = {**STRING, "pattern": "^[0-9a-f]{64}$", "example": "a" * 64}
FILE_VERSION = {**STRING, "pattern": "^sha256:[0-9a-f]{64}$", "example": "sha256:" + "a" * 64}
POSITION = object_schema(
    {
        "kind": enum("epub_cfi"),
        "cfi": {**STRING, "example": "epubcfi(/6/2!/4/2/1:0)"},
        "percentage": {**NUMBER, "minimum": 0, "maximum": 100},
    },
    ("kind", "cfi"),
)
VERSIONED_INPUT = {
    "instance_id": HASH,
    "account_id": HASH,
    "file_version": FILE_VERSION,
    "expected_progress_version": {**HASH, "nullable": True},
    "write_id": {**STRING, "format": "uuid", "example": "123e4567-e89b-42d3-a456-426614174000"},
}
VERSIONED_PROGRESS = {
    "instance_id": HASH,
    "account_id": HASH,
    "book_id": INTEGER,
    "format": enum("EPUB"),
    "file_version": FILE_VERSION,
    "current": object_schema(
        {
            "progress_version": {**HASH, "nullable": True},
            "position": {**POSITION, "nullable": True},
            "source": STRING,
            "preview_progress": {**OBJECT, "nullable": True},
        }
    ),
}
PROGRESS_ERRORS = (
    "progress.unsupported",
    "progress.unsupported_format",
    "progress.unavailable",
    "progress.file_unavailable",
    "params.book.invalid",
    "user.activation_required",
    "user.no_permission",
)


def conditional_body():
    required = (*VERSIONED_INPUT, "operation")
    save = object_schema({**VERSIONED_INPUT, "operation": enum("save"), "position": POSITION}, (*required, "position"))
    keep = object_schema({**VERSIONED_INPUT, "operation": enum("keep")}, required)
    return request_body(
        required=required,
        schema={"oneOf": [{**save, "additionalProperties": False}, {**keep, "additionalProperties": False}]},
        description="save 需要 position。keep 确认服务端当前位置。expected_progress_version 必传，首次没有版本时传 null。",
    )


OPERATIONS = {
    "BookAnnotations.get": operation(
        "列出单本书的可见笔记或评论",
        LOGIN,
        query={
            "chapter": STRING,
            "scope": enum("visible", "mine", default="visible"),
            "view": enum("paragraph", "chapter", "book", "mine"),
            "paragraph_cfi": {**STRING, "description": "view=paragraph 时必填。"},
            **PAGINATION,
        },
        fields={"annotations": array(ANNOTATION), **ANNOTATION_PAGE},
        description="提供 view 时返回阅读器分页结果。段落视图还会按定位参数查找。",
        errors=ANNOTATION_ERROR,
    ),
    "BookAnnotations.post": operation(
        "新增或同步笔记、划线与评论",
        LOGIN,
        body=request_body(
            {
                **ANNOTATION_FIELDS,
                "root_id": INTEGER,
                "reply_to_id": INTEGER,
                "client_id": {**STRING, "maxLength": 64},
                "source_name": STRING,
                "source_connection_id": STRING,
                "source_annotation_id": STRING,
                "source_run_id": STRING,
                "source_position": OBJECT,
                "source_raw_hash": STRING,
                "source_updated_at": STRING,
            },
            required_body=True,
        ),
        fields={
            "annotation": ANNOTATION,
            "created": BOOLEAN,
            "stale_ignored": BOOLEAN,
            "conflict_protected": BOOLEAN,
            "sync_enqueued": BOOLEAN,
        },
        description="回复通过 root_id 指定主评论，可带 reply_to_id。普通笔记需要 client_id，来源同步需提供 source_name 与 source_annotation_id。",
        errors=(*ANNOTATION_ERROR, "annotation.id_conflict"),
    ),
    "BookAnnotationSummary.get": operation(
        "按段落汇总章节公开评论数",
        LOGIN,
        query={"chapter": STRING},
        fields={"items": array(object_schema({"paragraph_cfi": STRING, "count": INTEGER}))},
        errors=("params.book.invalid",),
    ),
    "BookAnnotationItem.get": operation(
        "获取指定笔记或评论详情", LOGIN, fields={"annotation": ANNOTATION}, errors=ANNOTATION_ERROR
    ),
    "BookAnnotationItem.put": operation(
        "编辑自己的笔记或评论",
        LOGIN,
        body=request_body(ANNOTATION_FIELDS, required_body=True),
        fields={"annotation": ANNOTATION, "sync_enqueued": BOOLEAN},
        description="回复允许编辑正文。划线固定为私有。",
        errors=ANNOTATION_ERROR,
    ),
    "BookAnnotationItem.delete": operation(
        "删除自己的笔记及关联回复", LOGIN, fields={"deleted": INTEGER}, errors=ANNOTATION_ERROR
    ),
    "BookAnnotationReplies.get": operation(
        "分页读取主评论的回复", LOGIN, query=PAGINATION, fields=ANNOTATION_PAGE, errors=ANNOTATION_ERROR
    ),
    "BookAnnotationVote.put": operation(
        "点赞、点踩或取消评论投票",
        LOGIN,
        body=request_body({"value": enum(1, -1, 0)}, ("value",)),
        fields={"like_count": INTEGER, "dislike_count": INTEGER, "user_vote": INTEGER},
        errors=ANNOTATION_ERROR,
    ),
    "AnnotationCollection.get": operation(
        "按书籍与来源列出个人笔记",
        LOGIN,
        query=SOURCE_FILTERS,
        fields={"annotations": array(ANNOTATION)},
        errors=("params.invalid",),
    ),
    "AnnotationCollection.delete": operation(
        "按条件清理个人笔记的来源关联",
        LOGIN,
        query=DELETE_SOURCES,
        fields={"sources_deleted": INTEGER, "annotations_deleted": INTEGER},
        description="至少提供一个 source_ 来源条件。",
        errors=("params.invalid",),
    ),
    "AnnotationExport.get": operation(
        "导出个人笔记及可见回复",
        LOGIN,
        query=SOURCE_FILTERS,
        fields={
            "export": object_schema(
                {"schema": enum("talebook.annotations.v2"), "exported_at": STRING, "annotations": array(ANNOTATION)}
            )
        },
        errors=("params.invalid",),
    ),
    "AnnotationExport.delete": operation(
        "通过旧导出路径清理笔记来源",
        LOGIN,
        query=DELETE_SOURCES,
        fields={"sources_deleted": INTEGER, "annotations_deleted": INTEGER},
        description="迁移到 DELETE /api/annotations。",
        deprecated=True,
        errors=("params.invalid",),
    ),
    "ComicManifestHandler.get": operation(
        "读取漫画页清单和版本",
        LOGIN,
        responses={
            "200": json_response(
                {
                    "contract_version": enum(1),
                    "book_id": INTEGER,
                    "title": STRING,
                    "format": STRING,
                    "revision": STRING,
                    "pages_count": INTEGER,
                    "pages": array(
                        object_schema(
                            {
                                "id": STRING,
                                "index": INTEGER,
                                "url": STRING,
                                "width": INTEGER,
                                "height": INTEGER,
                                "mime_type": STRING,
                            }
                        )
                    ),
                },
                errors=("user.need_login", "comic.page_not_found", "comic.format_not_supported"),
            ),
            "403": json_response(err=None, errors=("captcha.required",)),
        },
        description="要求书籍可见且具备在线阅读权限。验证通过后返回可用于加载页面的签名地址。",
    ),
    "ComicPageHandler.get": operation(
        "加载指定漫画页的原始图像",
        PUBLIC,
        query={"revision": STRING, "token": {**STRING, "description": "页清单签发的令牌。已有会话时按该会话核对阅读权限。"}},
        responses={
            "200": media_response(
                "漫画页图像。", ("image/jpeg", "image/png", "image/webp", "image/gif", "image/avif", "image/bmp")
            ),
            "401": media_response("需要登录或有效页面令牌。", ("text/plain",), STRING),
            "403": {
                "description": "无阅读权限或需要人机验证。",
                "content": {
                    "text/plain": {"schema": STRING},
                    **json_response(err=None, errors=("captcha.required",))["content"],
                },
            },
            "404": media_response("书籍或页码无效。", ("text/plain",), STRING),
            "409": media_response("归档修订变化，须重新获取页清单。", ("text/plain",), STRING),
        },
    ),
    "ComicProgressHandler.get": operation(
        "读取漫画阅读进度",
        LOGIN,
        fields={**PROGRESS, "progress": object_schema(COMIC_PROGRESS)},
        description="响应可能为空进度对象，且会检查漫画版本与页号。",
    ),
    "ComicProgressHandler.post": operation(
        "更新漫画当前页和完成状态",
        LOGIN,
        body=request_body({"progress": COMIC_PROGRESS_SCHEMA}, ("progress",)),
        fields={"progress": COMIC_PROGRESS_SCHEMA},
        errors=("comic.progress_invalid", "comic.progress_stale"),
    ),
    "BookReadingProgress.get": operation(
        "读取个人的跨端阅读进度", LOGIN, fields=PROGRESS, description="旧客户端使用的自由格式进度对象。"
    ),
    "BookReadingProgress.post": operation(
        "保存旧客户端的跨端阅读进度",
        LOGIN,
        body=request_body({"progress": OBJECT}, ("progress",), description="客户端自由定义定位字段，序列化后最多 8 KiB。"),
        fields={"progress": OBJECT},
        errors=("params.book.invalid", "params.invalid"),
    ),
    "ConditionalReadingProgress.get": operation(
        "查询 EPUB 文件指纹和进度版本",
        LOGIN,
        fields=VERSIONED_PROGRESS,
        errors=PROGRESS_ERRORS,
        description="book_format 当前支持 EPUB，且需要具备在线阅读权限。",
    ),
    "ConditionalReadingProgress.post": operation(
        "按版本保存或确认 EPUB 阅读进度",
        LOGIN,
        body=conditional_body(),
        fields={
            **VERSIONED_PROGRESS,
            "receipt": object_schema(
                {"write_id": VERSIONED_INPUT["write_id"], "progress_version": {**HASH, "nullable": True}, "replayed": BOOLEAN}
            ),
        },
        errors=(
            *PROGRESS_ERRORS,
            "params.invalid",
            "progress.account_mismatch",
            "progress.instance_mismatch",
            "progress.file_version_changed",
            "progress.write_id_reused",
            "progress.version_conflict",
        ),
        description="请求最大 8 KiB。基于文件指纹、进度版本和写入标识校验。",
    ),
    "ReadingProgressCapability.get": operation(
        "查询条件进度协议、实例和账号标识",
        LOGIN,
        fields={"protocol": STRING, "instance_id": HASH, "account_id": HASH, "formats": OBJECT},
        errors=("progress.unavailable", "progress.unsupported"),
    ),
}
