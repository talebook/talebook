# -*- coding: utf-8 -*-
"""EPUB 结构修复插件：单书走书籍工具契约，批量由管理员工具箱后台任务处理。"""

import os
import shutil

from webserver.plugins.runtime.domains import ToolOutput, ToolReport
from webserver.plugins.runtime.protocol import UpstreamError

from ..base import TextTransformPlugin, _manifest
from .repair_lib import EpubRepairError, inspect_epub, repair_epub


def reconverter_available():
    return bool(shutil.which("ebook-convert"))


class EpubRepairTransformPlugin(TextTransformPlugin):
    """检测并修复 EPUB 结构；支持另存新书或覆盖原书（由平台负责备份与回滚）。"""

    # 结构修复只面向管理员：预览、执行与批量接口都要求管理员身份。
    admin_only = True

    def __init__(self):
        super().__init__(
            _manifest(
                "talebook.tool.epub-repair",
                "EPUB 结构修复",
                "检测并修复 EPUB 的失效目录链接、缺失 manifest 条目、未引用资源、垃圾文件与文本编码，支持覆盖前自动备份（写回失败自动回滚）或另存新书。",
                ["integrations"],
                ["integrations.tool"],
                ["books.read", "books.write"],
                {
                    "icon": "mdi-book-wrench-outline",
                    "manage_route": "/plugins/epub-repair",
                    "primary_action": "open",
                    "healthy_message": "EPUB 结构修复工具可用",
                },
            ),
            {"EPUB"},
        )

    output_modes = ("new", "overwrite")
    new_book_suffix = "（结构修复版）"
    # 预览只返回结构报告，不返回正文内容。
    preview_contains_content = False
    preview_timeout = 120
    apply_timeout = 300

    def describe(self):
        return {
            "force_reconvert_available": reconverter_available(),
            "output_modes": list(self.output_modes),
            "new_book_suffix": self.new_book_suffix,
        }

    def tool_input(self, params, book):
        return {"force_reconvert": bool((params or {}).get("force_reconvert"))}

    def audit_fields(self, tool_input):
        return {"force_reconvert": bool(tool_input.get("force_reconvert"))}

    def book_updates(self, output):
        # 结构修复不改变 OPF 元数据，写回后无需同步书名/作者/语言。
        return {}

    def preview(self, src, context):
        path, _fmt = self._path(src, self.supported_formats)
        return ToolReport.from_dict(inspect_epub(path))

    def apply(self, src, out_dir, context):
        if not out_dir:
            raise UpstreamError("Transform output directory is required")
        path, fmt = self._path(src, self.supported_formats)
        out_path = os.path.join(out_dir, "repaired.epub")
        try:
            report = repair_epub(path, out_path, force_reconvert=bool(src.get("force_reconvert")))
        except EpubRepairError as err:
            raise UpstreamError(str(err)) from err
        return ToolOutput.from_dict({"path": out_path, "format": fmt, "report": report, **report})


PROVIDER = EpubRepairTransformPlugin()
