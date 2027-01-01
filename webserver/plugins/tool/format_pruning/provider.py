"""格式精简插件：按格式组批量清理书库中的冗余格式。"""

from webserver.plugins.tool.base import BuiltinCapabilityProvider, _manifest

# 格式组是管理员可勾选的最小单位；同一本书只会删除仍保留其他格式的目标格式。
FORMAT_GROUPS = (
    {"key": "pdf", "label": "PDF", "formats": ["PDF"]},
    {"key": "epub", "label": "EPUB", "formats": ["EPUB"]},
    {"key": "kindle", "label": "AZW3 / MOBI", "formats": ["AZW3", "MOBI"]},
    {"key": "txt", "label": "TXT", "formats": ["TXT"]},
    {"key": "docx", "label": "DOCX", "formats": ["DOCX"]},
)
FORMAT_GROUP_KEYS = tuple(group["key"] for group in FORMAT_GROUPS)
_FORMAT_GROUP_MAP = {group["key"]: group for group in FORMAT_GROUPS}


class FormatPruningError(ValueError):
    """格式精简参数或业务校验错误（消息已面向用户）。"""


def list_format_groups():
    """返回前端渲染所需的格式组副本。"""
    return [{"key": group["key"], "label": group["label"], "formats": list(group["formats"])} for group in FORMAT_GROUPS]


def normalize_groups(groups):
    """校验并归一化管理员选择的格式组；禁止一次选中全部格式组。"""
    if not isinstance(groups, (list, tuple)):
        raise FormatPruningError("参数错误：groups 必须是数组")
    selected = []
    for item in groups:
        key = str(item or "").strip().lower()
        if key not in _FORMAT_GROUP_MAP:
            raise FormatPruningError("未知的格式组：%s" % item)
        if key not in selected:
            selected.append(key)
    if not selected:
        raise FormatPruningError("请至少选择一个要清理的格式组")
    if set(selected) == set(FORMAT_GROUP_KEYS):
        raise FormatPruningError("不能一次选择全部格式，请至少保留一种格式")
    return selected


def expand_formats(groups):
    """把格式组展开为大写格式集合。"""
    formats = []
    for key in normalize_groups(groups):
        for fmt in _FORMAT_GROUP_MAP[key]["formats"]:
            if fmt not in formats:
                formats.append(fmt)
    return formats


class FormatPruningPlugin(BuiltinCapabilityProvider):
    """管理员在专属工具箱页面触发的站点级格式清理工具。"""

    def __init__(self):
        super().__init__(
            _manifest(
                "talebook.tool.format-pruning",
                "格式精简",
                "按格式类型批量清理书库中多余的 PDF、EPUB、AZW3/MOBI、TXT、DOCX 等格式，释放存储空间。",
                ["integrations"],
                ["integrations.toolbox"],
                ["books.read", "books.write"],
                {
                    "icon": "mdi-delete-sweep-outline",
                    "manage_route": "/plugins/format-pruning",
                    "primary_action": "open",
                    "healthy_message": "格式精简工具可用",
                },
            )
        )

    def toolbox_status(self, context):
        return {"groups": list_format_groups()}


PROVIDER = FormatPruningPlugin()
