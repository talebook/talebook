"""反爬风险评分（P3）：基于 User-Agent、单 IP 请求频率和批量枚举检测。

检测信号：
- 自动化/可疑 User-Agent；
- 单 IP 异常高频访问（滑动窗口计数）；
- 批量书籍/文件枚举访问（同一请求中多个 id/book/file 类参数）。

豁免路径（静态资源、登录/注册/重置、验证码、健康检查、管理后台/管理 API、
OPDS/WebDAV/KOReader 等合法自动化客户端路径、封面/缩略图与站点资源）完全不计入评分。
豁免清单内置常用路径前缀，并可通过设置 SECURITY_CRAWL_EXEMPT_PATHS 追加。
"""

import hashlib
import time
from collections import defaultdict, deque

# 各风险等级的触发阈值（风险分达到阈值后按模式处置）。
SECURITY_CRAWL_LEVEL_THRESHOLDS = {
    "standard": 3,
    "strict": 5,
}

# 已知的自动化/爬虫 User-Agent 特征（全部小写，用于不区分大小写的匹配）。
SUSPICIOUS_UA_PATTERNS = tuple(
    pattern.lower()
    for pattern in (
        "python-requests",
        "python-urllib",
        "python-urllib3",
        "curl/",
        "wget",
        "httpx",
        "Go-http-client",
        "okhttp",
        "libwww",
        "Scrapy",
        "Mechanize",
        "Ahrefs",
        "Semrush",
        "masscan",
        "zgrab",
    )
)

# 这些参数在同一次请求中出现多次/多个不同值时视为批量枚举访问。
ENUMERATION_PARAMS = ("id", "ids", "book", "file", "path", "md5")

# 精确匹配的豁免路径（不含查询参数）。
EXEMPT_EXACT_PATHS = frozenset(
    {
        "/",
        "/status.json",
        "/favicon.ico",
        "/robots.txt",
    }
)

# 前缀匹配的内置豁免路径（与 webserver 实际路由保持一致）。
DEFAULT_EXEMPT_PATH_PREFIXES = (
    "/static/",
    "/api/admin/",
    "/api/captcha/",
    "/opds",
    "/books/",  # WebDAV / KOReader 实际注册路由
    "/get/",  # 封面、缩略图、进度图片等
    "/logo/",  # 站点 LOGO
    "/api/koreader",
    "/api/kosync",
    "/api/welcome",
    "/api/active/",
    "/api/user/sign_in",
    "/api/user/sign_up",
    "/api/user/reset",
    "/api/user/messages",  # 默认布局 10 秒后台轮询
    "/api/user/info",  # 页面启动与登录状态刷新
    "/auth/",  # 社交登录入口与回调
)
# 兼容旧代码引用
EXEMPT_PATH_PREFIXES = DEFAULT_EXEMPT_PATH_PREFIXES

LOGIN_PATHS = frozenset(
    {
        "/api/user/sign_in",
        "/api/user/sign_up",
        "/api/user/reset",
    }
)

# 单 IP 滑动窗口：窗口内请求数达到该值即判定为异常高频。
# 注意：NAT 共享出口 IP 时阈值会被多个用户/标签页共享，可通过 SECURITY_CRAWL_IP_THRESHOLD 调整。
IP_WINDOW_SECONDS = 60
DEFAULT_IP_FREQUENCY_THRESHOLD = 120
IP_FREQUENCY_THRESHOLD = DEFAULT_IP_FREQUENCY_THRESHOLD

# IP 计数表上限，避免来源 IP 被大量伪造时内存无界增长。
IP_COUNTER_MAX_ENTRIES = 10000

# challenge 模式验证通过后的短时放行时长（秒）。
CRAWL_ALLOWANCE_TTL = 300

_ip_request_times = defaultdict(deque)
_ip_request_counter = 0
_risk_metrics = defaultdict(int)


def configured_exempt_prefixes():
    """返回生效的豁免路径前缀（内置清单 + 管理员追加配置）。"""
    from webserver import loader

    conf = loader.get_settings()
    configured = conf.get("SECURITY_CRAWL_EXEMPT_PATHS") or []
    extra = []
    if isinstance(configured, (list, tuple)):
        for item in configured:
            if isinstance(item, str) and item.strip():
                extra.append(item.strip())
    return tuple(DEFAULT_EXEMPT_PATH_PREFIXES) + tuple(extra)


def exempt_paths_snapshot():
    """返回当前生效的完整豁免清单（可审计：用于文档/排查）。"""
    return {
        "exact": sorted(EXEMPT_EXACT_PATHS | LOGIN_PATHS),
        "prefixes": list(configured_exempt_prefixes()),
    }


def is_suspicious_user_agent(ua):
    """判断 User-Agent 是否命中已知的自动化抓取特征（不区分大小写）。"""
    if not ua:
        return False
    lowered = ua.lower()
    return any(pattern in lowered for pattern in SUSPICIOUS_UA_PATTERNS)


def is_exempt_path(path):
    """判断请求路径是否在豁免清单内。"""
    path = (path or "").split("?", 1)[0]
    if path in EXEMPT_EXACT_PATHS or path in LOGIN_PATHS:
        return True
    return path.startswith(configured_exempt_prefixes())


def note_ip_request(ip):
    """记录一次来自该 IP 的请求（用于频率统计），并淘汰过期/超量的 key。"""
    global _ip_request_counter
    if not ip:
        return
    now = time.time()
    _ip_request_counter += 1
    if _ip_request_counter % 500 == 0:
        cutoff = now - IP_WINDOW_SECONDS * 2
        stale = [key for key, window in _ip_request_times.items() if not window or window[-1] < cutoff]
        for key in stale:
            del _ip_request_times[key]
    if len(_ip_request_times) > IP_COUNTER_MAX_ENTRIES:
        overflow = len(_ip_request_times) - IP_COUNTER_MAX_ENTRIES + IP_COUNTER_MAX_ENTRIES // 10
        for key in list(_ip_request_times.keys())[:overflow]:
            _ip_request_times.pop(key, None)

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
    """判断请求是否在枚举多个 id/book/file 参数。"""
    params = _collect_param_values(request, ENUMERATION_PARAMS)
    for name, values in params.items():
        if len(values) > 1:
            return True
    return False


def _ip_threshold(config=None):
    if config and config.get("ip_threshold"):
        return int(config["ip_threshold"])
    try:
        value = int((config or get_crawl_config()).get("ip_threshold") or DEFAULT_IP_FREQUENCY_THRESHOLD)
    except (TypeError, ValueError):
        value = DEFAULT_IP_FREQUENCY_THRESHOLD
    return max(1, value)


def score_request(request, ip_threshold=None):
    """根据请求信号计算反爬风险分。"""
    score = 0
    ua = request.headers.get("User-Agent") if request.headers else None
    if is_suspicious_user_agent(ua):
        score += 3
    if is_bulk_enumeration(request):
        score += 3
    threshold = ip_threshold if ip_threshold is not None else _ip_threshold()
    if ip_request_count(request.remote_ip) >= threshold:
        score += 3
    return score


def evaluate_request(request, config=None):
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
    if ip_request_count(request.remote_ip) >= _ip_threshold(config):
        signals.append("ip_high_frequency")
    score = 0
    for signal in signals:
        _risk_metrics[signal] += 1
        score += 3
    _risk_metrics["evaluated"] += 1
    if signals:
        _risk_metrics["risky"] += 1
    return {"exempt": False, "score": score, "signals": signals}


def risk_metrics():
    """返回进程内风险信号计数快照（用于运维指标/日志）。"""
    return dict(_risk_metrics)


def reset_state_for_tests():
    """清空进程内计数状态（仅用于测试）。"""
    global _ip_request_counter
    _ip_request_times.clear()
    _risk_metrics.clear()
    _ip_request_counter = 0


def threshold_for_level(level):
    """返回该风险等级的触发阈值。"""
    return SECURITY_CRAWL_LEVEL_THRESHOLDS.get(level, SECURITY_CRAWL_LEVEL_THRESHOLDS["standard"])


def get_crawl_config():
    """读取反爬配置（开关、模式、等级）。"""
    from webserver import loader

    conf = loader.get_settings()
    try:
        ip_threshold = int(conf.get("SECURITY_CRAWL_IP_THRESHOLD", DEFAULT_IP_FREQUENCY_THRESHOLD))
    except (TypeError, ValueError):
        ip_threshold = DEFAULT_IP_FREQUENCY_THRESHOLD
    if ip_threshold < 10 or ip_threshold > 10000:
        ip_threshold = DEFAULT_IP_FREQUENCY_THRESHOLD
    return {
        "enabled": bool(conf.get("SECURITY_CRAWL_ENABLED", False)),
        "mode": conf.get("SECURITY_CRAWL_MODE", "monitor"),
        "level": conf.get("SECURITY_CRAWL_LEVEL", "standard"),
        "ip_threshold": ip_threshold,
    }


def is_high_risk(request, config=None):
    """判断请求是否达到挑战模式的触发阈值（仅当总开关开启时）。"""
    config = config or get_crawl_config()
    if not config.get("enabled", False):
        return False
    result = evaluate_request(request, config)
    if result["exempt"]:
        return False
    return result["score"] >= threshold_for_level(config.get("level", "standard"))


def request_fingerprint_hash(request):
    """返回请求携带的客户端指纹哈希（不保存/记录明文）。"""
    value = ""
    headers = getattr(request, "headers", None)
    if headers is not None:
        try:
            value = headers.get("X-Talebook-Fingerprint", "") or ""
        except Exception:
            value = ""
        if not value:
            try:
                cookie_header = headers.get("Cookie", "") or ""
            except Exception:
                cookie_header = ""
            for part in cookie_header.split(";"):
                name, _, cookie_value = part.strip().partition("=")
                if name == "fingerprint":
                    value = cookie_value
                    break
    value = value.strip()
    if not value:
        return ""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def make_allowance_payload(request, now=None):
    """生成短时放行凭据负载，绑定当前请求 IP 与客户端指纹（指纹仅存哈希）。"""
    current = int(now if now is not None else time.time())
    return {
        "ip": getattr(request, "remote_ip", "") or "",
        "fp": request_fingerprint_hash(request),
        "exp": current + CRAWL_ALLOWANCE_TTL,
    }


def allowance_valid(payload, request, now=None):
    """验证短时放行凭据：必须在有效期内，且 IP 与客户端指纹均匹配当前请求。"""
    if not isinstance(payload, dict):
        return False
    try:
        expires_at = int(payload.get("exp", 0))
    except (TypeError, ValueError):
        return False
    current = int(now if now is not None else time.time())
    if expires_at < current:
        return False
    if (payload.get("ip") or "") != (getattr(request, "remote_ip", "") or ""):
        return False
    return (payload.get("fp") or "") == request_fingerprint_hash(request)
