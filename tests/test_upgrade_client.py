import json
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from webserver.services import application_upgrade


@pytest.mark.parametrize("socket_family", [{}, {"AF_UNIX": 1}])
def test_windows_upgrade_mode_does_not_open_a_socket(monkeypatch, socket_family):
    # Some Windows Python builds expose AF_UNIX. Windows mode must still avoid opening it.
    open_socket = Mock()
    monkeypatch.setattr(application_upgrade, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(application_upgrade, "socket", SimpleNamespace(socket=open_socket, **socket_family))
    monkeypatch.delenv("TALEBOOK_UPGRADE_MODE", raising=False)

    assert application_upgrade.request_executor("status") == {
        "err": "mode",
        "status": {"disabled": "mode", "phase": "idle"},
    }
    open_socket.assert_not_called()


def test_windows_spa_routes_upgrade_to_named_pipe(monkeypatch):
    monkeypatch.setattr(application_upgrade, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("TALEBOOK_UPGRADE_MODE", "spa")
    response = {"err": "ok", "status": {"phase": "idle"}}
    pipe = Mock(return_value=response)
    monkeypatch.setattr(application_upgrade, "_request_windows", pipe)

    assert application_upgrade.request_executor("retention", keep=4) == response
    assert json.loads(pipe.call_args.args[0]) == {"action": "retention", "release": None, "keep": 4}
    pipe.side_effect = FileNotFoundError
    assert application_upgrade.request_executor("status")["status"]["disabled"] == "loader"


def test_missing_unix_socket_family_reports_unsupported_mode(monkeypatch):
    monkeypatch.setattr(application_upgrade, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(application_upgrade, "socket", SimpleNamespace())

    assert application_upgrade.request_executor("status") == {
        "err": "mode",
        "status": {"disabled": "mode", "phase": "idle"},
    }


@pytest.mark.skipif(sys.platform != "linux" or not hasattr(socket, "AF_UNIX"), reason="Requires a Linux Unix socket")
def test_linux_upgrade_client_round_trip(tmp_path, monkeypatch):
    endpoint = str(tmp_path / "control.sock")
    monkeypatch.setattr(application_upgrade, "SOCKET", endpoint)
    response = {"err": "ok", "status": {"phase": "idle"}}

    def serve_once(listener):
        with listener.accept()[0] as connection:
            connection.settimeout(5)
            with connection.makefile("rb") as request:
                payload = json.loads(request.readline())
            connection.sendall(json.dumps(response).encode() + b"\n")
            return payload

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.settimeout(5)
        listener.bind(endpoint)
        listener.listen()
        with ThreadPoolExecutor(max_workers=1) as worker:
            request = worker.submit(serve_once, listener)
            result = application_upgrade.request_executor("retention", keep=4)
            assert result == response
            assert request.result() == {"action": "retention", "release": None, "keep": 4}


@pytest.mark.parametrize(("mode", "reason"), [("spa", "loader"), ("ssr", "mode"), ("dev", "mode")])
def test_linux_unavailable_executor_retains_mode_specific_status(monkeypatch, mode, reason):
    monkeypatch.setattr(application_upgrade, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setenv("TALEBOOK_UPGRADE_MODE", mode)
    open_socket = Mock(side_effect=ConnectionRefusedError)
    monkeypatch.setattr(application_upgrade, "socket", SimpleNamespace(AF_UNIX=1, SOCK_STREAM=1, socket=open_socket))

    assert application_upgrade.request_executor("status") == {
        "err": reason,
        "status": {"disabled": reason, "phase": "idle"},
    }
