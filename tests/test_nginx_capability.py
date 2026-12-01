"""Exercise the startup repair with a real executable and Linux file capabilities."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest


HELPER = Path(__file__).resolve().parents[1] / "docker/prepare-nginx-capability.sh"


@pytest.mark.skipif(
    getattr(os, "geteuid", lambda: -1)() != 0 or not all(shutil.which(tool) for tool in ("getcap", "setcap", "nginx")),
    reason="requires nginx and root with file capability tools in an isolated Linux test container",
)
def test_restore_missing_nginx_file_capability():
    with tempfile.TemporaryDirectory(prefix="talebook-nginx-capability-", dir="/tmp") as directory:
        nginx = Path(directory) / "nginx"
        authbind = Path(directory) / "authbind"
        # copyfile deliberately leaves out the source's extended attributes.
        shutil.copyfile(shutil.which("nginx"), nginx)
        nginx.chmod(0o755)
        cap_command = ["getcap", "-n", nginx]
        restore_command = ["sh", HELPER, nginx, authbind]

        assert not subprocess.check_output(cap_command)
        for _ in range(2):
            subprocess.run(restore_command, check=True)
            assert subprocess.check_output(cap_command, text=True).strip() == f"{nginx} cap_net_bind_service=ep"


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX symlinks and shell tools")
def test_setcap_rejection_authorizes_only_nginx_ports_for_current_uid(tmp_path, monkeypatch):
    programs = tmp_path / "bin"
    programs.mkdir()
    for name, command in {
        "getcap": "exit 0",
        "setcap": 'echo "Operation not supported" >&2; exit 1',
        "id": 'echo "$TEST_UID"',
    }.items():
        mock_program = programs / name
        mock_program.write_text(f"#!/bin/sh\n{command}\n")
        mock_program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")

    nginx = tmp_path / "nginx"
    nginx.write_bytes(b"nginx binary")
    authbind = tmp_path / "authbind"
    grants = authbind / "byuid"
    grants.mkdir(parents=True)
    (grants / "42").write_text("0.0.0.0/0,123")
    runtime = tmp_path / "runtime"
    old_kernel = tmp_path / "missing_sysctl"
    prepare = ["sh", HELPER, nginx, authbind, runtime, old_kernel]
    policy = authbind / "talebook-nginx"

    monkeypatch.setenv("TEST_UID", "1000")
    subprocess.run(prepare, check=True)
    assert (runtime / "nginx").read_bytes() == nginx.read_bytes()
    assert (grants / "1000").readlink() == policy
    assert policy.read_text().splitlines() == ["0.0.0.0/0,80", "0.0.0.0/0,443", "::/0,80", "::/0,443"]

    monkeypatch.setenv("TEST_UID", "1001")
    subprocess.run(prepare, check=True)
    assert not (grants / "1000").is_symlink()
    assert (grants / "1001").readlink() == policy
    assert (grants / "42").read_text() == "0.0.0.0/0,123"

    old_kernel.write_text("0\n")
    subprocess.run(prepare, check=True)
    assert not (grants / "1001").is_symlink()
