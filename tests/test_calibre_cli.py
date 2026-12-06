import subprocess
import sys
from types import ModuleType, SimpleNamespace

from webserver.services import import_metadata
from webserver.services.convert import ConvertService


def test_calibre_cli_cover_converts_embedded_markup_to_jpeg(tmp_path, monkeypatch):
    source = tmp_path / "cover.xhtml"
    source.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
    pdf = b"%PDF-test"
    jpeg = b"\xff\xd8test"
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs["input"]))
        return subprocess.CompletedProcess(args, 0, pdf if len(calls) == 1 else jpeg)

    monkeypatch.setattr(import_metadata.sys, "executables_location", str(tmp_path), raising=False)
    monkeypatch.setattr(import_metadata.subprocess, "run", run)

    assert import_metadata.render_cli_cover(source, 120, 160, root=tmp_path) == jpeg
    assert calls[0][0] == ["weasyprint", "--allowed-protocols", "data", "-", "-"]
    assert b"<svg" in calls[0][1]
    assert calls[1][0][0] == str(tmp_path / "pdftoppm.exe")
    assert calls[1][1] == pdf


def test_calibre_cli_cover_rejects_paths_outside_the_extraction_root(tmp_path):
    root = tmp_path / "book"
    root.mkdir()
    source = tmp_path / "cover.xhtml"
    source.write_text("outside", encoding="utf-8")

    assert import_metadata.render_cli_cover(source, 120, 160, root=root) is None


def test_calibre_cli_pdf_uses_supported_font_options_and_reports_failure(tmp_path, monkeypatch):
    calibre = ModuleType("calibre")
    calibre.constants = SimpleNamespace(cli_only=True)
    monkeypatch.setitem(sys.modules, "calibre", calibre)
    commands = []

    def popen(args, **kwargs):
        commands.append(args)
        return SimpleNamespace(returncode=2, communicate=lambda **kwargs: (None, b"conversion failed"))

    monkeypatch.setattr(subprocess, "Popen", popen)

    assert not ConvertService().do_ebook_convert("book.epub", "book.pdf", tmp_path / "convert.log")
    assert "--pdf-default-font-size=12" in commands[0]
    assert not any(arg.startswith(("--pdf-sans-family", "--pdf-serif-family")) for arg in commands[0])
