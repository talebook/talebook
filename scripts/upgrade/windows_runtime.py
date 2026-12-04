"""Windows SPA controller. Only this image-owned process switches releases."""

import _winapi
import ctypes
import html
import json
import logging
import subprocess
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from multiprocessing.connection import PipeConnection
from pathlib import Path


sys.path.insert(0, "C:/talebook-upgrade")
sys.path.append("C:/talebook/dependencies")
import executor  # noqa: E402
from protocol import UpgradeError  # noqa: E402


PIPE = r"\\.\pipe\talebook-upgrade"
SERVICE = "TalebookUpgradeApp"
WINDOWS = Path("C:/Windows/System32")
NGINX = Path("C:/nginx/nginx.exe")
FRONTEND_PROBE = "/__talebook_upgrade_frontend"


class SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("descriptor", wintypes.LPVOID),
        ("inherit", wintypes.BOOL),
    ]


def pipe_security():
    convert = ctypes.WinDLL("advapi32", use_last_error=True).ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID), wintypes.LPVOID]
    descriptor = wintypes.LPVOID()
    # NetworkService can exchange bytes but cannot create instances or edit the ACL.
    sddl = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;S-1-5-93-2-1)(A;;0x00120183;;;NS)"
    if not convert(sddl, 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    return SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)


def listen(engine, ready):
    security = pipe_security()
    flags = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED
    mode = _winapi.PIPE_TYPE_MESSAGE | _winapi.PIPE_READMODE_MESSAGE | 0x8  # PIPE_REJECT_REMOTE_CLIENTS

    def create(extra=0):
        return _winapi.CreateNamedPipe(PIPE, flags | extra, mode, 3, 256 * 1024, 4096, 0, ctypes.addressof(security))

    pending = create(_winapi.FILE_FLAG_FIRST_PIPE_INSTANCE)
    ready.set()
    while True:
        handle, pending = pending, None
        try:
            try:
                operation = _winapi.ConnectNamedPipe(handle, overlapped=True)
            except OSError as exc:
                if exc.winerror != 535:  # ERROR_PIPE_CONNECTED
                    raise
            else:
                try:
                    _, error = operation.GetOverlappedResult(True)
                finally:
                    operation.cancel()
                if error:
                    raise ctypes.WinError(error)
            # Leave an instance allocated while handling the current request.
            pending = create()
            with PipeConnection(handle) as client:
                handle = None
                if client.poll(5):
                    request = json.loads(client.recv_bytes(4096))
                    if isinstance(request, dict):
                        client.send_bytes(json.dumps(engine.command(request)).encode())
        except (OSError, ValueError, EOFError):
            if pending is None:
                pending = create()
        finally:
            if handle is not None:
                _winapi.CloseHandle(handle)


class Supervisor:
    def __init__(self):
        self.nginx = None
        self.initialize = True

    @staticmethod
    def powershell(command):
        exe = WINDOWS / "WindowsPowerShell/v1.0/powershell.exe"
        subprocess.run(
            [str(exe), "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference='Stop'; " + command],
            check=True,
            timeout=60,
        )

    def __call__(self, action):
        service = f"$s=Get-Service '{SERVICE}'; "
        if action == "stop":
            self.powershell(
                service + "if ($s.Status -ne 'Stopped') { Stop-Service -InputObject $s }; "
                "$s.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(40))"
            )
            return
        root = executor.current_target()
        if root != executor.BUILTIN:
            if executor.release_path(root.name) != root:
                raise UpgradeError("release_missing")
        args = [str(WINDOWS / "sc.exe"), "start", SERVICE, root.as_posix()]
        if self.initialize:
            args.append("initialize")
        subprocess.run(args, check=True, timeout=45)
        self.powershell(service + "$s.WaitForStatus('Running', [TimeSpan]::FromSeconds(40))")
        self.initialize = False
        if self.nginx is not None and self.nginx.poll() is None:
            self.nginx.terminate()
            self.nginx.wait(timeout=10)
        config = executor.RUN / "nginx.conf"
        frontend = root / "app" / ("public" if root == executor.BUILTIN else "dist")
        source = (executor.BUILTIN / "nginx.conf").read_text(encoding="utf-8")
        directive = 'root "' + frontend.as_posix() + '";\n        index index.html;'
        marker = "root C:/talebook/app/public;\n        index index.html;"
        if source.count(marker) != 1 or source.count("http {") != 1:
            raise UpgradeError("process")
        config.write_text(
            source.replace(
                "http {",
                'http {\n    map_hash_bucket_size 64;\n    map "$remote_addr:$request_uri" $maintenance_file {'
                "\n        default C:/talebook-upgrade/run/maintenance;"
                f'\n        "127.0.0.1:{FRONTEND_PROBE}" "";\n    }}',
            ).replace(
                marker,
                directive + "\n        if (-f $maintenance_file) { return 503; }"
                f"\n        location = {FRONTEND_PROBE} {{ allow 127.0.0.1; deny all; try_files /index.html =404; }}",
            ),
            encoding="utf-8",
        )
        args = [str(NGINX), "-p", "C:/nginx/", "-c", str(config)]
        subprocess.run([*args, "-t"], check=True, timeout=10)
        self.nginx = subprocess.Popen(args, cwd="C:/nginx")

    def wait_frontend(self, version):
        # 进程已启动不代表已切换版本。用页面中的构建标记确认 Nginx 正在提供目标前端。
        marker = f'<html data-talebook-version="{html.escape(version, quote=True)}"'.encode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.nginx.poll() is not None:
                logging.error("Nginx exited before serving frontend %s: exit %s", version, self.nginx.returncode)
                raise UpgradeError("health")
            try:
                with opener.open(f"http://127.0.0.1:8080{FRONTEND_PROBE}", timeout=2) as response:
                    if response.status == 200 and marker in response.read(4096) and self.nginx.poll() is None:
                        return
            except OSError:
                pass
            time.sleep(0.25)
        logging.error("Nginx did not serve the expected frontend %s", version)
        raise UpgradeError("health")

    def close(self):
        if self.nginx is not None and self.nginx.poll() is None:
            self.nginx.terminate()
            self.nginx.wait(timeout=10)
        self("stop")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    executor.prepare()
    engine = executor.Executor()
    supervisor = Supervisor()
    executor.supervisor = supervisor
    ready = threading.Event()
    listener = threading.Thread(target=listen, args=(engine, ready), daemon=True)
    listener.start()
    if not ready.wait(10):
        raise RuntimeError("The Windows upgrade control pipe did not start.")
    try:
        supervisor("start")
        supervisor.wait_frontend(engine.current()["version"])
        failures = 0
        while listener.is_alive():
            time.sleep(4)
            if engine.lock.locked() or engine.state.get("phase") == "recovery_failed":
                continue
            try:
                healthy = supervisor.nginx.poll() is None and executor.health().get("err") == "ok"
            except (OSError, ValueError):
                healthy = False
            failures = 0 if healthy else failures + 1
            if failures >= 6:
                raise RuntimeError("The Talebook Windows service did not become healthy.")
        raise RuntimeError("The Windows upgrade control pipe stopped.")
    finally:
        supervisor.close()


if __name__ == "__main__":
    main()
