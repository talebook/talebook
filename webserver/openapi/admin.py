"""Site settings, library maintenance, OPDS import and file import."""

from .schema import (
    ADMIN,
    BINARY,
    BOOK_SUMMARY,
    BOOLEAN,
    INTEGER,
    LOGIN,
    OBJECT,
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


DB_FIELDS = {
    "user_database": {
        **STRING,
        "description": "完整的 SQLAlchemy 连接地址。",
        "example": "sqlite:////data/books/calibre-webserver.db",
    },
    "db_url": {**STRING, "description": "旧版连接地址字段。"},
    "db_type": enum("sqlite", "mysql", "mariadb"),
    "db_host": {**STRING, "default": "localhost"},
    "db_port": {**STRING, "default": "3306"},
    "db_name": STRING,
    "db_user": STRING,
    "db_pass": {**STRING, "format": "password"},
}
PASSWORD = {**STRING, "format": "password"}
IDLIST = {"idlist": array(INTEGER)}
HASHLIST = {"hashlist": {"oneOf": [array(STRING), STRING]}}
TASK_COUNTS = object_schema({"total": INTEGER, "done": INTEGER, "skip": INTEGER, "fail": INTEGER})
SORT_PAGE = {
    "page": {**INTEGER, "default": 1, "minimum": 1},
    "num": {**INTEGER, "default": 20, "description": "每页条数。小于或等于 0 时返回全部。"},
    "desc": enum("true", "false"),
}
USER_FIELDS = {
    "username": STRING,
    "name": STRING,
    "email": {**STRING, "format": "email"},
    "password": PASSWORD,
    "active": BOOLEAN,
    "admin": BOOLEAN,
    "permission": {**STRING, "description": "用户权限代码。"},
}
USER = object_schema(
    {
        "id": INTEGER,
        "username": STRING,
        "name": STRING,
        "email": STRING,
        "avatar": STRING,
        "provider": STRING,
        "is_active": BOOLEAN,
        "is_admin": BOOLEAN,
        "is_demo": BOOLEAN,
        "extra": OBJECT,
        "create_time": STRING,
        "update_time": STRING,
        "access_time": STRING,
        "can_upload": BOOLEAN,
        "can_download": BOOLEAN,
        "can_edit": BOOLEAN,
    }
)
SETTINGS = object_schema(
    {
        "site_title": STRING,
        "INVITE_MODE": BOOLEAN,
        "INVITE_CODE": PASSWORD,
        "DOWNLOAD_FILENAME_FORMAT": STRING,
        "AUDIOBOOK_BACKUP_RETENTION": INTEGER,
        "MAX_CHUNK_COUNT": INTEGER,
        "MAX_UPLOAD_SIZE": {"oneOf": [INTEGER, STRING]},
        "scan_upload_path": STRING,
        "user_database": STRING,
    }
)
UPDATE_STATUS = object_schema(
    {
        "current_version": STRING,
        "latest_version": STRING,
        "has_update": BOOLEAN,
        "latest_release_url": STRING,
        "latest_release_name": STRING,
        "latest_release_body": STRING,
        "check_error": {**STRING, "nullable": True},
        "last_check_time": {**STRING, "nullable": True},
    }
)
OPDS_SOURCE_FIELDS = {"name": STRING, "url": {**STRING, "format": "uri"}, "description": STRING}
OPDS_SOURCE = object_schema({"id": INTEGER, **OPDS_SOURCE_FIELDS, "active": BOOLEAN})
OPDS_BOOK = object_schema({"title": STRING, "author": STRING, "acquisition_link": STRING, "cover": STRING})
OPDS_ASYNC = {"async": BOOLEAN}
SCAN_ITEM = object_schema(
    {
        "id": INTEGER,
        "path": STRING,
        "hash": STRING,
        "title": STRING,
        "author": STRING,
        "publisher": STRING,
        "tags": STRING,
        "book_id": {**INTEGER, "nullable": True},
        "status": STRING,
        "data": OBJECT,
        "create_time": STRING,
        "update_time": STRING,
    }
)
SCAN_SUMMARY = object_schema({"total": INTEGER, "done": INTEGER, "todo": INTEGER, "failed": INTEGER})
SCAN_TASK = object_schema(
    {
        "active": BOOLEAN,
        "kind": {**STRING, "nullable": True},
        "cancelled": BOOLEAN,
        "processed": INTEGER,
        "failed": INTEGER,
    }
)
SCAN_PROGRESS = {"status": object_schema({"total": INTEGER, "done": INTEGER}), "summary": SCAN_SUMMARY, "task": SCAN_TASK}
DIR_PATH = {**STRING, "example": "/data/import"}
DIR_FIELDS = {
    "path": DIR_PATH,
    "readable": BOOLEAN,
    "writable": BOOLEAN,
    "is_symlink": BOOLEAN,
    "in_allowed_roots": BOOLEAN,
}
IMPORT_DIR = object_schema(
    {
        **DIR_FIELDS,
        "exists": BOOLEAN,
        "is_dir": BOOLEAN,
        "allowed_roots": array(STRING),
        "file_count": INTEGER,
        "supported_file_count": INTEGER,
        "truncated": BOOLEAN,
        "checked_at": STRING,
        "status": STRING,
        "msg": STRING,
    }
)
IMPORT_MODE = enum("index", "copy", "move", default="copy")
WATCH_STATUS = object_schema(
    {
        "state": STRING,
        "queued": INTEGER,
        "running": INTEGER,
        "failed": INTEGER,
        "last_scan_at": {**STRING, "nullable": True},
        "message": STRING,
    }
)
IMPORT_SETTINGS = object_schema(
    {
        "scan_upload_path": DIR_PATH,
        "import_mode": IMPORT_MODE,
        "auto_watch_enabled": BOOLEAN,
        "allowed_roots": array(STRING),
        "directory_check": IMPORT_DIR,
        "watch_status": WATCH_STATUS,
    }
)

OPERATIONS = {
    "AdminSSL.post": operation(
        "安装 HTTPS 证书和私钥",
        ADMIN,
        body=upload({"ssl_crt": BINARY, "ssl_key": BINARY}, ("ssl_crt", "ssl_key")),
        errors=(
            "permission",
            "params.ssl_error",
            "internal.ssl_save_error",
            "internal.nginx_test_error",
            "internal.nginx_reload_error",
            "internal.ssl_rollback_error",
        ),
    ),
    "AdminUsers.get": operation(
        "分页列出站点账号",
        ADMIN,
        query={
            **SORT_PAGE,
            "sort": enum("id", "access_time", "create_time", "update_time", "username", default="access_time"),
        },
        fields={"users": object_schema({"items": array(USER), "total": INTEGER})},
        description="列表包含账号状态、权限和访问时间。",
    ),
    "AdminUsers.post": operation(
        "创建、更新或删除站点账号",
        ADMIN,
        body=request_body(
            {"id": INTEGER, "delete": BOOLEAN, **USER_FIELDS},
            description="新账号需要 username、name、email、password。编辑账号传 id 和变化字段。"
            "传 id 和 delete=true 删除该账号。",
            required_body=True,
        ),
        errors=(
            "params.fields.invalid",
            "params.fields.required",
            "params.permission.invalid",
            "params.user.invalid",
            "params.user.not_exist",
            "db.error",
        ),
    ),
    "AdminUsersBatch.post": operation(
        "批量调整账号权限",
        ADMIN,
        body=request_body(
            {
                "ids": array(INTEGER),
                "permission": USER_FIELDS["permission"],
            },
            ("ids", "permission"),
        ),
        fields={"updated": INTEGER},
        errors=("params.ids.required", "params.ids.too_many", "params.permission.invalid", "params.user.invalid"),
    ),
    "AdminInstall.get": operation(
        "查询站点是否已安装",
        PUBLIC,
        err="installed",
        msg=False,
        description="err 为 installed 或旧拼写 not_intalled。",
    ),
    "AdminInstall.post": operation(
        "初始化站点与管理员账号",
        PUBLIC,
        body=form(
            {
                **DB_FIELDS,
                "title": STRING,
                "username": STRING,
                "password": PASSWORD,
                "email": USER_FIELDS["email"],
                "code": STRING,
                "invite": STRING,
            },
            ("username", "password", "email", "title"),
        ),
        fields={"rsp": SETTINGS},
        errors=(
            "installed",
            "params.invalid",
            "params.email.invalid",
            "params.username.invalid",
            "params.password.invalid",
            "db.connect_failed",
            "db.error",
            "file.permission",
        ),
        description="仅首次安装时可调用。",
    ),
    "AdminSettings.get": operation(
        "查看站点设置",
        ADMIN,
        fields={
            "settings": SETTINGS,
            "sns": array(
                object_schema(
                    {
                        "value": STRING,
                        "text": STRING,
                        "link": STRING,
                    }
                )
            ),
            "site_url": STRING,
        },
        errors=("permission",),
        description="演示账号可以读取默认设置。",
    ),
    "AdminSettings.post": operation(
        "保存站点设置",
        ADMIN,
        body=request_body(schema=SETTINGS, required_body=True),
        fields={"rsp": SETTINGS},
        errors=(
            "permission",
            "file.permission",
            "params.invite_code_required",
            "params.upload_size_order",
            "params.max_chunk_count",
            "params.audiobook_backup_retention",
            "params.download_filename_format",
        ),
        description="只发送需更新的设置。站点实际接受的设置键以服务器配置为准。",
    ),
    "AdminLibraryReconnect.post": operation("重新连接 Calibre 书库", ADMIN, errors=("library.reconnect_failed",)),
    "AdminTestMail.post": operation(
        "发送 SMTP 测试邮件",
        LOGIN,
        body=form(
            {
                "smtp_encryption": STRING,
                "smtp_server": STRING,
                "smtp_username": STRING,
                "smtp_password": PASSWORD,
            },
            ("smtp_encryption", "smtp_server", "smtp_username", "smtp_password"),
        ),
        errors=("email.server_error",),
        description="发送到 smtp_username 对应的邮箱。",
    ),
    "AdminTestDB.post": operation(
        "测试账号数据库连接",
        ADMIN,
        optional_session=True,
        body=form(DB_FIELDS),
        errors=("params.invalid", "db.connect_failed", "permission"),
        description="初始化阶段允许匿名访问。安装后需要管理员。SQLite 无需连接测试。",
    ),
    "AdminMigrateDB.post": operation(
        "迁移账号数据库",
        ADMIN,
        body=form(
            {
                **DB_FIELDS,
                "force": enum("0", "1", default="0"),
            }
        ),
        fields={"need_restart": BOOLEAN, "count": INTEGER},
        errors=(
            "params.invalid",
            "permission",
            "db.target_has_data",
            "db.migrate_failed",
            "file.permission",
        ),
        description="目标为 MySQL 或 MariaDB。目标已有数据时先返回条数，force=1 会覆盖目标数据。",
    ),
    "AdminUpdateCheck.get": operation("查看版本检查状态", ADMIN, fields={"status": UPDATE_STATUS}),
    "AdminUpdateCheck.post": operation("触发版本检查", ADMIN, fields={"status": UPDATE_STATUS}),
    "AdminBookList.get": operation(
        "分页列出书库中的书籍",
        ADMIN,
        query={**SORT_PAGE, "sort": {**STRING, "default": "id"}, "search": STRING},
        fields={"items": array(BOOK_SUMMARY), "total": INTEGER},
    ),
    "AdminBookFill.get": operation("查看批量补齐元数据进度", ADMIN, fields={"status": OBJECT}),
    "AdminBookFill.post": operation(
        "批量补齐书籍元数据",
        ADMIN,
        body=request_body(IDLIST, ("idlist",)),
        errors=("params.error", "params.error.idlist"),
    ),
    "AdminBookDelete.post": operation(
        "批量删除书籍",
        ADMIN,
        body=request_body(IDLIST, ("idlist",)),
        errors=("params.error", "params.error.idlist"),
    ),
    "AdminBookConvert.get": operation(
        "查看批量 Kindle 转 EPUB 进度",
        ADMIN,
        fields={"status": object_schema({**TASK_COUNTS["properties"], "running": BOOLEAN})},
        deprecated=True,
        description="当前应用通过站内通知报告批量转换结果。此状态查询用于兼容。",
    ),
    "AdminBookConvert.post": operation(
        "批量将 Kindle 转为 EPUB",
        ADMIN,
        body=request_body(IDLIST, required_body=True),
        errors=("params.error.idlist", "task.running"),
        description="idlist 为空时检查全库。",
    ),
    "AdminOPDSBrowse.post": operation(
        "浏览远程 OPDS 目录",
        ADMIN,
        body=request_body(
            {
                "url": {**STRING, "format": "uri"},
                "host": STRING,
                "port": STRING,
                "path": STRING,
            },
            required_body=True,
            description="优先使用完整 url，也可用 host、port、path。",
        ),
        fields={"items": array(OBJECT), "current_path": STRING},
        errors=("params.error", "error"),
    ),
    "AdminOPDSImport.post": operation(
        "从远程 OPDS 导入书籍",
        ADMIN,
        body=request_body(
            {
                "books": array(OPDS_BOOK),
                "delete_after": BOOLEAN,
                "opds_url": STRING,
            },
            ("books", "opds_url"),
        ),
        fields=OPDS_ASYNC,
        errors=("params.error", "error"),
    ),
    "AdminOPDSImportStatus.get": operation("查看 OPDS 导入进度", ADMIN, fields={"status": TASK_COUNTS}),
    "AdminOPDSImportFailedList.get": operation(
        "查看 OPDS 导入失败记录",
        ADMIN,
        fields={
            "items": array(
                object_schema(
                    {
                        "id": INTEGER,
                        "title": STRING,
                        "author": STRING,
                        "path": STRING,
                        "hash": STRING,
                        "status": STRING,
                        "error": {**STRING, "nullable": True},
                        "update_time": {**STRING, "nullable": True},
                    }
                )
            ),
            "count": INTEGER,
        },
        errors=("error",),
    ),
    "AdminOPDSImportRetry.post": operation(
        "重试一条 OPDS 导入记录",
        ADMIN,
        body=request_body({"id": INTEGER, "hash": STRING}, required_body=True, description="提供导入失败记录的 id 或 hash。"),
        fields=OPDS_ASYNC,
        errors=("params.error", "not.found", "no.link", "error"),
    ),
    "AdminOpdsSources.get": operation(
        "列出已保存的 OPDS 源", ADMIN, fields={"items": array(OPDS_SOURCE), "count": INTEGER}, errors=("error",)
    ),
    "AdminOpdsSources.post": operation(
        "保存 OPDS 源",
        ADMIN,
        body=request_body(OPDS_SOURCE_FIELDS, ("name", "url")),
        fields={"id": INTEGER},
        errors=("params.error", "params.name.exist", "params.url.invalid", "error"),
    ),
    "AdminOpdsSources.put": operation(
        "更新 OPDS 源",
        ADMIN,
        body=request_body({"id": INTEGER, **OPDS_SOURCE_FIELDS, "active": BOOLEAN}, ("id",)),
        errors=("params.error", "params.not_found", "params.name.exist", "params.url.invalid", "error"),
    ),
    "AdminOpdsSources.delete": operation(
        "删除 OPDS 源",
        ADMIN,
        body=request_body({"id": INTEGER}, ("id",)),
        errors=("params.error", "params.not_found", "error"),
    ),
    "AdminTrash.get": operation(
        "查看书库回收站",
        ADMIN,
        fields={
            "items": array(
                object_schema(
                    {
                        "id": INTEGER,
                        "title": STRING,
                        "authors": array(STRING),
                        "size": INTEGER,
                        "deleted_at": STRING,
                    }
                )
            ),
            "total": INTEGER,
            "total_size": INTEGER,
        },
    ),
    "AdminTrash.patch": operation(
        "从回收站恢复书籍",
        ADMIN,
        body=request_body(IDLIST, ("idlist",)),
        fields={"restored": array(INTEGER), "failures": array(OBJECT)},
        errors=("params.error", "params.error.idlist"),
    ),
    "AdminTrash.delete": operation(
        "永久删除回收站中的指定书籍",
        ADMIN,
        body=request_body({**IDLIST, "confirm": BOOLEAN}, ("idlist", "confirm")),
        fields={"deleted": array(INTEGER), "failures": array(OBJECT)},
        errors=("params.confirm", "params.error", "params.error.idlist"),
    ),
    "AdminTrashSize.get": operation("计算可清理的存储空间", ADMIN, fields={"sizes": OBJECT}),
    "AdminTrashClear.post": operation("清空回收站和上传目录", ADMIN, errors=("error",)),
    "AdminSystemLog.get": operation(
        "查看系统日志末尾",
        ADMIN,
        query={"lines": {**INTEGER, "default": 500, "maximum": 2000, "minimum": 1}},
        fields={"lines": array(STRING), "total": INTEGER, "file": STRING},
    ),
    "AdminSystemLogDownload.get": operation(
        "下载完整系统日志",
        ADMIN,
        responses={
            "200": media_response("下载 talebook.log。", ("text/plain",), STRING),
            "403": json_response(err=None, errors=("user.need_login", "permission.not_admin")),
            "404": {"description": "日志文件不存在。"},
        },
    ),
    "ScanList.get": operation(
        "分页列出扫描到的文件",
        ADMIN,
        query={**SORT_PAGE, "sort": {**STRING, "default": "create_time"}, "filter": {**STRING, "default": "all"}},
        fields={
            "items": array(SCAN_ITEM),
            "total": INTEGER,
            "summary": SCAN_SUMMARY,
            "scan_dir": DIR_PATH,
            "import_mode": IMPORT_MODE,
            "auto_watch_enabled": BOOLEAN,
            "watch_status": WATCH_STATUS,
        },
    ),
    "ScanRun.post": operation(
        "扫描配置的导入目录",
        ADMIN,
        fields={"total": INTEGER, "directory_check": IMPORT_DIR},
        errors=("empty", "params.error", "params.path"),
    ),
    "ScanStatus.get": operation(
        "查看导入目录扫描进度",
        ADMIN,
        fields=SCAN_PROGRESS,
        deprecated=True,
        description="任务进度使用 GET /api/admin/import/task，扫描记录与汇总使用 GET /api/admin/scan/list。",
    ),
    "ScanDelete.post": operation(
        "删除指定的扫描记录",
        ADMIN,
        body=request_body(HASHLIST, ("hashlist",)),
        fields={"count": INTEGER},
        errors=("params.error",),
    ),
    "ScanMark.post": operation(
        "确认扫描标记请求",
        ADMIN,
        deprecated=True,
        description="当前扫描流程直接使用 POST /api/admin/scan/run。此处理器只返回成功确认。",
        example={"err": "ok", "msg": "发送成功"},
    ),
    "ImportSettings.get": operation("查看文件导入设置", ADMIN, fields={"settings": IMPORT_SETTINGS}),
    "ImportSettings.post": operation(
        "保存文件导入设置",
        ADMIN,
        body=request_body(
            {
                "path": DIR_PATH,
                "scan_upload_path": DIR_PATH,
                "import_mode": IMPORT_MODE,
                "auto_watch_enabled": BOOLEAN,
                "import_auto_watch_enabled": BOOLEAN,
            }
        ),
        fields={"settings": IMPORT_SETTINGS, "directory_check": IMPORT_DIR},
        errors=("params.path", "params.path_not_writable", "file.permission"),
    ),
    "ImportDirectoryCheck.post": operation(
        "检查服务器上的导入目录",
        ADMIN,
        body=request_body({"path": DIR_PATH, "scan_upload_path": DIR_PATH}),
        fields={"directory": IMPORT_DIR},
        description="目录的检测结果与失败原因在 directory.status 和 directory.msg 中。",
    ),
    "ImportDirectoryList.get": operation(
        "浏览服务器上的允许导入目录",
        ADMIN,
        query={"path": DIR_PATH},
        fields={
            "path": DIR_PATH,
            "parent": STRING,
            "allowed_roots": array(STRING),
            "items": array(object_schema({"name": STRING, **DIR_FIELDS})),
        },
        errors=("params.path",),
    ),
    "ImportWatchStatus.get": operation(
        "查看自动监控导入状态",
        ADMIN,
        fields={"watch_status": WATCH_STATUS},
        deprecated=True,
        description="使用 GET /api/admin/import/settings 的 settings.watch_status 获取监控状态。",
    ),
    "ImportRun.post": operation(
        "导入扫描结果中的指定书籍",
        ADMIN,
        body=request_body({**HASHLIST, "delete_after": BOOLEAN, "import_mode": IMPORT_MODE}, ("hashlist",)),
        fields={"import_mode": IMPORT_MODE},
        errors=("empty", "params.error"),
    ),
    "ImportTask.get": operation("查看当前扫描或导入任务", ADMIN, fields={"task": SCAN_TASK}),
    "ImportTask.delete": operation("取消扫描或导入任务", ADMIN, fields={"task": SCAN_TASK}),
    "ImportStatus.get": operation(
        "查看最近的文件导入进度",
        ADMIN,
        fields=SCAN_PROGRESS,
        deprecated=True,
        description="任务进度使用 GET /api/admin/import/task，导入记录与汇总使用 GET /api/admin/scan/list。",
    ),
}
