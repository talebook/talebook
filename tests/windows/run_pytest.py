"""Run the backend suite inside the image's official Windows Calibre runtime."""

import os
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), "C:/test-dependencies"]
sys.path.append("C:/talebook/dependencies")
os.environ["PATH"] = "C:/calibre;C:/talebook/ffmpeg;C:/test-node;C:/test-git/cmd;" + os.environ["PATH"]
temporary = Path("C:/tmp")
temporary.mkdir(exist_ok=True)
os.environ.update(TEMP=str(temporary), TMP=str(temporary))
# tempfile caches its first directory lookup. Re-read TEMP/TMP for the test suite.
tempfile.tempdir = None

import pytest

from webserver import main


main.options.path_calibre = sys.executables_location
main.options.path_resources = sys.resources_location
main.options.path_plugins = sys.extensions_location
main.options.path_bin = sys.executables_location
raise SystemExit(pytest.main(["tests", "-q", "-ra", "--junitxml=C:/test-results/windows-server.xml", *sys.argv[1:]]))
