"""Build a CBZ from the primary reading order of a single-image-per-page EPUB."""

import zipfile

from webserver.services.comic_archive import (
    MAX_COMIC_PAGE_BYTES,
    ComicArchiveError,
    comic_image_extension,
)
from webserver.services.media_analysis import (
    MAX_ARCHIVE_UNCOMPRESSED_BYTES,
    open_epub_archive,
    read_epub_image_spine,
)


def write_epub_as_cbz(source_path, target_path, report_progress=None):
    with open_epub_archive(source_path) as source:
        pages, reason = read_epub_image_spine(source)
        if not pages:
            if reason in ("page_limit", "spine_limit"):
                raise ComicArchiveError("epub.page_limit", "EPUB 页面数量或页面文档大小超过转换上限")
            raise ComicArchiveError("epub.not_image_spine", "EPUB 的每个主阅读页必须对应一张可提取的图片")
        if sum(page.file_size for page in pages) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise ComicArchiveError("comic.archive_size", "CBZ 图片总体积超过在线阅读上限")

        # Preserve original image bytes and avoid recompression in the staged archive.
        with zipfile.ZipFile(target_path, "w", compression=zipfile.ZIP_STORED) as target:
            for number, page in enumerate(pages, start=1):
                try:
                    if page.file_size > MAX_COMIC_PAGE_BYTES:
                        raise ComicArchiveError("comic.page_size", "漫画单页体积超过在线阅读上限")
                    data = source.read(page)
                    extension = comic_image_extension(data)
                except ComicArchiveError as err:
                    raise ComicArchiveError(err.code, "第 %d 页：%s" % (number, err.message)) from err
                except (RuntimeError, OSError, zipfile.BadZipFile) as err:
                    raise ComicArchiveError("epub.corrupt_image", "第 %d 页图片无法读取或已损坏" % number) from err
                target.writestr(f"{number:04d}{extension}", data)
                if report_progress:
                    report_progress(number, len(pages))
