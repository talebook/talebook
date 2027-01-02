#!/usr/bin/python
# -*- coding: UTF-8 -*-
import logging


def routes():
    from webserver.handlers import book_versions
    from webserver.webdav import handler as webdav

    from . import (
        admin,
        annotation_merge,
        annotations,
        assistant,
        audiobook,
        audiobook_studio,
        book,
        book_health,
        book_lists,
        book_review,
        booksource_admin,
        captcha,
        comic,
        epub_repair,
        files,
        format_pruning,
        kobo,
        koreader,
        kosync,
        library_maintenance,
        mcp,
        meta,
        metadata_snapshots,
        network_comic,
        network_library,
        opds,
        plugin_exec,
        plugins,
        privacy,
        reading_progress,
        scan,
        share,
        smart_shelves,
        theme,
        upgrade,
        user,
        wap,
    )

    routes = []
    routes += admin.routes()
    routes += upgrade.routes()
    routes += scan.routes()
    routes += opds.routes()
    routes += book.routes()
    routes += book_lists.routes()
    routes += share.routes()
    routes += reading_progress.routes()
    routes += annotations.routes()
    routes += book_review.routes()
    routes += annotation_merge.routes()
    routes += book_versions.routes()
    routes += kosync.routes()
    routes += comic.routes()
    routes += epub_repair.routes()
    routes += user.routes()
    routes += wap.routes()
    routes += meta.routes()
    routes += booksource_admin.routes()
    routes += koreader.routes()
    routes += kobo.routes()
    routes += network_library.routes()
    routes += network_comic.routes()
    routes += audiobook.routes()
    routes += audiobook_studio.routes()
    routes += plugins.routes()
    routes += plugin_exec.routes()
    routes += format_pruning.routes()
    routes += assistant.routes()
    routes += smart_shelves.routes()
    routes += book_health.routes()
    routes += metadata_snapshots.routes()
    routes += privacy.routes()
    routes += library_maintenance.routes()
    captcha_routes = captcha.routes()
    routes += captcha_routes
    logging.info("CAPTCHA routes registered: %s", [r[0] for r in captcha_routes])
    routes += theme.routes()  # 必须在 files.routes() 之前，否则静态 catch-all 会拦截 /api/themes/*
    routes += mcp.routes()  # 必须在 files.routes() 之前，否则静态 catch-all 会拦截 /api/mcp/*
    routes += webdav.routes()  # 必须在 files.routes() 之前，否则静态 catch-all 会拦截 /books/*
    routes += files.routes()
    return routes
