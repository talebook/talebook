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
        # copyfile deliberately leaves out the source's extended attributes.
        shutil.copyfile(shutil.which("nginx"), nginx)
        nginx.chmod(0o755)
        cap_command = ["getcap", "-n", nginx]
        restore_command = ["sh", HELPER, nginx]

        assert not subprocess.check_output(cap_command)
        for _ in range(2):
            subprocess.run(restore_command, check=True)
            assert subprocess.check_output(cap_command, text=True).strip() == f"{nginx} cap_net_bind_service=ep"
