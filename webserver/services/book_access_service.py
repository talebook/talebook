#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""匿名（游客）访问书籍内容的统一判定入口。

分享链接授权优先于站点的访客开关；没有分享授权时沿用 Talebook 原有的
ALLOW_GUEST_READ / ALLOW_GUEST_DOWNLOAD 配置。
"""

from typing import Optional

from webserver import loader
from webserver.services.book_share_service import BookShareService


CONF = loader.get_settings()


class BookAccessService:
    @staticmethod
    def share_link_enabled() -> bool:
        return bool(CONF.get("ENABLE_SHARE_LINK", True))

    @staticmethod
    def _share_allows(handler, book_id: Optional[int], permission: str) -> bool:
        if not BookAccessService.share_link_enabled():
            return False
        if book_id is None:
            return BookShareService.any_grant(handler, permission=permission)
        share = BookShareService.granted_share(handler, book_id)
        return share is not None and bool(getattr(share, permission))

    @staticmethod
    def share_read_granted(handler, book_id=None) -> bool:
        return BookAccessService._share_allows(handler, book_id, "allow_read")

    @staticmethod
    def share_any_read_granted(handler) -> bool:
        return BookAccessService._share_allows(handler, None, "allow_read")

    @staticmethod
    def share_download_granted(handler, book_id) -> bool:
        return book_id is not None and BookAccessService._share_allows(handler, book_id, "allow_download")

    @staticmethod
    def guest_read_source(handler, book_id: Optional[int] = None) -> Optional[str]:
        if BookAccessService.share_read_granted(handler, book_id):
            return "share"
        if CONF.get("ALLOW_GUEST_READ", False):
            return "global"
        return None

    @staticmethod
    def guest_read_allowed(handler, book_id: Optional[int] = None) -> bool:
        return BookAccessService.guest_read_source(handler, book_id) is not None

    @staticmethod
    def guest_download_allowed(handler, book_id: Optional[int] = None) -> bool:
        if BookAccessService.share_download_granted(handler, book_id):
            return True
        return bool(CONF.get("ALLOW_GUEST_DOWNLOAD", False))
