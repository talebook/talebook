"""Small unprivileged client for the trusted image-owned upgrade executor."""

import json
import os
import socket
import sys
from pathlib import Path


SOCKET = "/run/talebook-release/control.sock"
PIPE = r"\\.\pipe\talebook-upgrade"
MAINTENANCE = Path("C:/talebook-upgrade/run/maintenance" if sys.platform == "win32" else "/run/talebook-release/maintenance")


def request_executor(action, release=None, keep=None):
    request = json.dumps({"action": action, "release": release, "keep": keep}).encode()
    if sys.platform == "win32":
        if os.environ.get("TALEBOOK_UPGRADE_MODE") != "spa":
            return _disabled("mode")
        try:
            return _request_windows(request)
        except (OSError, ValueError):
            return _disabled("loader")
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        return _disabled("mode")

    try:
        with socket.socket(family, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(SOCKET)
            client.sendall(request + b"\n")
            with client.makefile("rb") as stream:
                response = stream.readline(256 * 1024)
            return json.loads(response)
    except (OSError, ValueError):
        reason = "mode" if os.environ.get("TALEBOOK_UPGRADE_MODE") in ("ssr", "dev") else "loader"
        return _disabled(reason)


def _disabled(reason):
    return {"err": reason, "status": {"disabled": reason, "phase": "idle"}}


def _request_windows(request):
    import _winapi
    from multiprocessing.connection import PipeConnection

    # Read/write data and attributes without FILE_CREATE_PIPE_INSTANCE.
    access = 0x00120183
    handle = _winapi.CreateFile(
        PIPE, access, 0, _winapi.NULL, _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED, _winapi.NULL
    )
    with PipeConnection(handle) as client:
        _winapi.SetNamedPipeHandleState(handle, _winapi.PIPE_READMODE_MESSAGE, None, None)
        # 使用字节消息发送 JSON，避免升级请求使用 Python 对象序列化。
        client.send_bytes(request)
        if not client.poll(5):
            raise TimeoutError("Upgrade executor did not respond")
        return json.loads(client.recv_bytes(256 * 1024))
