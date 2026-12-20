"""设备推送插件共享的上传与 capability 适配实现。"""

import datetime
import ipaddress
import socket
import urllib.parse
from pathlib import Path

import requests

from webserver.plugins.runtime.domains import CheckReport
from webserver.plugins.runtime.protocol import PROTOCOL_VERSION, UpstreamError


PUSH_CAPABILITY = "integrations.push"

# 设备推送是局域网能力：只接受 http(s)，且目标必须是公网地址或局域网私有网段。
# 回环、链路本地（含云元数据 169.254.169.254 与 fe80::/10）、组播、未指定、
# 保留地址一律拒绝，避免服务器被任意用户当作内网探测/攻击代理。
DEVICE_SCHEMES = frozenset({"http", "https"})
LAN_NETWORKS = tuple(ipaddress.ip_network(item) for item in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


class DeviceAddressBlocked(UpstreamError):
    """设备地址指向禁止的网段；对外只返回通用提示，细节留在服务端日志。"""

    code = "push.device_address_blocked"


def _address_is_allowed(address):
    """判断一个设备地址是否在允许的网段内（IPv4 / IPv6 / IPv4-mapped）。"""
    ip = ipaddress.ip_address(address)
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        # ::ffff:127.0.0.1 之类的映射地址按被映射的 IPv4 判定。
        ip = mapped
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False
    if ip.is_global:
        return True
    return any(ip.version == network.version and ip in network for network in LAN_NETWORKS)


def _literal_address(hostname):
    try:
        return ipaddress.ip_address(hostname)
    except ValueError:
        return None


def _ensure_allowed_address(address):
    try:
        allowed = _address_is_allowed(address)
    except ValueError as exc:
        raise DeviceAddressBlocked("Device address resolved to an invalid address") from exc
    if not allowed:
        raise DeviceAddressBlocked("Device address is not an allowed target")


def normalize_device_url(url):
    """把读者填写的设备地址归一化为绝对 URL，并做不需要 DNS 的边界校验。"""
    value = str(url or "").strip()
    if not value:
        raise DeviceAddressBlocked("Device address is required")
    if "://" not in value:
        value = "http://" + value
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise DeviceAddressBlocked("Device address is invalid") from exc
    if parsed.scheme.lower() not in DEVICE_SCHEMES or not parsed.hostname:
        raise DeviceAddressBlocked("Device address must be an absolute http(s) URL")
    if parsed.username or parsed.password:
        raise DeviceAddressBlocked("Device address must not contain credentials")
    if port == 0:
        raise DeviceAddressBlocked("Device address port is invalid")
    hostname = (parsed.hostname or "").rstrip(".").lower()
    literal = _literal_address(hostname)
    if literal is not None:
        _ensure_allowed_address(str(literal))
    return value


def validate_device_url(url, resolver=socket.getaddrinfo):
    """校验设备地址并返回归一化后的 URL。

    主机名会先解析：所有解析结果都必须落在允许的网段内，否则 ``localhost``、
    内网 DNS 名之类的目标可以绕过 IP 字面量检查。解析失败同样拒绝——设备本来
    就不可达，提前失败比让服务器盲发一次请求更安全。
    """
    value = normalize_device_url(url)
    parsed = urllib.parse.urlsplit(value)
    hostname = (parsed.hostname or "").rstrip(".").lower()
    if _literal_address(hostname) is not None:
        # normalize_device_url 已经判过字面量地址，无需再解析。
        return value
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)

    try:
        resolved = {item[4][0].split("%", 1)[0] for item in resolver(hostname, port, type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise DeviceAddressBlocked("Device address could not be resolved") from exc
    if not resolved:
        raise DeviceAddressBlocked("Device address could not be resolved")
    for item in resolved:
        _ensure_allowed_address(item)
    return value


class BaseUploader:
    def __init__(self, file_path, file_name=None, timeout=60):
        self.file_path = Path(file_path)
        self.filename = self.file_path.name if file_name is None else file_name
        self.file_extension = self.file_path.suffix.lower()
        self.content_type = self._get_content_type()
        self.timeout = timeout
        self._check_file()

    def _check_file(self):
        if not self.file_path.exists():
            raise FileNotFoundError(f"File not found: {self.file_path}")
        if self.file_extension not in [".epub", ".azw3", ".pdf", ".txt"]:
            raise ValueError(f"Unsupported file format: {self.file_extension}, only epub, azw3 and pdf are supported")

    def _get_content_type(self):
        if self.file_extension == ".epub":
            return "application/epub+zip"
        if self.file_extension == ".pdf":
            return "application/pdf"
        return "application/octet-stream"

    def post(self, url, **kwargs):
        """设备上传的唯一 POST 出口。

        禁止跟随重定向：设备地址本身已经过校验，但上游返回 3xx 可以把请求带到
        任意目标（包括内网/回环）。所有子类都必须通过这里发请求。
        """
        kwargs.setdefault("timeout", self.timeout)
        response = requests.post(url, allow_redirects=False, **kwargs)
        if 300 <= response.status_code < 400:
            raise UpstreamError("Device returned an unexpected redirect", error_type="redirect")
        response.raise_for_status()
        return response

    def handle_exception(self, exc, server_url=None):
        if hasattr(exc, "response") and exc.response is not None:
            return {
                "success": False,
                "error_type": "http",
                "status_code": exc.response.status_code,
                "message": f"HTTP error: {exc.response.status_code}",
                "response_text": exc.response.text,
            }
        if isinstance(exc, requests.exceptions.Timeout):
            return {
                "success": False,
                "error_type": "timeout",
                "status_code": None,
                "message": f"Upload timeout: {self.file_path}",
                "response_text": str(exc),
            }
        if isinstance(exc, requests.exceptions.ConnectionError):
            return {
                "success": False,
                "error_type": "connection",
                "status_code": None,
                "message": f"Connection failed: {server_url}",
                "response_text": str(exc),
            }
        return {
            "success": False,
            "error_type": "other",
            "status_code": None,
            "message": f"Upload failed: {str(exc)}",
            "response_text": str(exc),
        }

    def get_upload_url(self, base_url):
        return base_url

    def upload(self, server_url):
        raise NotImplementedError("Subclass must implement upload method")

    def default_port(self):
        return 12121


def _network_timeout(context):
    """让 requests 在 runtime 总 deadline 之前先结束。"""
    try:
        deadline = datetime.datetime.fromisoformat(str(context.get("deadline") or ""))
        remaining = (deadline - datetime.datetime.now(tz=deadline.tzinfo)).total_seconds()
    except (TypeError, ValueError):
        remaining = 30.0
    # 为 future 传递结果和 runtime 结算预留 100ms。
    if remaining <= 0.1:
        raise UpstreamError("Device upload deadline expired", error_type="timeout")
    return max(0.01, remaining - 0.1)


def _manifest(plugin_id, name, description, icon, homepage="", brand_icon=""):
    return {
        "protocol_version": PROTOCOL_VERSION,
        "id": plugin_id,
        "name": name,
        "description": description,
        "version": "1.0.0",
        "categories": ["integrations"],
        "capabilities": [PUSH_CAPABILITY],
        "runtime_kind": "builtin",
        "actions": ["test"],
        "auth_schema": {"type": "object", "properties": {}},
        "config_schema": {
            "type": "object",
            # 设备地址由每个用户自己填写：局域网 IP 或主机名。
            "properties": {"device_url": {"type": "string"}},
        },
        "permissions": ["books.read", "network.write"],
        "data_policy": {"stores_full_text": False, "retention": "device_owned"},
        "compatibility": {"talebook": ">=0.1.0"},
        # 设备属于个人，不存在实例级共享连接。
        "connection_owners": ["user"],
        "homepage": homepage,
        "license": "GPL-3.0",
        "ui": {
            "icon": icon,
            "brand_icon": brand_icon,
            "primary_action": "configure",
            "manage_route": "/me/devices",
            # 既有 /send_to_device 的路由事实；handler 按声明交给
            # runtime 解析，不再持有 provider map。
            "device_type": plugin_id.rsplit(".", 1)[-1],
        },
    }


class DevicePushProvider:
    """把一个设备上传器适配为插件。"""

    def __init__(self, manifest, uploader_class):
        self.manifest = manifest
        self.uploader_class = uploader_class
        self.manifest["ui"]["default_port"] = uploader_class.default_port(None)

    @staticmethod
    def initial_enabled(_settings):
        """设备发送是既有内置能力，首次物化插件时保持默认可用。"""
        return True

    @property
    def default_port(self):
        # default_port 是实例方法，但不依赖实例状态——取未绑定函数即可，
        # 避免为读一个常量去构造上传器（构造会校验文件是否存在）。
        return self.uploader_class.default_port(None)

    def push(self, book_file, target, context):
        """把一个书籍文件推送到设备。sync 模式：写向外部，不可回滚。"""
        url = str(target or (context.get("config") or {}).get("device_url") or "").strip()
        if not url:
            raise UpstreamError("Device address is required")
        # 请求前的最后一道边界检查：无论调用方是谁（游客或登录用户），设备地址
        # 都必须落在允许的网段内，且不允许把 URL 凭据带进请求。
        url = validate_device_url(url)

        uploader = self.uploader_class(
            book_file["path"],
            file_name=book_file.get("name"),
            timeout=_network_timeout(context),
        )
        result = uploader.upload(url)
        if not result.get("success"):
            raise UpstreamError(
                str(result.get("message") or "Device rejected the upload"),
                error_type=str(result.get("error_type") or "other"),
                status_code=result.get("status_code"),
            )
        return result

    def self_check(self, context):
        configured = bool(str((context.get("config") or {}).get("device_url") or "").strip())
        return CheckReport(healthy=configured, message="设备地址已配置" if configured else "设备地址未配置")
