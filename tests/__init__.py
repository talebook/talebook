import os
import sys


# Windows Calibre embeds Python but exposes a different command-line interface.
PYTHON_CLI = os.environ.get("TALEBOOK_TEST_PYTHON", sys.executable)
