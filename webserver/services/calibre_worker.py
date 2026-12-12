"""Launch Calibre's IPC worker in a Linux install without calibre-parallel."""

import json
import os
import shutil
import sys
from pathlib import Path


def enable_python_worker():
    if sys.platform != "linux":
        return

    from calibre.utils.ipc import simple_worker

    worker = simple_worker.Worker
    executable = worker().executable
    if not isinstance(executable, str) or shutil.which(executable):
        return

    # Keep Calibre's native launcher on full installations and replace only
    # the executable used by its simple-worker protocol in slim installations.
    paths = [os.path.abspath(path) for path in sys.path]
    settings = {
        name: getattr(sys, name)
        for name in ("resources_location", "extensions_location", "executables_location", "frozen")
        if hasattr(sys, name)
    }
    command = [sys.executable, str(Path(__file__).resolve()), json.dumps([paths, settings])]

    class PythonWorker(worker):
        @property
        def executable(self):
            return command

    simple_worker.Worker = PythonWorker


def main():
    paths, settings = json.loads(sys.argv.pop(1))
    sys.path[:] = paths
    for name, value in settings.items():
        setattr(sys, name, value)

    # PDF readers and writers can start a nested Calibre worker.
    enable_python_worker()
    from calibre.utils.ipc.worker import main as run_worker

    return run_worker()


if __name__ == "__main__":
    raise SystemExit(main())
