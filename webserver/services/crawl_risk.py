"""反爬风险评分（P3 MVP）：基于 User-Agent、单 IP 请求频率和批量枚举检测。

检测信号：
- 自动化/可疑 User-Agent；
- 单 IP 异常高频访问（滑动窗口计数）；
- 批量书籍/文件枚举访问（同一请求中多个 id/book/file 类参数）。

豁免路径（登录/注册/重置、验证码、静态资源、健康检查、管理后台/管理 API、
OPDS/WebDAV/KOReader 等合法自动化客户端路径）完全不计入评分。
"""

import time
from collections import defaultdict, deque

# 各风险等级的触发阈值（风险分达到阈值后按模式处置）。
SECURITY_CRAWL_LEVEL_THRESHOLDS = {
    "standard": 3,
    "strict": 5,
}

SUSPICIOUS_UA_PATTERNS = (
    "python-requests",
    "python-urllib",
    "curl/",
    "wget",
    "httpx",
    "Go-http-client",
    "okhttp",
    "okhttp/",
    "libwww",
    "Scrapy",
    "Mechanize",
    "Ahrefs",
    "Semrush",
)

# 这些参数在同一次请求中出现多次/多个不同值时视为批量枚举访问。
ENUMERATION_PARAMS = ("id", "ids", "book", "file", "path", "md5")

EXEMPT_EXACT_PATHS = frozenset(
    {
        "/",
        "/status.json",
        "/favicon.ico",
        "/robots.txt",
    }
)
EXEMPT_PATH_PREFIXES = (
    "/static/",
    "/api/admin/",
    "/api/captcha/",
    "/opds",
    "/webdav",
    "/api/koreader",
    "/api/kosync",
)
LOGIN_PATHS = frozenset(
    {
        "/api/user/sign_in",
        "/api/user/sign_up",
        "/api/user/reset",
    }
)

# 单 IP 滑动窗口：窗口内请求数达到该值即判定为异常高频。
IP_WINDOW_SECONDS = 60
IP_FREQUENCY_THRESHOLD = 30

_ip_request_times = defaultdict(deque)


def is_suspicious_user_agent(ua):
    """判断 User-Agent 是否命中已知的自动化抓取特征。"""
    if not ua:
        return False
    lowered = ua.lower()
    return any(pattern in lowered for pattern in SUSPICIOUS_UA_PATTERNS)


def is_exempt_path(path):
    """判断请求路径是否在豁免清单内。"""
    path = (path or "").split("?", 1)[0]
    if path in EXEMPT_EXACT_PATHS or path in LOGIN_PATHS:
        return True
    return path.startswith(EXEMPT_PATH_PREFIXES)


def note_ip_request(ip):
    """记录一次来自该 IP 的请求（用于频率统计）。"""
    if not ip:
        return
    now = time.time()
    window = _ip_request_times[ip]
    window.append(now)
    while window and now - window[0] > IP_WINDOW_SECONDS:
        window.popleft()


def ip_request_count(ip, window=IP_WINDOW_SECONDS):
    """返回窗口内来自该 IP 的请求数。"""
    if not ip:
        return 0
    now = time.time()
    times = _ip_request_times.get(ip)
    if not times:
        return 0
    while times and now - times[0] > window:
        times.popleft()
    return len(times)


def _collect_param_values(request, param_names):
    values = {}
    for source in ("arguments", "query_arguments", "body_arguments"):
        source_args = getattr(request, source, None) or {}
        for name in param_names:
            if name in source_args:
                values.setdefault(name, []).extend(source_args[name])
    return values


def is_bulk_enumeration(request):
    """判断请求是否在枚举多个 id/book/file 类参数。"""
    params = _collect_param_values(request, ENUMERATION_PARAMS)
    for name, values in params.items():
        if len(values) > 1:
            return True
    return False


def score_request(request):
    """根据请求信号计算反爬风险分。"""
    score = 0
    ua = request.headers.get("User-Agent") if request.headers else None
    if is_suspicious_user_agent(ua):
        score += 3
    if is_bulk_enumeration(request):
        score += 3
    if ip_request_count(request.remote_ip) >= IP_FREQUENCY_THRESHOLD:
        score += 3
    return score


def evaluate_request(request):
    """评估单个请求：豁免、风险分与信号。

    返回 {"exempt": bool, "score": int, "signals": [str]}。
    """
    path = (request.uri or "").split("?", 1)[0]
    if is_exempt_path(path):
        return {"exempt": True, "score": 0, "signals": []}
    note_ip_request(request.remote_ip)
    signals = []
    ua = request.headers.get("User-Agent") if request.headers else None
    if is_suspicious_user_agent(ua):
        signals.append("suspicious_user_agent")
    if is_bulk_enumeration(request):
        signals.append("bulk_enumeration")
    if ip_request_count(request.remote_ip) >= IP_FREQUENCY_THRESHOLD:
        signals.append("ip_high_frequency")
    score = score_request(request)
    return {"exempt": False, "score": score, "signals": signals}


def threshold_for_level(level):
    """返回该风险等级的触发阈值。"""
    return SECURITY_CRAWL_LEVEL_THRESHOLDS.get(level, SECURITY_CRAWL_LEVEL_THRESHOLDS["standard"])


def get_crawl_config():
    """读取反爬配置（开关、模式、等级）。"""
    from webserver import loader

    conf = loader.get_settings()
    return {
        "enabled": bool(conf.get("SECURITY_CRAWL_ENABLED", False)),
        "mode": conf.get("SECURITY_CRAWL_MODE", "monitor"),
        "level": conf.get("SECURITY_CRAWL_LEVEL", "standard"),
    }


def is_high_risk(request, config=None):
    """判断请求是否达到挑战模式的触发阈值（仅当总开关开启时）。"""
    config = config or get_crawl_config()
    if not config.get("enabled", False):
        return False
    result = evaluate_request(request)
    if result["exempt"]:
        return False
    return result["score"] >= threshold_for_level(config.get("level", "standard"))
