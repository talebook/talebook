"""Windows SPA controller. Only this image-owned process switches releases."""

import _winapi
import ctypes
import json
import logging
import subprocess
import sys
import threading
import time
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
        directive = 'root "' + frontend.as_posix() + '";'
        marker = "root C:/talebook/app/public;"
        if source.count(marker) != 1:
            raise UpgradeError("process")
        config.write_text(
            source.replace(
                marker,
                directive + "\n        if (-f C:/talebook-upgrade/run/maintenance) { return 503; }"
                "\n        location ^~ /logo/ { root C:/talebook/app/public; try_files $uri =404; }",
            ),
            encoding="utf-8",
        )
        args = [str(NGINX), "-p", "C:/nginx/", "-c", str(config)]
        subprocess.run([*args, "-t"], check=True, timeout=10)
        self.nginx = subprocess.Popen(args, cwd="C:/nginx")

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
