import os

from webserver.plugins.runtime.domains import ToolOutput, ToolReport
from webserver.plugins.runtime.protocol import UpstreamError

from . import epub_merge
from .base import TextTransformPlugin, _manifest


class EpubMergeTransformPlugin(TextTransformPlugin):
    minimum_sources = 2
    admin_only = True
    preview_contains_content = False
    output_modes = ("new",)
    new_book_suffix = "（合并版）"
    preview_timeout = 120
    apply_timeout = 600

    def __init__(self):
        super().__init__(
            _manifest(
                "talebook.tool.epub-merge",
                "EPUB 合并",
                "按指定顺序合并书库中的 EPUB 并另存为新书。",
                ["integrations"],
                ["integrations.tool"],
                ["books.read", "books.write"],
                {
                    "icon": "mdi-book-multiple",
                    "manage_route": "/plugins/epub-merge",
                    "primary_action": "open",
                    "healthy_message": "EPUB 合并工具可用",
                },
            ),
            {"EPUB"},
        )

    def tool_input(self, params, book):
        title = params.get("title", "")
        if not isinstance(title, str) or any(ord(char) < 32 for char in title):
            raise UpstreamError("请输入有效的新书标题")
        return {"title": title.strip() or (book.get("title") or "EPUB") + self.new_book_suffix}

    def describe(self):
        return {"default_title_suffix": self.new_book_suffix}

    def audit_fields(self, tool_input):
        return {"book_ids": [source["id"] for source in tool_input["sources"]]}

    def book_updates(self, output):
        return {"title": output["title"]}

    def new_book_title_suffix(self, output):
        # The full title is already written into the EPUB package.
        return ""

    def preview(self, src, context):
        try:
            books = epub_merge.preview(src["sources"])
        except epub_merge.EpubMergeError as exc:
            raise UpstreamError(str(exc)) from exc
        return ToolReport.from_dict({"books": books, "title": src["title"]})

    def apply(self, src, out_dir, context):
        path = os.path.join(out_dir, "merged.epub")
        try:
            epub_merge.merge(src["sources"], path, src["title"])
        except epub_merge.EpubMergeError as exc:
            raise UpstreamError(str(exc)) from exc
        return ToolOutput.from_dict({"path": path, "format": "EPUB", "title": src["title"]})


PROVIDER = EpubMergeTransformPlugin()
