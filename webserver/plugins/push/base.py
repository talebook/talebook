"""设备推送插件共享的上传与 capability 适配实现。"""

import datetime
import ipaddress
import socket
import sys
import urllib.parse
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3 import HTTPConnectionPool, HTTPSConnectionPool, PoolManager
from urllib3 import connection as urllib3_connection
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError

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


def resolve_device_url(url, resolver=None):
    """校验设备地址并返回 ``(归一化 URL, 已校验 IP 列表)``。

    主机名只在这里解析一次；返回的地址列表会固定给上传连接使用，后续建立连接
    时不再重新解析主机名，避免 DNS 重绑定（TOCTOU）把请求带到回环或云元数据
    地址。解析失败同样拒绝——设备本来就不可达，提前失败比让服务器盲发一次
    请求更安全。
    """
    value = normalize_device_url(url)
    parsed = urllib.parse.urlsplit(value)
    hostname = (parsed.hostname or "").rstrip(".").lower()
    literal = _literal_address(hostname)
    if literal is not None:
        # normalize_device_url 已经判过字面量地址，无需再解析。
        return value, (str(literal),)
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    resolver = resolver or socket.getaddrinfo

    try:
        resolved = [item[4][0].split("%", 1)[0] for item in resolver(hostname, port, type=socket.SOCK_STREAM)]
    except OSError as exc:
        raise DeviceAddressBlocked("Device address could not be resolved") from exc
    if not resolved:
        raise DeviceAddressBlocked("Device address could not be resolved")
    addresses = []
    for item in resolved:
        _ensure_allowed_address(item)
        if item not in addresses:
            addresses.append(item)
    return value, tuple(addresses)


def validate_device_url(url, resolver=None):
    """校验设备地址并返回归一化后的 URL（解析结果见 :func:`resolve_device_url`）。"""
    return resolve_device_url(url, resolver=resolver)[0]


def _open_pinned_socket(family, address, port, timeout, source_address, socket_options):
    """直接连接已校验的 IP 字面量，不经过 getaddrinfo。"""
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        for option in socket_options or ():
            sock.setsockopt(*option)
        sock.settimeout(timeout)
        if source_address:
            sock.bind(source_address)
        sock.connect((address, port))
    except BaseException:
        sock.close()
        raise
    return sock


def _connect_pinned(conn, addresses):
    """按校验时固定的地址列表建立连接，依次尝试直到成功。"""
    last_error = None
    for address in addresses:
        ip = ipaddress.ip_address(address)
        family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        try:
            sock = _open_pinned_socket(family, address, conn.port, conn.timeout, conn.source_address, conn.socket_options)
        except socket.timeout:
            last_error = ConnectTimeoutError(conn, f"Connection to {conn.host} timed out. (connect timeout={conn.timeout})")
        except OSError as exc:
            last_error = NewConnectionError(conn, f"Failed to establish a new connection: {exc}")
        else:
            sys.audit("http.client.connect", conn, conn.host, conn.port)
            return sock
    raise last_error or NewConnectionError(conn, "No validated address to connect to")


def _pinned_connection_classes(addresses):
    """构造只连接已验证地址的 urllib3 连接类；Host 头与 TLS SNI 仍用原主机名。"""

    class PinnedHTTPConnection(urllib3_connection.HTTPConnection):
        def _new_conn(self):
            return _connect_pinned(self, addresses)

    class PinnedHTTPSConnection(urllib3_connection.HTTPSConnection):
        def _new_conn(self):
            return _connect_pinned(self, addresses)

    return PinnedHTTPConnection, PinnedHTTPSConnection


class _PinnedPoolManager(PoolManager):
    def __init__(self, addresses, **kwargs):
        super().__init__(**kwargs)
        http_connection, https_connection = _pinned_connection_classes(tuple(addresses))

        class PinnedHTTPConnectionPool(HTTPConnectionPool):
            ConnectionCls = http_connection

        class PinnedHTTPSConnectionPool(HTTPSConnectionPool):
            ConnectionCls = https_connection

        self.pool_classes_by_scheme = {"http": PinnedHTTPConnectionPool, "https": PinnedHTTPSConnectionPool}


class _PinnedHTTPAdapter(HTTPAdapter):
    """把连接固定到校验时解析出的地址，禁止 requests 再次解析主机名。"""

    def __init__(self, addresses, **kwargs):
        self._pinned_addresses = tuple(addresses)
        super().__init__(**kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        self.poolmanager = _PinnedPoolManager(
            self._pinned_addresses,
            num_pools=connections,
            maxsize=maxsize,
            block=block,
            **pool_kwargs,
        )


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

    def _request(self, method, url, resolver=None, **kwargs):
        """设备请求的统一出口。

        - 目标地址在这里解析并校验，连接固定到本次校验通过的 IP 列表，
          不让 requests/urllib3 再次解析主机名（防 DNS 重绑定）；
        - 不读取环境代理（trust_env=False），不重试、不跟随重定向：3xx 视为失败。
        """
        url, addresses = resolve_device_url(url, resolver=resolver)
        kwargs.setdefault("timeout", self.timeout)
        session = requests.Session()
        session.trust_env = False
        adapter = _PinnedHTTPAdapter(addresses, max_retries=0)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        try:
            response = getattr(session, method)(url, allow_redirects=False, **kwargs)
        finally:
            session.close()
        if 300 <= response.status_code < 400:
            raise UpstreamError("Device returned an unexpected redirect", error_type="redirect")
        response.raise_for_status()
        return response

    def post(self, url, resolver=None, **kwargs):
        """设备上传的 POST 出口，走 :meth:`_request` 的地址固定与禁重定向策略。"""
        return self._request("post", url, resolver=resolver, **kwargs)

    def patch(self, url, resolver=None, **kwargs):
        """设备上传的 PATCH 出口（如 tus 分片写入），走同一套地址固定策略。"""
        return self._request("patch", url, resolver=resolver, **kwargs)

    def handle_exception(self, exc, server_url=None):
        if isinstance(exc, DeviceAddressBlocked):
            return {
                "success": False,
                "error_type": "blocked",
                "status_code": None,
                "message": str(exc),
                "response_text": "",
            }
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
            error_type = str(result.get("error_type") or "other")
            message = str(result.get("message") or "Device rejected the upload")
            if error_type == "blocked":
                raise DeviceAddressBlocked(message)
            raise UpstreamError(
                message,
                error_type=error_type,
                status_code=result.get("status_code"),
            )
        return result

    def self_check(self, context):
        configured = bool(str((context.get("config") or {}).get("device_url") or "").strip())
        return CheckReport(healthy=configured, message="设备地址已配置" if configured else "设备地址未配置")
