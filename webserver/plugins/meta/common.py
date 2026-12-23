"""元数据插件共用的解析工具。"""

import datetime
import re
import unicodedata

from webserver.i18n import _

# 书名里的版本/册数后缀，例如「（全两册）」「(修订版)」。查询与候选比较共用同一套规则。
_TITLE_SUFFIX_PATTERN = re.compile(r"[(（].*")
# 人名里的国籍、朝代等标记，例如「[美]」「（法）」。
_PERSON_NOISE_PATTERN = re.compile(r"\[[^\]]*\]|【[^】]*】|\([^)]*\)|（[^）]*）")
_NON_WORD_PATTERN = re.compile(r"[\W_]+")

# 信息源缺少作者时给出的占位值，这类作者不参与一致性校验。
PLACEHOLDER_AUTHORS = frozenset({"佚名", "未知", "未详", "无名氏", "unknown", "anonymous", "n/a"})


def title_without_suffix(title):
    """去掉书名的括号后缀，用于检索与候选比较。"""
    return _TITLE_SUFFIX_PATTERN.sub("", str(title or "")).strip()


def normalize_text(value):
    """NFKC 归一化后去掉空白与标点，并折叠大小写。"""
    return _NON_WORD_PATTERN.sub("", unicodedata.normalize("NFKC", str(value or ""))).casefold()


def normalize_title(title):
    """书名归一化：去括号后缀后按 normalize_text 处理。"""
    return normalize_text(title_without_suffix(title))


def normalize_person(name):
    """人名归一化：去掉国籍等标记后按 normalize_text 处理。"""
    return normalize_text(_PERSON_NOISE_PATTERN.sub("", str(name or "")))


def normalize_isbn(isbn):
    """ISBN 归一化：只保留数字与校验位 X，便于比较带连字符的写法。"""
    return re.sub(r"[^0-9X]", "", str(isbn or "").upper())


def author_keys(authors):
    """把作者列表归一化成可比较的集合；占位作者视为未提供。"""
    keys = {normalize_person(author) for author in (authors or ())}
    return {key for key in keys if key and key not in PLACEHOLDER_AUTHORS}


def authors_overlap(left, right):
    """两个作者集合是否指向同一个人，容忍「马尔克斯」与「加西亚·马尔克斯」这类写法。"""
    for a in left:
        for b in right:
            if a == b or (len(a) > 1 and len(b) > 1 and (a in b or b in a)):
                return True
    return False


def str2date(s):
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m", _("%Y年"), _("%Y年%m月"), _("%Y年%m月%d日"), "%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).replace(tzinfo=datetime.timezone.utc)
        except Exception:
            continue
    return None
