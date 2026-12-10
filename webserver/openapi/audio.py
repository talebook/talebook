"""Audiobook catalogue, editing, playback and Podcast subscription."""

from .schema import (
    ADMIN,
    BOOK_SUMMARY,
    BOOLEAN,
    INTEGER,
    LOGIN,
    NUMBER,
    OBJECT,
    PUBLIC,
    STRING,
    array,
    enum,
    object_schema,
    operation,
    request_body,
)


OPTIONAL_ID = {**INTEGER, "nullable": True}
OPTIONAL_TIME = {**STRING, "nullable": True}
CHAPTER = object_schema(
    {
        "id": INTEGER,
        "number": INTEGER,
        "source_key": STRING,
        "title": STRING,
        "duration_ms": INTEGER,
        "size_bytes": INTEGER,
        "audio_url": STRING,
        "timeline_url": STRING,
    }
)
EDITION = object_schema(
    {
        "id": INTEGER,
        "book_id": INTEGER,
        "status": {**STRING, "example": "published"},
        "engine": STRING,
        "config": OBJECT,
        "has_script": BOOLEAN,
        "revision_number": INTEGER,
        "revision_of_edition_id": OPTIONAL_ID,
        "chapter_count": INTEGER,
        "completed_count": INTEGER,
        "duration_ms": INTEGER,
        "size_bytes": INTEGER,
        "created_by": INTEGER,
        "created_at": OPTIONAL_TIME,
        "updated_at": OPTIONAL_TIME,
        "published_at": OPTIONAL_TIME,
        "chapters": array(CHAPTER),
    }
)
SPEED = {**STRING, "default": "x1.0", "description": "语速从 x0.75 到 x1.5。"}
ENGINE = enum("edgetts", "qwen3tts", default="edgetts")
MODE = enum("quick", "advanced", default="quick")
QUALITY = enum("standard", default="standard")
PRIORITY = {**INTEGER, "default": 0, "minimum": -100, "maximum": 100}
JOB_CONFIG = {
    "engine": ENGINE,
    "speed": SPEED,
    "quality": QUALITY,
    "protagonist_voices": {"type": "object", "additionalProperties": STRING},
}
JOB = object_schema(
    {
        "id": INTEGER,
        "book_id": INTEGER,
        "edition_id": INTEGER,
        "creator_id": INTEGER,
        "mode": MODE,
        "status": {**STRING, "example": "queued"},
        "phase": STRING,
        "priority": PRIORITY,
        "config": object_schema(JOB_CONFIG),
        "chapter_selection": STRING,
        "progress": NUMBER,
        "cancel_requested": BOOLEAN,
        "attempts": INTEGER,
        "error_code": STRING,
        "error_message": STRING,
        "data": OBJECT,
        "plan": OBJECT,
        "generation": OBJECT,
        "created_at": OPTIONAL_TIME,
        "updated_at": OPTIONAL_TIME,
        "script_available": BOOLEAN,
        "book": {**BOOK_SUMMARY, "nullable": True},
    }
)
WORKSPACE = object_schema(
    {
        "characters": array(OBJECT),
        "chapters": array(object_schema({"number": INTEGER, "title": STRING, "text": STRING})),
        "revision": STRING,
        "editable": BOOLEAN,
        "normalization": OBJECT,
        "revision_info": OBJECT,
    }
)
GENERATION = object_schema(
    {
        "enabled": BOOLEAN,
        "compatible": BOOLEAN,
        "permitted": BOOLEAN,
        "can_generate": BOOLEAN,
        "can_manage": BOOLEAN,
        "reason": STRING,
        "health": {**OBJECT, "nullable": True},
        "engines": array(ENGINE),
        "quality_options": array(QUALITY),
        "capacity": object_schema({"ok": BOOLEAN, "free_bytes": INTEGER, "minimum_bytes": INTEGER}),
    }
)
PROGRESS = {
    "chapter_id": INTEGER,
    "position_ms": {**INTEGER, "minimum": 0, "default": 0},
    "listened_ms": INTEGER,
    "finished": BOOLEAN,
}
AUDIO_BOOK = {**BOOK_SUMMARY["properties"], "edition": EDITION}
HOME_BOOKS = array(object_schema({**AUDIO_BOOK, "listening_progress": {**object_schema(PROGRESS), "nullable": True}}))
SEGMENT = {**STRING, "maxLength": 64}
BOOKMARK_DATA = {
    "chapter_id": INTEGER,
    "position_ms": PROGRESS["position_ms"],
    "segment_id": SEGMENT,
    "note": {**STRING, "maxLength": 1000},
}
BOOKMARK = object_schema({"id": INTEGER, "reader_id": INTEGER, "edition_id": INTEGER, "create_time": STRING, **BOOKMARK_DATA})
STATE_ERRORS = ("not_found", "params.invalid", "state.invalid")
STATS = {
    "first_party": object_schema({"listened_ms": INTEGER, "sessions": INTEGER, "completed_books": INTEGER}),
    "podcast_estimated": object_schema({"requests": INTEGER, "bytes": INTEGER}),
}

OPERATIONS = {
    "AudiobookHome.get": operation(
        "获取有声书首页",
        PUBLIC,
        optional_session=True,
        fields={"enabled": BOOLEAN, "continue_listening": HOME_BOOKS, "recent": HOME_BOOKS, "completed": HOME_BOOKS},
        description="最近发布最多 24 本。登录后返回个人收听进度。",
    ),
    "AudiobookList.get": operation(
        "搜索已发布的有声书",
        PUBLIC,
        query={"keyword": {**STRING, "description": "匹配书名或作者。"}},
        fields={"total": INTEGER, "books": array(object_schema(AUDIO_BOOK))},
    ),
    "AudiobookDetail.get": operation(
        "查看一本书的有声版本与生成能力",
        PUBLIC,
        optional_session=True,
        fields={"book": BOOK_SUMMARY, "editions": array(EDITION), "generation": GENERATION, "backup_retention": INTEGER},
        errors=("not_found", "media_type.not_supported"),
        description="可见版本随当前用户的管理权限而变化。",
    ),
    "AudiobookDetail.delete": operation(
        "删除一本书的全部有声版本",
        ADMIN,
        fields={"deleted": OBJECT},
        errors=("audiobook.cleanup_failed",),
    ),
    "AudiobookBackupCleanup.delete": operation(
        "按保留数量清理有声书备份版本",
        ADMIN,
        fields={
            "retention": INTEGER,
            "deleted_edition_ids": array(INTEGER),
            "deleted_count": INTEGER,
            "skipped_edition_ids": array(INTEGER),
            "freed_bytes": INTEGER,
            "cleanup_warnings": array(STRING),
        },
    ),
    "AudiobookJobCreate.post": operation(
        "创建有声书生成任务",
        LOGIN,
        body=request_body(
            {
                **JOB_CONFIG,
                "mode": MODE,
                "chapters": {**STRING, "description": "生成章节选段，留空表示全部。"},
                "priority": PRIORITY,
            }
        ),
        fields={"job": JOB, "deduplicated": BOOLEAN},
        errors=(
            "not_found",
            "permission",
            "params.invalid",
            "format.not_supported",
            "media_type.not_supported",
            "audiobook.disabled",
            "audiobook.disk_low",
        ),
        description="需要管理员权限，或站点已允许书籍拥有者生成。相同进行中任务返回原任务。",
    ),
    "AudiobookJobs.get": operation(
        "列出有声书生成任务",
        LOGIN,
        query={"status": {**STRING, "example": "queued"}},
        fields={"jobs": array(JOB)},
        description="最多返回 200 条。用户只能查看自己创建的任务，管理员可查看全站任务。",
    ),
    "AudiobookJobAction.patch": operation(
        "取消、重试或调整有声书任务优先级",
        LOGIN,
        body=request_body({"action": enum("cancel", "retry", "priority"), "priority": PRIORITY}, ("action",)),
        fields={"job": JOB},
        errors=STATE_ERRORS,
        description="只有任务创建者或管理员可操作，调整优先级仅限管理员。",
    ),
    "AudiobookWorkspace.get": operation(
        "读取有声书审查脚本",
        LOGIN,
        fields={"job": JOB, "workspace": WORKSPACE},
        errors=("not_found",),
        description="仅任务创建者和管理员可查看。",
    ),
    "AudiobookWorkspace.patch": operation(
        "修改有声书脚本章节或角色",
        LOGIN,
        body=request_body(
            {
                "kind": enum("characters", "chapter"),
                "characters": array(OBJECT),
                "chapter_number": INTEGER,
                "text": STRING,
                "revision": STRING,
            },
            ("kind", "revision"),
            description="kind=characters 提供 characters。kind=chapter 提供 chapter_number 和 text。",
        ),
        fields={"workspace": WORKSPACE},
        errors=(*STATE_ERRORS, "script.invalid"),
        description="仅任务创建者和管理员可编辑等待审查的脚本，revision 为读取脚本时获得的修订标识。",
    ),
    "AudiobookConfirm.post": operation(
        "确认脚本并继续生成",
        LOGIN,
        body=request_body(
            {"scope": enum("book", "chapter", default="book"), "chapter_number": INTEGER},
            description="重新生成指定章节时传 scope=chapter 和 chapter_number。",
        ),
        fields={"job": JOB},
        errors=(*STATE_ERRORS, "revision.full_required"),
    ),
    "AudiobookRevisionCreate.post": operation(
        "从已发布有声版本建立修订",
        ADMIN,
        fields={"edition": EDITION, "job": JOB},
        errors=("not_found", "state.conflict", "state.invalid"),
    ),
    "AudiobookManifest.get": operation(
        "获取已发布有声版本的播放清单",
        PUBLIC,
        optional_session=True,
        fields={
            "manifest": EDITION,
            "progress": {
                **object_schema(
                    {
                        **PROGRESS,
                        "segment_id": SEGMENT,
                        "version": INTEGER,
                    }
                ),
                "nullable": True,
            },
        },
        errors=("not_found",),
        description="清单含章节音频和时间轴地址。登录后返回已有的个人进度。",
    ),
    "AudiobookManifest.patch": operation(
        "发布、回滚或删除有声版本",
        ADMIN,
        body=request_body({"action": enum("publish", "rollback", "delete"), "allow_partial": BOOLEAN}, ("action",)),
        fields={"edition": EDITION},
        errors=(*STATE_ERRORS, "partial.confirmation_required"),
        description="发布部分章节的版本需要 allow_partial=true。删除成功时只返回确认。",
    ),
    "AudiobookTimeline.get": operation(
        "读取有声章节的段落时间轴",
        PUBLIC,
        fields={"timeline": {**OBJECT, "description": "Voicebook 为该章节生成的时间轴对象。"}},
        errors=("not_found",),
    ),
    "PlaybackSessionCreate.post": operation(
        "创建有声书播放会话",
        LOGIN,
        headers={"User-Agent": {**STRING, "maxLength": 1000}},
        body=request_body({"source": enum("web", "candle", default="web"), "device_id": {**STRING, "maxLength": 128}}),
        fields={"session_id": {**STRING, "example": "e30a2d6be7364156b2ea3ec5862d0dfa"}},
        errors=("not_found",),
    ),
    "PlaybackSessionUpdate.patch": operation(
        "记录播放会话与跨设备续听进度",
        LOGIN,
        body=request_body(
            {
                "chapter_id": INTEGER,
                "position_ms": PROGRESS["position_ms"],
                "segment_id": SEGMENT,
                "completed": BOOLEAN,
                "version": INTEGER,
                "listened_delta_ms": {**INTEGER, "minimum": 0, "maximum": 60000},
            },
            ("chapter_id",),
        ),
        fields={"version": INTEGER},
        errors=("not_found", "params.invalid", "progress.conflict"),
        description="进度发生冲突时返回服务端的 version。",
    ),
    "PlaybackSessionUpdate.post": operation(
        "结束个人有声书播放会话",
        LOGIN,
        errors=("not_found",),
    ),
    "AudiobookBookmarks.get": operation(
        "列出指定有声版本的个人书签",
        LOGIN,
        fields={"bookmarks": array(BOOKMARK)},
    ),
    "AudiobookBookmarks.post": operation(
        "为有声书章节添加书签",
        LOGIN,
        body=request_body(BOOKMARK_DATA, ("chapter_id",)),
        fields={"bookmark": BOOKMARK},
        errors=("params.invalid",),
    ),
    "PodcastSubscriptionAPI.get": operation(
        "查看个人 Podcast 订阅状态",
        LOGIN,
        fields={
            "subscription": {
                **object_schema(
                    {
                        "active": BOOLEAN,
                        "token_hint": STRING,
                        "frozen": BOOLEAN,
                        "frozen_reason": STRING,
                    }
                ),
                "nullable": True,
            }
        },
        description="没有活动订阅时返回 subscription=null。",
    ),
    "PodcastSubscriptionAPI.post": operation(
        "创建或轮换个人 Podcast 订阅链接",
        LOGIN,
        fields={"feed_url": {**STRING, "example": "https://example.org/podcast/v1/EXAMPLE/feed.xml"}, "token_hint": STRING},
        errors=("podcast.disabled",),
        description="完整链接在此响应中发放。创建新链接会使之前的链接失效。",
    ),
    "PodcastSubscriptionAPI.patch": operation(
        "设置在个人 Podcast 中隐藏的书籍",
        LOGIN,
        body=request_body({"hidden_book_ids": array(INTEGER)}),
        fields={"hidden_book_ids": array(INTEGER)},
        errors=("not_found", "params.invalid"),
    ),
    "PodcastSubscriptionAPI.delete": operation("撤销个人 Podcast 订阅链接", LOGIN),
    "PodcastAudit.get": operation(
        "查看 Podcast 访问审计",
        ADMIN,
        fields={
            "logs": array(
                object_schema(
                    {
                        "id": INTEGER,
                        "subscription_id": INTEGER,
                        "book_id": OPTIONAL_ID,
                        "chapter_id": OPTIONAL_ID,
                        "kind": STRING,
                        "method": STRING,
                        "status": INTEGER,
                        "range_start": OPTIONAL_ID,
                        "range_end": OPTIONAL_ID,
                        "bytes_sent": INTEGER,
                        "ip": STRING,
                        "user_agent": STRING,
                        "protected": BOOLEAN,
                        "created_at": STRING,
                    }
                )
            )
        },
        description="按时间倒序返回最多 500 条访问记录。",
    ),
    "PodcastAudit.patch": operation(
        "冻结订阅或设置审计记录保留",
        ADMIN,
        body=request_body(
            {
                "action": enum("freeze", "unfreeze"),
                "subscription_id": INTEGER,
                "reason": {**STRING, "default": "manual"},
                "ids": {**array(INTEGER), "maxItems": 500},
                "protected": {**BOOLEAN, "default": True},
            },
            required_body=True,
            description="冻结或解冻需提供 action 和 subscription_id。设置记录保留需提供 ids 和 protected。",
        ),
        fields={
            "subscription_id": INTEGER,
            "frozen": BOOLEAN,
            "frozen_reason": STRING,
            "updated": INTEGER,
            "protected": BOOLEAN,
        },
        errors=("not_found", "params.invalid"),
    ),
    "AudiobookVoices.get": operation(
        "列出有声书生成可用的音色",
        LOGIN,
        fields={
            "catalog": object_schema(
                {
                    "voices": array(object_schema({"engine": ENGINE, "voice_id": STRING, "preview_url": STRING})),
                    "scene_definitions": array(OBJECT),
                }
            )
        },
        errors=("voicebook.unavailable",),
    ),
    "AudiobookMyStats.get": operation("查看个人有声书收听统计", LOGIN, fields=STATS),
    "AudiobookAdminStats.get": operation(
        "查看全站有声书和 Podcast 统计",
        ADMIN,
        fields={
            **STATS,
            "first_party": object_schema({"listened_ms": INTEGER, "sessions": INTEGER}),
            "jobs": object_schema({"total": INTEGER, "failed": INTEGER}),
        },
    ),
}
