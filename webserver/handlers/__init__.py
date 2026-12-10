#!/usr/bin/python
# -*- coding: UTF-8 -*-
import logging
import os


def routes():
    from webserver.webdav import handler as webdav

    from . import (
        admin,
        annotations,
        audiobook,
        book,
        booksource_admin,
        captcha,
        comic,
        files,
        kosync,
        meta,
        network_comic,
        network_library,
        opds,
        plugin_exec,
        plugins,
        reading_progress,
        scan,
        theme,
        upgrade,
        user,
    )

    routes = []
    routes += admin.routes()
    routes += upgrade.routes()
    routes += scan.routes()
    routes += opds.routes()
    routes += book.routes()
    routes += reading_progress.routes()
    routes += annotations.routes()
    routes += kosync.routes()
    routes += comic.routes()
    routes += user.routes()
    routes += meta.routes()
    routes += booksource_admin.routes()
    routes += network_library.routes()
    routes += network_comic.routes()
    routes += audiobook.routes()
    routes += plugins.routes()
    routes += plugin_exec.routes()
    captcha_routes = captcha.routes()
    routes += captcha_routes
    logging.info("CAPTCHA routes registered: %s", [r[0] for r in captcha_routes])
    routes += theme.routes()  # 必须在 files.routes() 之前，否则静态 catch-all 会拦截 /api/themes/*
    routes += webdav.routes()  # 必须在 files.routes() 之前，否则静态 catch-all 会拦截 /books/*
    if os.environ.get("TALEBOOK_UPGRADE_MODE") == "dev":
        from . import swagger

        routes += swagger.routes(list(routes))
    routes += files.routes()
    return routes
