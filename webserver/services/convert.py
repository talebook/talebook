#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import traceback
from pathlib import Path

import psutil
from txt2epub_next import Txt2Epub

from webserver import loader, utils
from webserver.constants import MEDIA_TYPE_COMIC
from webserver.i18n import _
from webserver.services import AsyncService
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.comic_archive import ComicArchiveError
from webserver.services.epub_to_cbz import write_epub_as_cbz
from webserver.services.import_metadata import add_book_format
from webserver.services.mail import MailService
from webserver.services.media_analysis import InvalidMediaError


EBOOK_CONVERT_CMD = "ebook-convert"
DEFAULT_CONVERT_TIMEOUT = 3000
# Each target exposes one preferred source. This keeps the conversion dialog
# actionable when a book holds multiple input formats for the same target.
CONVERSION_TARGETS = (
    ("epub", ("azw3", "mobi", "pdf", "txt", "azw")),
    ("azw3", ("epub",)),
    ("pdf", ("epub", "azw3", "mobi", "azw")),
    ("cbz", ("epub",)),
)
BOOK_ID_RE = re.compile(r"[0-9]+")
CONVERSION_FORMAT_RE = re.compile(r"(?:epub|azw3|pdf)")
_COMIC_SUBMIT_LOCK = threading.Lock()

CONF = loader.get_settings()


def get_txt2epub_converter():
    """Return the TXT-to-EPUB converter installed from PyPI."""
    return Txt2Epub


class ConvertService(AsyncService):
    @staticmethod
    def get_conversion_options(book):
        """Describe supported conversion routes for the current book formats."""
        options = []
        for target_format, source_formats in CONVERSION_TARGETS:
            if target_format == "cbz" and book.get("media_type") != MEDIA_TYPE_COMIC:
                continue
            reason = None
            source_format = next(
                (fmt for fmt in source_formats if book.get(f"fmt_{fmt}")),
                source_formats[0],
            )
            if target_format == "cbz":
                converter = "epub-to-cbz"
            elif source_format == "txt" and target_format == "epub":
                converter = "txt2epub"
            else:
                converter = "ebook-convert"
            if book.get(f"fmt_{target_format}"):
                reason = "target_exists"
            elif not book.get(f"fmt_{source_format}"):
                reason = "source_missing"
            options.append(
                {
                    "source_format": source_format,
                    "target_format": target_format,
                    "converter": converter,
                    "available": reason is None,
                    "reason": reason,
                }
            )
        return options

    def get_path_of_fmt(self, book, fmt):
        """for mock test"""
        from calibre.utils.filenames import ascii_filename

        return os.path.join(CONF["convert_path"], "%s.%s" % (ascii_filename(book["title"]), fmt))

    def get_path_progress(self, book_id):
        return os.path.join(CONF["progress_path"], "progress-%s.log" % book_id)

    def is_book_converting(self, book):
        converted_book_path_prefix = os.path.join(
            CONF["convert_path"],
            "book-%s-" % book["id"],
        )
        found = False
        for process in psutil.process_iter(["cmdline"]):
            try:
                cmdline = process.info["cmdline"]
                if cmdline and any(converted_book_path_prefix in arg for arg in cmdline):
                    logging.info("Found process with string '%s': PID %s", converted_book_path_prefix, process.pid)
                    found = True
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        return found

    def do_txt_to_epub(self, old_path, new_path, book=None):
        """Create an EPUB from a TXT source with the PyPI txt2epub-next library."""
        book = book or {}
        authors = book.get("authors") or []
        author = ", ".join(authors) if isinstance(authors, (list, tuple)) else str(authors)
        return bool(
            get_txt2epub_converter().create_epub(
                input_file=Path(old_path),
                output_file=Path(new_path),
                book_title=book.get("title"),
                book_author=author or None,
                overwrite=True,
            )
        )

    def do_ebook_convert(self, old_path, new_path, log_path, book=None):
        """convert book, and block, and wait"""
        if old_path.lower().endswith(".txt") and new_path.lower().endswith(".epub"):
            try:
                ok = self.do_txt_to_epub(old_path, new_path, book)
            except Exception:
                logging.exception("txt2epub failed: %s => %s", old_path, new_path)
                ok = False
            with open(log_path, "w") as log:
                log.write("txt2epub finish: %s\n" % new_path if ok else "txt2epub conversion failed\n")
            return ok

        args = [EBOOK_CONVERT_CMD, old_path, new_path]
        args += [
            "--book-producer",
            "PoxenStudio/Talebook(https://mybooks.top)&Talebook/Talebook(https://github.com/talebook/talebook/)",
        ]
        if new_path.lower().endswith(".epub"):
            args += ["--epub-version", "2"]
            if old_path.lower().endswith(".txt"):
                args += ["--chapter-mark", "pagebreak", "--output-profile", "kindle", "--flow-size", "260"]
            else:
                args += ["--flow-size", "0"]
        elif new_path.lower().endswith(".azw3"):
            args += ["--enable-heuristics", "--output-profile", "kindle"]
        elif new_path.lower().endswith(".pdf"):
            from calibre import constants as calibre_constants

            args += ["--paper-size=a5"]
            args += ["--pdf-page-margin-left=15"]
            args += ["--pdf-page-margin-top=15"]
            args += ["--pdf-page-margin-right=15"]
            args += ["--pdf-page-margin-bottom=15"]
            args += ["--no-chapters-in-toc"]
            args += ["--base-font-size=12"]
            args += ["--filter-css=font-family"]
            if getattr(calibre_constants, "cli_only", False):
                # The WeasyPrint converter accepts the default size but no Qt font-family switches.
                args += ["--pdf-default-font-size=12"]
            else:
                cn_font_name = '"WenQuanYi Micro Hei,文泉驛微米黑,文泉驿微米黑"'
                args += [f'--pdf-sans-family="{cn_font_name}"']
                args += [f'--pdf-serif-family="{cn_font_name}"']

        timeout = DEFAULT_CONVERT_TIMEOUT
        try:
            timeout = int(CONF["convert_timeout"])
        except Exception as e:
            logging.warning("Failed to get convert timeout from config: %s", e)
            timeout = DEFAULT_CONVERT_TIMEOUT

        with open(log_path, "w") as log:
            cmd = " ".join("'%s'" % v for v in args)
            logging.info("CMD: %s" % cmd)
            p = subprocess.Popen(args, stdout=log, stderr=subprocess.PIPE)
            try:
                _, stde = p.communicate(timeout=timeout)
                logging.info("ebook-convert finish: %s, err: %s" % (new_path, bytes.decode(stde)))
            except subprocess.TimeoutExpired:
                p.kill()
                logging.info("ebook-convert timeout: %s" % new_path)
                log.write("\n服务器转换书本格式时超时了。请在配置管理页面调大超时时间。\n[FINISH]")
                return False
            return p.returncode == 0

    def convert_to_mobi_format(self, book, new_fmt):
        new_path = self.get_path_of_fmt(book, new_fmt)
        progress_file = self.get_path_progress(book["id"])

        old_path = None
        for f in ["txt", "azw3"]:
            old_path = book.get("fmt_%s" % f, old_path)

        ok = self.do_ebook_convert(old_path, new_path, progress_file)
        if not ok:
            return None
        with open(new_path, "rb") as f:
            self.db.add_format(book["id"], new_fmt, f, index_is_id=True)
        return new_path

    @AsyncService.register_service
    def convert_and_send(self, user_id: int, site_url: str, book: dict, mail_to: str):
        # https://www.amazon.cn/gp/help/customer/display.html?ref_=hp_left_v4_sib&nodeId=G5WYD9SAF7PGXRNA
        fmt = "epub"  # best format for kindle
        fpath = self.convert_to_mobi_format(book, fmt)
        if fpath:
            MailService().send_book(user_id, site_url, book, mail_to, fmt, fpath)
        else:
            self.add_msg(user_id, "danger", _("文件格式转换失败，请在QQ群里联系管理员."))

    @staticmethod
    def comic_task_tag(book_id):
        return f"epub-to-cbz:{book_id}"

    @AsyncService.register_function
    def submit_comic_conversion(self, user_id, book_id, epub_path, title):
        tag = self.comic_task_tag(book_id)
        background = BackgroundService()
        with _COMIC_SUBMIT_LOCK:
            current = background.get_task_by_tag(tag)
            if current and current["status"] == BackgroundTask.STATUS_RUNNING:
                return current
            if self.db.new_api.has_format(book_id, "CBZ"):
                return None
            title = title or "Unknown Title"
            service_item = f"[{book_id}]{title[:19]}..." if len(title) > 20 else f"[{book_id}]{title}"
            task = background.update_task(BackgroundTask.SERVICE_TYPE_CONVERT, service_item, book_id=book_id, tag=tag)
            try:
                self.convert_comic_and_save(user_id, book_id, epub_path, service_item, task.id)
            except Exception:
                logging.exception("Could not submit EPUB conversion for book %d", book_id)
                background.complete_task(task.id, error_message=_("无法提交 EPUB 转 CBZ，请稍后重试"))
            return background.get_task(task.id)

    @AsyncService.register_service
    def convert_comic_and_save(self, user_id, book_id, fpath, service_item, task_id):
        background = BackgroundService()

        def report_progress(done, total):
            background.update_progress(task_id, min(99, done * 100 // total))

        try:
            convert_root = os.path.realpath(CONF["convert_path"])
            if os.path.dirname(convert_root) == convert_root:
                raise ValueError("conversion output root cannot be the filesystem root")
            with tempfile.TemporaryDirectory(prefix=f"book-{book_id}-", dir=convert_root) as directory:
                output = os.path.join(directory, "comic.cbz")
                write_epub_as_cbz(fpath, output, report_progress)
                added = add_book_format(self.db, book_id, None, output, "cbz", replace=False)
        except ComicArchiveError as err:
            reason = err.message
        except InvalidMediaError as err:
            logging.warning("Invalid EPUB for book %d: %s", book_id, err.message)
            reason = _("EPUB 文件无效或超出安全限制")
        except Exception:
            logging.exception("Failed to convert or save CBZ for book %d", book_id)
            reason = _("无法读取 EPUB 或保存 CBZ，请查看服务日志")
        else:
            background.complete_task(task_id)
            if added:
                self.add_msg(user_id, "success", _("[%s]已为本书添加 CBZ 格式") % service_item)
            else:
                self.add_msg(user_id, "info", _("[%s]本书已有 CBZ 格式，无需重复转换") % service_item)
            return

        message = _("EPUB 转 CBZ 失败：%s") % reason
        background.complete_task(task_id, error_message=message)
        self.add_msg(user_id, "danger", f"[{service_item}] {message}")

    @AsyncService.register_service
    def convert_and_save(self, user_id, book, fpath, new_fmt):
        if new_fmt == "":
            new_fmt = "epub"
        if not isinstance(new_fmt, str):
            raise ValueError("invalid conversion format")
        new_fmt = new_fmt.lower()
        if not CONVERSION_FORMAT_RE.fullmatch(new_fmt):
            raise ValueError("invalid conversion format")

        book_id_text = str(book.get("id", ""))
        if not BOOK_ID_RE.fullmatch(book_id_text):
            raise ValueError("invalid book id")
        book_id = int(book_id_text)

        convert_root = os.path.realpath(CONF["convert_path"])
        if os.path.dirname(convert_root) == convert_root:
            raise ValueError("conversion output root cannot be the filesystem root")
        new_path = os.path.realpath(
            os.path.join(
                convert_root,
                "book-%s-%s.%s" % (book_id, int(time.time()), new_fmt),
            )
        )
        # Keep the normalized-prefix guard inline: CodeQL recognizes this form
        # as a path-injection barrier before the open/remove sinks below.
        if not new_path.startswith(convert_root + os.sep):
            raise ValueError("conversion output path escapes configured root")

        progress_file = ConvertService().get_path_progress(book_id)
        logging.info("convert book: %s => %s, progress: %s" % (fpath, new_path, progress_file))

        title = book.get("title", "Unknown Title")
        if len(title) > 20:
            title = title[0:19] + "..."
        service_item = f"[{book_id}]{title}"
        task = BackgroundService().add_task(BackgroundTask.SERVICE_TYPE_CONVERT, service_item, book_id=book_id)
        ok = ConvertService().do_ebook_convert(fpath, new_path, progress_file, book=book)
        if task:
            BackgroundService().complete_task(task.id)
        if not ok:
            self.add_msg(user_id, "danger", "[%s]文件格式转换失败！请查看日志，或前往项目ISSUE页面反馈" % service_item)
            return

        with open(new_path, "rb") as f:
            self.db.add_format(book_id, new_fmt, f, index_is_id=True)
            logging.info("added new book: %s", new_path)

        # add_format copied the result into Calibre. Update that stored copy before deleting the temporary conversion.
        try:
            from calibre.ebooks.metadata.meta import set_metadata

            mi = self.db.get_metadata(book_id, index_is_id=True)
            if mi:
                if mi.title:
                    mi.title_sort = utils.super_strip(mi.title)
                if mi.authors:
                    mi.author_sort = utils.super_strip(mi.authors[0])

                cover_data = self.db.cover(book_id, index_is_id=True)
                if cover_data:
                    mi.cover_data = ("jpeg", cover_data)

                fmt_path = self.db.format_abspath(book_id, new_fmt, index_is_id=True)
                if fmt_path and os.path.exists(fmt_path):
                    with open(fmt_path, "rb+") as stream:
                        set_metadata(stream, mi, stream_type=new_fmt)
                    logging.info(f"[CONVERT] Metadata written to {new_fmt.upper()} for book {book_id}")
                else:
                    logging.warning(f"[CONVERT] Cannot find converted file path for book {book_id} fmt {new_fmt}")
        except Exception:
            logging.error(f"[CONVERT] Failed to write metadata after conversion for book {book_id}")
            logging.error(traceback.format_exc())

        self.add_msg(user_id, "success", _("[%s]文件格式转换成功" % service_item))
        # 清理临时文件
        os.remove(new_path)
