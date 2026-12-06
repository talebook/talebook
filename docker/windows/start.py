"""Start Talebook from the packaged Calibre Windows interpreter."""

import os
import runpy
import sys
from pathlib import Path


def main():
    builtin = Path(__file__).resolve().parent
    root = Path(os.environ.get("TALEBOOK_SERVER_DIR", builtin))
    # The image installs frontend files under public; an upgrade release ships them under dist.
    frontend = root / "app" / ("public" if root == builtin else "dist")
    data = Path("C:/talebook-data")
    log_dir = data / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    (data / "logo").mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(root))
    sys.path.append(str(builtin / "dependencies"))

    renderer = Path(sys.executable).parent / "weasyprint"
    if (renderer / "weasyprint.exe").is_file():
        from calibre import ebooks

        from webserver.services.import_metadata import render_cli_cover

        # The CLI's PDF converter starts WeasyPrint as a separate process.
        os.environ["PATH"] = str(renderer) + os.pathsep + os.environ["PATH"]
        ebooks.render_html_data = render_cli_cover

    from webserver.settings import settings

    linux_data = "/data/books/"
    for key, value in settings.items():
        if isinstance(value, str) and value.startswith(linux_data):
            settings[key] = str(data / value.removeprefix(linux_data))
    settings.update(
        autoreload=False,
        html_path=str(frontend),
        static_path=str(frontend),
        import_allowed_roots=[settings["scan_upload_path"]],
        nuxt_env_path=str(data / "nuxt.env"),
        user_database=f"sqlite:///{(data / 'calibre-webserver.db').as_posix()}",
        WEBDAV_SYNC_ROOT=str(data / "webdav"),
        VOICEBOOK_COMMAND=[sys.executable, "-e", str(builtin / "voicebook.py"), "--"],
    )
    for key in (
        "with_library",
        "settings_path",
        "extract_path",
        "upload_path",
        "scan_upload_path",
        "convert_path",
        "progress_path",
    ):
        Path(settings[key]).mkdir(parents=True, exist_ok=True)

    sys.argv[1:1] = [
        "--host=127.0.0.1",
        "--port=8000",
        f"--log-file-prefix={(log_dir / 'talebook.log').as_posix()}",
        f"--path-calibre={sys.executables_location}",
        f"--path-resources={sys.resources_location}",
        f"--path-plugins={sys.extensions_location}",
        f"--path-bin={sys.executables_location}",
    ]
    runpy.run_path(str(root / "server.py"), run_name="__main__")


if __name__ == "__main__":
    main()
