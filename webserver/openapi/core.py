"""Account, metadata, CAPTCHA and instance maintenance contracts."""

from .schema import (
    ADMIN,
    BOOK_LIST,
    BOOLEAN,
    INTEGER,
    INTERNAL,
    LOGIN,
    OBJECT,
    PAGING,
    PUBLIC,
    STRING,
    array,
    enum,
    form,
    json_response,
    object_schema,
    operation,
    request_body,
)


CAPTCHA_FIELDS = {
    "captcha_code": {**STRING, "description": "图片验证码答案。"},
    "turnstile_token": {**STRING, "description": "Turnstile 验证令牌。"},
    "lot_number": STRING,
    "captcha_output": STRING,
    "pass_token": STRING,
    "gen_time": STRING,
}
CAPTCHA_NOTE = "启用人机验证时，提交当前配置的提供商所需字段。"
USERNAME = {**STRING, "example": "reader"}
PASSWORD = {**STRING, "format": "password", "writeOnly": True, "example": "example-password"}
EMAIL = {**STRING, "format": "email", "example": "reader@example.invalid"}
DEVICE = object_schema({"name": STRING, "type": STRING, "ip": STRING, "port": INTEGER, "schema": STRING, "mailbox": EMAIL})
REDIRECT = {"302": {"description": "跳转到结果页面。", "headers": {"Location": {"schema": STRING}}}}
ACTIVE = {**REDIRECT, "403": {"description": "激活码或账号无效。"}}
ORIGIN_HEADERS = {"Origin": STRING, "Sec-Fetch-Site": STRING}

OPERATIONS = {
    "Welcome.get": operation(
        "查询站点访问码状态",
        PUBLIC,
        fields={"welcome": STRING},
        errors=("free",),
        description="启用访问码且尚未验证时返回欢迎语。无需验证或已有授权时 err 为 free。",
    ),
    "Welcome.post": operation(
        "验证站点访问码",
        PUBLIC,
        body=form({"invite_code": STRING, **CAPTCHA_FIELDS}, ("invite_code",)),
        description=CAPTCHA_NOTE,
        errors=("captcha.invalid", "params.invalid"),
    ),
    "UserInfo.get": operation(
        "获取当前用户和站点信息",
        PUBLIC,
        query={"detail": {**STRING, "description": "非空时返回详细用户信息，sys 为空。", "example": "1"}},
        fields={
            "cdn": STRING,
            "sys": object_schema(
                {"title": STRING, "version": STRING, "books": INTEGER, "demo_mode": BOOLEAN, "allow": OBJECT, "upload": OBJECT}
            ),
            "user": object_schema(
                {
                    "is_login": BOOLEAN,
                    "is_admin": BOOLEAN,
                    "username": USERNAME,
                    "nickname": STRING,
                    "email": EMAIL,
                    "extra": OBJECT,
                }
            ),
        },
        errors=("not_installed",),
        example={
            "err": "ok",
            "msg": "",
            "cdn": "",
            "sys": {"title": "Talebook"},
            "user": {"is_login": False, "is_admin": False},
        },
    ),
    "UserMessages.get": operation(
        "列出未读站内通知",
        PUBLIC,
        fields={
            "messages": array(
                object_schema({"id": INTEGER, "title": STRING, "status": STRING, "create_time": STRING, "data": OBJECT})
            )
        },
        description="浏览者有登录身份时返回自己的未读通知。",
    ),
    "UserMessages.post": operation(
        "将指定站内通知标为已读",
        LOGIN,
        body=request_body({"id": INTEGER}, ("id",)),
        errors=("params.invalid", "params.not_found"),
    ),
    "SignIn.post": operation(
        "登录并设置会话 Cookie",
        PUBLIC,
        body=form({"username": USERNAME, "password": PASSWORD, **CAPTCHA_FIELDS}, ("username", "password")),
        errors=("captcha.invalid", "params.invalid", "params.no_user", "permission", "demo.account_only"),
        description=CAPTCHA_NOTE,
    ),
    "SignUp.post": operation(
        "注册账号并发送激活邮件",
        PUBLIC,
        body=form(
            {
                "username": {**USERNAME, "minLength": 2, "maxLength": 20},
                "password": {**PASSWORD, "minLength": 8, "maxLength": 20},
                "nickname": STRING,
                "email": EMAIL,
                **CAPTCHA_FIELDS,
            },
            ("username", "password", "nickname", "email"),
        ),
        errors=(
            "register.disabled",
            "captcha.invalid",
            "params.email.invalid",
            "params.username.invalid",
            "params.password.invalid",
            "params.username.exist",
            "params.email.exist",
            "db.error",
        ),
        description=CAPTCHA_NOTE,
    ),
    "SignOut.get": operation("退出登录并清除登录 Cookie", LOGIN),
    "UserUpdate.post": operation(
        "更新个人资料或密码",
        LOGIN,
        body=request_body(
            {"nickname": STRING, "kindle_email": EMAIL, "password0": PASSWORD, "password1": PASSWORD, "password2": PASSWORD}
        ),
        errors=(
            "params.nickname.invald",
            "params.password.error",
            "params.password.invalid",
            "params.email.invalid",
            "db.error",
        ),
        description="修改密码时提供旧密码及两次一致的新密码。",
    ),
    "UserReset.post": operation(
        "使用用户名和邮箱重置密码",
        PUBLIC,
        body=form({"username": USERNAME, "email": EMAIL, **CAPTCHA_FIELDS}, ("username", "email")),
        errors=("captcha.invalid", "params.invalid", "params.no_user", "db.error"),
        description=CAPTCHA_NOTE,
    ),
    "UserDevices.get": operation(
        "列出个人和实例默认推送设备",
        LOGIN,
        fields={
            "devices": array(DEVICE),
            "device_types": array(object_schema({"text": STRING, "value": STRING, "default_port": INTEGER})),
        },
    ),
    "UserDevices.post": operation(
        "替换当前账号的推送设备",
        LOGIN,
        body=request_body({"devices": array(DEVICE)}),
        errors=("db.error", "params.invalid"),
        description="省略 devices 或传入空数组会清空个人设备。",
    ),
    "UserSendActive.get": operation("重新发送账号激活邮件", LOGIN),
    "UserSendActive.post": operation("重新发送账号激活邮件", LOGIN),
    "UserActive.get": operation("通过邮件链接激活账号", PUBLIC, responses=ACTIVE),
    "UserActive.post": operation("提交邮件激活码以激活账号", PUBLIC, responses=ACTIVE),
    "Done.get": operation(
        "完成第三方登录并跳转", PUBLIC, responses={**REDIRECT, "403": {"description": "当前登录身份无权登录。"}}
    ),
    "AuthorAliases.get": operation(
        "查看作者主名称和别名",
        PUBLIC,
        fields={
            "author": object_schema(
                {
                    "canonical": STRING,
                    "aliases": array(STRING),
                    "names": array(STRING),
                    "book_count": INTEGER,
                    "can_edit": BOOLEAN,
                }
            )
        },
    ),
    "AuthorAliases.post": operation(
        "更新作者别名或合并作者",
        ADMIN,
        body=request_body({"canonical": STRING, "aliases": array(STRING), "merge": BOOLEAN}),
        fields={"author": OBJECT, "merge": object_schema({"updated": INTEGER, "failed": array(INTEGER)})},
        description="同时要求编辑权限。merge 为 true 时更新受影响书籍的作者信息。",
        errors=("author.alias.conflict", "params.aliases.invalid", "permission"),
    ),
    "MetaList.get": operation(
        "查询作者、出版社、标签等分类项",
        PUBLIC,
        query={"q": STRING, "page": {**INTEGER, "minimum": 1}, "page_size": {**INTEGER, "minimum": 1}},
        fields={
            "meta": STRING,
            "title": STRING,
            "items": array(object_schema({"name": STRING, "count": INTEGER})),
            "total": INTEGER,
            "unfiltered_total": INTEGER,
            "page": INTEGER,
            "page_size": INTEGER,
            "pages": INTEGER,
            "paginated": BOOLEAN,
        },
        errors=("params.pagination.invalid",),
    ),
    "MetaBooks.get": operation(
        "列出指定分类项下的书籍",
        PUBLIC,
        query=PAGING,
        fields={**BOOK_LIST, "canonical_author": STRING, "author_aliases": array(STRING)},
    ),
    "AuthorBooksUpdate.post": operation(
        "请求更新该作者名下的书籍",
        PUBLIC,
        responses={**REDIRECT, "500": {"description": "旧处理器所用的书籍更新方法已移除。"}},
        deprecated=True,
        description="这是遗留的分类更新入口。管理员可以按书籍 ID 使用 POST /api/admin/book/fill 补齐元数据。",
    ),
    "PubBooksUpdate.post": operation(
        "请求更新该出版社名下的书籍",
        PUBLIC,
        responses={**REDIRECT, "500": {"description": "旧处理器所用的书籍更新方法已移除。"}},
        deprecated=True,
        description="这是遗留的分类更新入口。管理员可以按书籍 ID 使用 POST /api/admin/book/fill 补齐元数据。",
    ),
    "CaptchaConfigHandler.get": operation(
        "查询验证提供商及启用场景",
        PUBLIC,
        fields={
            "config": OBJECT,
            "scenes": object_schema({k: BOOLEAN for k in ("register", "login", "welcome", "reset", "download", "read")}),
        },
    ),
    "CaptchaImageHandler.get": operation(
        "生成图片验证码",
        PUBLIC,
        fields={"captcha_id": STRING, "image": {**STRING, "description": "验证码图片的 data URL。"}},
        description="响应同时设置用于校验答案的短期 Cookie。",
    ),
    "CaptchaVerifyHandler.post": operation(
        "校验验证码并签发读书或下载授权",
        PUBLIC,
        body=form(
            {
                "provider": enum("image", "turnstile", "geetest"),
                "scene": enum("download", "read"),
                "book_id": INTEGER,
                **CAPTCHA_FIELDS,
            },
            ("provider",),
        ),
        description="指定场景时须提供 book_id。图片验证码可省略场景进行预验证。",
        errors=("captcha.invalid", "not_found", "params.invalid"),
    ),
    "ThemeListHandler.get": operation(
        "列出内置主题",
        PUBLIC,
        fields={"themes": array(object_schema({"name": STRING, "label": STRING, "active": BOOLEAN, "components": OBJECT}))},
    ),
    "ThemeActiveHandler.get": operation("获取当前启用的主题", PUBLIC, fields={"theme": {**OBJECT, "nullable": True}}),
    "ThemeActivateHandler.post": operation(
        "启用主题或恢复默认主题",
        ADMIN,
        body=request_body({"name": STRING}),
        fields={"theme": OBJECT},
        description="name 为空时恢复默认主题。",
        errors=("params.invalid", "not_found", "file.permission"),
    ),
    "AdminUpgrade.get": operation(
        "获取应用升级执行器状态",
        ADMIN,
        fields={"status": object_schema({"phase": STRING, "disabled": STRING})},
        description="状态字段由宿主升级执行器返回，取决于安装模式与平台。",
    ),
    "AdminUpgrade.post": operation(
        "检查、安装、激活或清理应用版本",
        ADMIN,
        headers={**ORIGIN_HEADERS, "X-Talebook-Upgrade": enum("1")},
        required_headers=("X-Talebook-Upgrade",),
        body=request_body(
            {
                "action": enum("check", "install", "activate", "delete", "delete_backup", "retention"),
                "release": STRING,
                "keep": INTEGER,
            },
            ("action",),
        ),
        fields={"status": OBJECT},
        errors=("origin", "params"),
        description="要求同源 JSON。retention 使用 keep，版本操作使用 release。",
    ),
    "UpgradeHealth.get": operation(
        "查询应用升级内部就绪状态",
        INTERNAL,
        responses={
            "200": json_response({"version": STRING, "supported": BOOLEAN, "busy": BOOLEAN}, msg=False),
            "404": {"description": "非本机或转发请求。"},
        },
    ),
    "KOSyncProxy.post": operation(
        "转发 KOSync 认证和进度请求",
        LOGIN,
        headers={**ORIGIN_HEADERS, "X-Talebook-KOSync": enum("1")},
        required_headers=("X-Talebook-KOSync",),
        body=request_body(
            {
                "serverUrl": {**STRING, "format": "uri", "example": "https://sync.example.invalid"},
                "method": enum("GET", "POST", "PUT"),
                "endpoint": {**STRING, "example": "/users/auth"},
                "headers": OBJECT,
                "body": OBJECT,
            },
            ("serverUrl", "method", "endpoint"),
        ),
        fields={"status": INTEGER, "data": OBJECT},
        msg=False,
        errors=("kosync.origin", "kosync.params", "kosync.busy", "kosync.upstream"),
        description="要求同源 JSON。上游响应内容依 KOSync 动作而定。",
    ),
}
