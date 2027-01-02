#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
# fmt: off
# flake8: noqa

import os

from social_core.pipeline import DEFAULT_AUTH_PIPELINE

settings = {
    'installed'     : False,
    "autoreload"    : True,
    "xsrf_cookies"  : False,
    "static_host"   : "",
    "nuxt_env_path" : os.environ.get("TALEBOOK_NUXT_ENV_PATH", os.path.join(os.path.dirname(__file__), "../app/.env")),
    "html_path"     : os.path.join(os.path.dirname(__file__), "../app/dist"),
    "i18n_path"     : os.path.join(os.path.dirname(__file__), "i18n"),
    "static_path"   : os.path.join(os.path.dirname(__file__), "../app/dist"),
    "resource_path" : os.path.join(os.path.dirname(__file__), "resources"),
    "settings_path" : "/data/books/settings/",
    "progress_path" : "/data/books/progress/",
    "convert_path"  : "/data/books/convert/",
    "upload_path"   : "/data/books/upload/",
    "scan_upload_path"   : "/data/books/imports/",
    "import_mode"   : "copy",
    "import_auto_watch_enabled": False,
    "import_series_from_folder": False,
    "import_allowed_roots": ["/data/books/imports/"],
    "import_watch_interval_seconds": 30,
    "import_scan_batch_size": 500,
    "extract_path"  : "/data/books/extract/",
    "with_library"  : "/data/books/library/",
    "cookie_secret" : "cookie_secret",
    # Independent encryption key for plugin credentials. When empty, the runtime
    # accepts only a non-default cookie_secret as compatible key material.
    "PLUGIN_SECRET_KEY": "",
    "cookie_expire" : 7*86400,
    "login_url"     : "/login",
    "user_database" : 'sqlite:////data/books/calibre-webserver.db',
    "site_title"    : u"奇异书屋",
    "site_default_locale": "",
    "ssl_crt_file"  : "/data/books/ssl/ssl.crt",
    "ssl_key_file"  : "/data/books/ssl/ssl.key",

    "push_title": u"%(site_title)s：推送给您一本书《%(title)s》",
    "push_content": u"为您奉上一本《%(title)s》, 欢迎常来访问%(site_title)s！%(site_url)s",

    "convert_timeout" : 300,

    # https://analytics.google.com/
    "google_analytics_id" : "G-LLF01B5ZZ8",

    "opds_will_display"        : ["*"],
    "opds_wont_display"        : [],
    "opds_max_tags_shown"      : 10240,
    "opds_max_items"           : 50,
    "opds_max_ungrouped_items" : 100,
    # Public prefix for feed links behind a proxy. An empty value uses the app's base path.
    "opds_url_prefix"          : "",

    # 单账号单会话：开启后，同一账号新登录会使该账号其他已有会话立即失效
    "SECURITY_SINGLE_SESSION": False,
    # 会话指纹绑定：开启后，会话绑定当前客户端指纹；缺失、非法或与会话不匹配的会话将被拒绝
    "SECURITY_FINGERPRINT_BINDING": False,
    # 反爬风险评分与挑战模式（可选，默认关闭；模式 monitor 只记录，challenge 要求高风险请求完成人机验证）
    "SECURITY_CRAWL_ENABLED": False,
    "SECURITY_CRAWL_MODE": "monitor",
    "SECURITY_CRAWL_LEVEL": "standard",
    # 单 IP 60 秒窗口内的请求数阈值（达到即计 ip_high_frequency 信号）
    "SECURITY_CRAWL_IP_THRESHOLD": 120,
    # 追加的反爬豁免路径前缀（通过设置 API/配置文件配置；内置豁免清单见 webserver/services/crawl_risk.py）
    "SECURITY_CRAWL_EXEMPT_PATHS": [],

    "db_engine_args": {
        "echo": False,
        "connect_args": {
            "check_same_thread": False,
            "timeout": 30,
        },
        "pool_size": 10,
        "max_overflow": 20,
        "pool_recycle": 3600,
    },

    # 允许上传的最大文件大小。分片关闭时限制单文件（整体上传）；
    # 分片开启时限制分片合并后的总文件大小（单分片大小由 UPLOAD_CHUNK_SIZE 控制）
    "MAX_UPLOAD_SIZE": "100MB",
    "MAX_UPLOAD_BOOKS": 10,

    # 分片上传：允许的最大分片数量
    "MAX_CHUNK_COUNT": 4096,
    # 分片目录过期时间（秒），超过该时间未完成的分片上传会在后续请求中被自动清理
    "UPLOAD_CHUNK_TTL_SECONDS": 24 * 3600,

    # 分片上传功能开关，及前端触发分片的文件大小阈值、单个分片大小（均可在管理后台调整）
    "UPLOAD_CHUNK_ENABLED": True,
    "UPLOAD_CHUNK_THRESHOLD": "8MB",
    "UPLOAD_CHUNK_SIZE": "4MB",

    "CANDLE_READER_SERVER": "https://brs.talebook.org",
    "EPUB_VIEWER": "creader.html",
    "PDF_VIEWER": "/static/pdfjs/web/viewer.html?file=%(pdf_url)s",

    # 批注合并进 EPUB 派生版与管理员短留言配置（可在配置文件覆盖）
    "ANNOTATION_MERGE_ENABLED": True,
    "ANNOTATION_MERGE_UNLOCATED_THRESHOLD": 10,
    "ANNOTATION_MERGE_MAX_ANNOTATIONS": 2000,
    "BOTTLE_MESSAGE_MAX_LENGTH": 500,
    "BOTTLE_MAX_PER_WRITE": 100,

    "AUDIOBOOK_ENABLED": True,
    "AUDIOBOOK_PATH": "/data/books/audiobooks",
    "ALLOW_AUDIOBOOK_STUDIO": True,
    "AUDIOBOOK_OWNER_GENERATE": False,
    "AUDIOBOOK_WORKERS": 1,
    "AUDIOBOOK_MIN_FREE_GB": 5,
    "AUDIOBOOK_CACHE_DAYS": 30,
    "AUDIOBOOK_FAILED_TEMP_DAYS": 7,
    "AUDIOBOOK_LEASE_SECONDS": 30,
    "AUDIOBOOK_HEARTBEAT_SECONDS": 3,
    "AUDIOBOOK_CANCEL_TERM_SECONDS": 15,
    "AUDIOBOOK_CANCEL_KILL_SECONDS": 5,
    "AUDIOBOOK_MAINTENANCE_SECONDS": 3600,
    "AUDIOBOOK_BACKUP_RETENTION": 3,
    "AUDIOBOOK_RUNNER_ENABLED": True,
    "VOICEBOOK_COMMAND": "voicebook-tool",
    "AUDIOBOOK_PROGRESS_STALE_SECONDS": 15,
    "VOICEBOOK_EDGE_CONCURRENCY": 10,
    "VOICEBOOK_QWEN_CONCURRENCY": 2,
    # Empty means AUDIOBOOK_PATH/rate-limits/edge-budget.sqlite3, shared by every worker.
    "VOICEBOOK_EDGE_BUDGET_PATH": "",
    "VOICEBOOK_EDGE_MAX_CONCURRENCY": 10,
    "VOICEBOOK_EDGE_INTERVAL": 0,
    "VOICEBOOK_MAX_RETRIES": 2,
    "VOICEBOOK_RETRY_BACKOFF": 1,
    "VOICEBOOK_MAX_WAIT_SECONDS": 300,
    "VOICEBOOK_EDGE_COOLDOWN_SECONDS": 30,
    "VOICEBOOK_EDGE_REQUEST_LIMIT": 0,
    "VOICEBOOK_EDGE_WINDOW_SECONDS": 3600,
    "PODCAST_ENABLED": True,
    "PODCAST_IP_RETENTION_DAYS": 90,
    "PODCAST_TRUSTED_PROXIES": [],
    "PODCAST_RATE_LIMIT_REQUESTS": 120,
    "PODCAST_RATE_LIMIT_WINDOW_SECONDS": 60,
    "PODCAST_RATE_LIMIT_FREEZE_SECONDS": 300,

    "SOCIAL_AUTH_LOGIN_URL"          : '/',
    "SOCIAL_AUTH_LOGIN_REDIRECT_URL" : '/api/done/',
    "SOCIAL_AUTH_USER_MODEL"         : 'webserver.models.Reader',
    "SOCIAL_AUTH_PIPELINE": tuple(
        "webserver.social_routes.create_user_if_registration_allowed"
        if step == "social_core.pipeline.user.create_user" else step
        for step in DEFAULT_AUTH_PIPELINE
    ),
    "SOCIAL_AUTH_AUTHENTICATION_BACKENDS" : (
        'social_core.backends.qq.QQOAuth2',
        'social_core.backends.weibo.WeiboOAuth2',
        'social_core.backends.amazon.AmazonOAuth2',
        'social_core.backends.github.GithubOAuth2',
    ),

    # See: http://open.weibo.com/developers
    'SOCIAL_AUTH_WEIBO_KEY'            : '',
    'SOCIAL_AUTH_WEIBO_SECRET'         : '',

    # See: https://connect.qq.com/
    'SOCIAL_AUTH_QQ_KEY'               : '',
    'SOCIAL_AUTH_QQ_SECRET'            : '',

    # See: https://github.com/settings/applications/new
    'SOCIAL_AUTH_GITHUB_KEY'           : '',
    'SOCIAL_AUTH_GITHUB_SECRET'        : '',

    # See: http://service.mail.qq.com/cgi-bin/help?subtype=1&&no=1001256&&id=28
    'smtp_server'       : "smtp.talebook.org",
    'smtp_encryption'   : "TLS",
    'smtp_username'     : "sender@talebook.org",
    'smtp_password'     : "password",
    'auto_fill_meta'    : False,
    'auto_fill_keep_cover': True,
    'META_SELECTED_SOURCES': ["douban_v2", "baidu", "google", "amazon", "xinhua", "booksource"],
    'ai_api_url'        : "https://api.openai.com/v1/chat/completions",
    'ai_api_key'        : "",
    'ai_model'          : "gpt-3.5-turbo",
    'ai_use_thinking'   : False,
    # 站内 AI 对话助手总开关（默认关闭）；模型凭据沿用上方 ai_* 兼容接口配置。
    'ai_assistant_enabled': False,
    'ai_assistant_max_tool_calls': 6,
    'ai_assistant_max_steps': 4,
    'ai_assistant_context_turns': 6,
    'BOOKSOURCE_METADATA_TOP_K': 10,
    'BOOKSOURCE_METADATA_WORKERS': 6,
    'BOOKSOURCE_METADATA_TOKEN_TTL': 3600,

    'avatar_service'    : "https://cravatar.cn",

    'BOOK_NAMES_FORMAT': 'en',
    'DOWNLOAD_FILENAME_FORMAT': 'id-title',
    'BOOK_NAV'          : '''经管=经济学/管理/经济/金融/商业/投资/营销/理财/创业/广告/股票/企业史/策划
文学=小说/外国文学/文学/随笔/中国文学/经典/散文/日本文学/村上春树/童话/诗歌/王小波/杂文/张爱玲/儿童文学/余华/古典文学/名著/钱钟书/当代文学/鲁迅/外国名著/诗词/茨威格/杜拉斯/米兰·昆德拉/港台
流行=漫画/绘本/推理/青春/言情/科幻/韩寒/武侠/悬疑/耽美/亦舒/东野圭吾/日本漫画/奇幻/安妮宝贝/三毛/郭敬明/网络小说/穿越/金庸/几米/轻小说/推理小说/阿加莎·克里斯蒂/张小娴/幾米/魔幻/青春文学/高木直子/J.K.罗琳/沧月/落落/张悦然/古龙/科幻小说/蔡康永
文化=历史/心理学/哲学/传记/文化/社会学/设计/艺术/政治/社会/建筑/宗教/电影/数学/政治学/回忆录/思想/国学/中国历史/音乐/人文/戏剧/人物传记/绘画/艺术史/佛教/军事/西方哲学/二战/自由主义/近代史/考古/美术
生活=爱情/旅行/生活/励志/成长/摄影/心理/女性/职场/美食/游记/教育/灵修/情感/健康/手工/养生/两性/家居/人际关系/自助游
科技=科普/互联网/编程/科学/交互设计/用户体验/算法/web/科技/UE/UCD/通信/交互/神经网络/程序
''',

    'INVITE_MODE'   : False,
    'INVITE_CODE'   : 'love',
    'INVITE_MESSAGE': u'''本站为私人图书馆，需输入密码才可进行访问''',

    'ALLOW_GUEST_READ' : True,
    'ENABLE_SHARE_LINK' : True,
    'ALLOW_GUEST_PUSH' : False,
    'ALLOW_GUEST_DOWNLOAD' : True,
    'ALLOW_GUEST_UPLOAD' : False,
    'ALLOW_REGISTER' : False,
    'DEFAULT_USER_PERMISSION' : '',
    # 公开演示站可开启单账号只读模式；账号需由部署者预先创建。
    'REVIEW_REQUIRES_APPROVAL' : False,
    'DEMO_MODE' : False,
    'DEMO_USERNAME' : 'demo',
    'ALLOW_FEEDBACK' : True,
    'OPDS_ENABLED' : True,
    'ENABLE_WEBDAV_SERVICE' : True,
    'ENABLE_KOREADER_SERVICE' : True,
    'WEBDAV_SYNC_FOLDER' : False,
    'WEBDAV_SYNC_FOLDER_NAME' : 'reader',
    'WEBDAV_SYNC_ROOT' : '/data',
    'FEEDBACK_URL' : 'https://github.com/talebook/talebook/issues',
    'HEADER': '欢迎访问！如果你喜欢此项目，请前往 Github <a target="_blank" href="https://github.com/talebook/talebook"> 给 talebook 点击一个Star！</a>',
    'FOOTER': '本站基于Calibre构建，感谢开源界的力量。所有资源搜集于互联网，如有侵权请邮件联系。',
    'FOOTER_EXTRA_HTML': '',
    'SIDEBAR_EXTRA_HTML': '<img class="ma-auto footer-logo" style="max-width: 130px; height: auto;" src="/logo/link.png">',
    'SHOW_SIDEBAR_SYS': True,
    'SHOW_NETWORK_LIBRARY': True,

    # 首页设置
    'MAIN_PAGE_REQUIRE_LOGIN': False,
    'MAIN_PAGE_RANDOM_COUNT': 12,
    'MAIN_PAGE_RECENT_COUNT': 12,
    'DEFAULT_PAGE_SIZE': 60,

    # AI 模块总开关。关闭时不提供 MCP 工具入口与令牌管理接口，前端隐藏相关入口。
    'AI_ENABLED': False,

    # 网络书库 / 书源配置
    'BOOKSOURCE_CLEAN_ENABLED': True,        # 保存正文时是否去广告
    'BOOKSOURCE_HTTP_TIMEOUT': 20,           # 单次请求超时(秒)
    'BOOKSOURCE_MAX_TOC_PAGES': 1000,        # 目录翻页上限（select 分页站点每页仅 20 章，长篇书目录分页可达数百页）
    'BOOKSOURCE_MAX_CONTENT_PAGES': 20,      # 单章正文翻页上限
    'BOOKSOURCE_MAX_WORKERS': 20,            # 非 Legado 书源搜索并发回退值；Legado 由插件全局配置控制
    'BOOKSOURCE_SEARCH_TIMEOUT': 15,         # 单书源搜索超时(秒)
    'BOOKSOURCE_MAX_SAVE_CHAPTERS': 5000,    # 保存到本地时的最大章节数
    'BOOKSOURCE_RESUME_PENDING_CHECK_ON_START': True,  # 启动时重排"已启用但上次体检未通过"的书源，让失效源被禁用
    'BOOKSOURCE_AD_PATTERNS': [              # 全局去广告黑名单(正则，命中整行删除)
        r'(?i)请记住本站',
        r'(?i)请记住域名',
        r'(?i)最快更新',
        r'(?i)手机(版)?阅读',
        r'(?i)笔趣阁',
        r'(?i)天才一秒记住',
        r'(?i)章节错误.*举报',
        r'(?i)\(本章未完',
        r'(?i)https?://[\w./-]+',
    ],

    # 人机验证配置
    'CAPTCHA_PROVIDER': '',  # 验证提供商，可选值: 'image', 'geetest', 'turnstile' 或空字符串表示不启用
    'CAPTCHA_ENABLE_FOR_REGISTER': False,  # 注册界面启用认证
    'CAPTCHA_ENABLE_FOR_LOGIN': False,     # 登录页面启用认证
    'CAPTCHA_ENABLE_FOR_WELCOME': False,   # 私人图书馆界面启用认证
    'CAPTCHA_ENABLE_FOR_RESET': False,     # 重置密码页面启用认证
    'CAPTCHA_ENABLE_FOR_DOWNLOAD': False,  # 下载书籍启用认证
    'CAPTCHA_ENABLE_FOR_READ': False,      # 在线阅读启用认证
    'TURNSTILE_SITE_KEY': '',             # Cloudflare Turnstile 公钥
    'TURNSTILE_SECRET_KEY': '',           # Cloudflare Turnstile 私钥
    'GEETEST_CAPTCHA_ID': '',              # 极验 Captcha ID (公钥)
    'GEETEST_CAPTCHA_KEY': '',             # 极验 Captcha Key (私钥)

    # 主题系统配置
    'themes_path': '/data/books/themes/',
    'ACTIVE_THEME': '',
    'THEME_STORE_INDEX_URL': 'https://cdn.jsdelivr.net/gh/talebook/store@main/index.json',

    'FRIENDS': [
        { "text": u"鸠摩搜索", "href": "https://www.jiumodiary.com/" },
        { "text": u"追更神器", "href": "https://github.com/hectorqin/reader" },
        { "text": u"苦瓜书盘", "href": "https://www.kgbook.com" },
        { "text": u"爱悦读", "href": "https://www.iyd.wang/" },
        { "text": u"moe漫画", "href": "https://mox.moe/" },
        { "text": u"雅书",   "href": "https://yabook.blog/" },
    ],
    'SOCIALS': [
    ],
    'DEVICES': [
    ],

    'SIGNUP_MAIL_TITLE': u'欢迎注册奇异书屋',
    'SIGNUP_MAIL_CONTENT': u'''
Hi, %(username)s！
欢迎注册%(site_title)s，这里虽然是个小小的图书馆，但是希望你找到所爱。

点击链接激活你的账号: %(active_link)s
''',

    'RESET_MAIL_TITLE': u'奇异书屋密码重置',
    'RESET_MAIL_CONTENT': u'''
Hi, %(username)s！

你刚刚在网站上提交了密码重置，请妥善保存你的新密码: %(password)s
''',

}
