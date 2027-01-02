#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import logging
import os
import re
import signal
import sys
import threading

import tornado.httpserver
import tornado.ioloop
import tornado.log
from social_tornado.models import init_social
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from tornado import web
from tornado.options import define, options

from webserver import handlers, loader, models, social_routes
from webserver.i18n import _
from webserver.services import AsyncService


CONF = loader.get_settings()
define("host", default="", type=str, help=_("The host address on which to listen"))
define("port", default=8080, type=int, help=_("The port on which to listen."))
define(
    "path-calibre",
    default="/usr/lib/calibre",
    type=str,
    help=_("Path to calibre package."),
)
define(
    "path-resources",
    default="/usr/share/calibre",
    type=str,
    help=_("Path to calibre resources."),
)
define(
    "path-plugins",
    default="/usr/lib/calibre/calibre/plugins",
    type=str,
    help=_("Path to calibre plugins."),
)
define("path-bin", default="/usr/bin", type=str, help=_("Path to calibre binary programs."))
define(
    "with-library",
    default=CONF["with_library"],
    type=str,
    help=_("Path to the library folder"),
)
define("syncdb", default=False, type=bool, help=_("Create all tables"))
define(
    "update-config",
    default=False,
    type=bool,
    help=_("update config when system upgrade"),
)


def init_calibre():
    path = options.path_calibre
    if path not in sys.path:
        sys.path.insert(0, path)
    sys.resources_location = options.path_resources
    sys.extensions_location = options.path_plugins
    sys.executables_location = options.path_bin
    try:
        import calibre  # noqa: F401
    except Exception as e:
        import traceback

        logging.error(traceback.format_exc())
        raise ImportError(_("Can not import calibre. Please set the correct options.\n%s" % e))

    from webserver.plugins.meta.calibre.api import CalibreMetadataSourceUnavailable, ensure_calibre_metadata_plugins

    try:
        ensure_calibre_metadata_plugins()
    except CalibreMetadataSourceUnavailable as e:
        # Calibre metadata sources are optional. Keep the service available, but leave a
        # clear startup diagnostic; queries for a missing source raise the same error.
        logging.error("Calibre 元数据插件初始化失败：%s", e)
    if not options.with_library:
        sys.stderr.write(
            _("No saved library path. Use the --with-library option to specify the path to the library you want to use.")
        )
        sys.stderr.write("\n")
        sys.exit(2)


def safe_filename(filename):
    return re.sub(r"[\/\\\:\*\?\"\<\>\|]", "_", filename)  # 替换为下划线


def truncate_utf8(value, byte_limit):
    """Fit a filesystem component without splitting a UTF-8 code point."""
    return value.encode("utf-8")[:byte_limit].decode("utf-8", errors="ignore")


def truncate_calibre_name(value, char_limit, byte_limit):
    value = safe_filename(value)
    if os.name == "nt":
        value = value.encode("utf-16-le")[: 2 * char_limit].decode("utf-16-le", errors="ignore")
    return truncate_utf8(value[:char_limit], byte_limit)


# the codes is from calibre source code. just change 'ascii_filename' to 'safe_filename'
def utf8_construct_path_name(book_id, title, author):
    from calibre.db.backend import DB, WINDOWS_RESERVED_NAMES

    book_id = " (%d)" % book_id
    lm = DB.PATH_LIMIT - (len(book_id) // 2) - 2
    # Keep Calibre's character budget; separately enforce the filesystem byte limit.
    author = truncate_calibre_name(author, lm, 255)
    title = truncate_calibre_name(title.lstrip(), lm, 255 - len(book_id)).rstrip()
    if not title:
        title = "Unknown"[:lm]
    try:
        while author[-1] in (" ", "."):
            author = author[:-1]
    except IndexError:
        author = ""
    if not author:
        author = safe_filename(_("Unknown"))
    if author.upper() in WINDOWS_RESERVED_NAMES:
        author += "w"
    return "%s/%s%s" % (author, title, book_id)


def utf8_construct_file_name(book_id, title, author, extlen):
    from calibre.db.backend import DB

    extlen = max(extlen, 14)  # 14 accounts for ORIGINAL_EPUB
    lm = (DB.PATH_LIMIT - extlen - 2) // 2
    if lm < 5:
        raise ValueError("Extension length too long: %d" % extlen)
    # Reserve bytes for the extension, its dot, and the " - " separator.
    byte_limit = (255 - extlen - 4) // 2
    author = truncate_calibre_name(author, lm, byte_limit)
    title = truncate_calibre_name(title.lstrip(), lm, byte_limit).rstrip()
    if not title:
        title = "Unknown"[:lm]
    name = title + " - " + author
    while name.endswith("."):
        name = name[:-1]
    if not name:
        name = safe_filename(_("Unknown"))
    return name


def bind_utf8_book_names(cache):
    cache.backend.construct_path_name = utf8_construct_path_name
    cache.backend.construct_file_name = utf8_construct_file_name
    return


def bind_topdir_book_names(cache):
    old_construct_path_name = cache.backend.construct_path_name

    def new_construct_path_name(*args, **kwargs):
        s = old_construct_path_name(*args, **kwargs)
        ns = s[0] + "/" + s
        logging.debug("new str = %s" % ns)
        return ns

    cache.backend.construct_path_name = new_construct_path_name
    return


def build_db_engine_args(db_url):
    """Return SQLAlchemy engine kwargs appropriate for the given database URL."""
    args = {"echo": False, "pool_size": 10, "max_overflow": 20, "pool_recycle": 3600}
    if db_url.startswith("sqlite"):
        args["connect_args"] = {"check_same_thread": False, "timeout": 30}
    else:
        args["pool_pre_ping"] = True
    return args


def make_app():
    auth_db_path = CONF["user_database"]
    logging.debug("Init library with [%s]" % options.with_library)
    logging.debug("Init AuthDB  with [%s]" % auth_db_path)
    logging.debug("Init Static  with [%s]" % CONF["resource_path"])
    logging.debug("Init HTML    with [%s]" % CONF["html_path"])
    logging.debug("Init Nuxtjs  with [%s]" % CONF["nuxt_env_path"])

    if options.update_config:
        logging.info("updating configs ...")
        # 触发一次空白配置更新
        from webserver.handlers.admin import SettingsSaverLogic

        logic = SettingsSaverLogic()
        logic.update_nuxtjs_env(CONF)
        logging.info("done")
        sys.exit(0)

    # build sql session factory
    engine = create_engine(auth_db_path, **build_db_engine_args(auth_db_path))
    SessionMaker = sessionmaker(bind=engine, autoflush=True, autocommit=False)
    # ScopedSession（线程级注册表）仅供 social-auth 存储层及 models.save() 对新建对象的兜底；
    # 业务代码（handler / 后台服务）一律通过 SessionMaker 创建各自独立的 session
    ScopedSession = scoped_session(SessionMaker)
    models.bind_session(ScopedSession)
    init_social(models.Base, ScopedSession, CONF)

    if options.syncdb:
        from webserver.migrate_db import ensure_reader_identity_indexes, ensure_scanfile_indexes

        models.user_syncdb(engine)
        if not ensure_reader_identity_indexes(engine):
            sys.exit(1)
        ensure_scanfile_indexes(engine)
        logging.info("Create tables into DB")
        sys.exit(0)

    init_calibre()

    from calibre import constants as calibre_constants
    from calibre.db.legacy import LibraryDatabase
    from calibre.utils.date import fromtimestamp

    book_db = LibraryDatabase(os.path.expanduser(options.with_library))
    cache = book_db.new_api

    # hook 1: 按字母作为第一级目录，解决书库子目录太多的问题
    if CONF["BOOK_NAMES_FORMAT"].lower() == "utf8":
        bind_utf8_book_names(cache)
    else:
        bind_topdir_book_names(cache)

    # The Windows CLI still ships gui2 source, but it cannot import that module without Qt.
    if not getattr(calibre_constants, "cli_only", False):
        from calibre import gui2

        old_must_use_qt = gui2.must_use_qt

        def new_must_use_qt(headless=True):
            try:
                old_must_use_qt(headless)
            except:
                pass

        gui2.must_use_qt = new_must_use_qt

    from webserver.services.book_merge import recover_book_merges

    with SessionMaker() as session:
        recover_book_merges(cache, session)

    path = CONF["resource_path"] + "/calibre/default_cover.jpg"
    with open(path, "rb") as cover_file:
        default_cover = cover_file.read()
    app_settings = dict(CONF)
    app_settings.update(
        {
            "legacy": book_db,
            "cache": cache,
            "ScopedSession": ScopedSession,
            "SessionMaker": SessionMaker,
            "build_time": fromtimestamp(os.stat(path).st_mtime),
            "default_cover": default_cover,
        }
    )

    logging.info("Now, Running...")
    AsyncService().setup(book_db, SessionMaker)

    try:
        from sqlalchemy import inspect as sa_inspect

        if "annotation_merge_runs" in sa_inspect(engine).get_table_names():
            from webserver.services.epub_annotation_merge import reconcile_interrupted_merge_runs

            with SessionMaker() as _reconcile_session:
                reconcile_interrupted_merge_runs(_reconcile_session)
    except Exception:
        logging.exception("Failed to reconcile interrupted annotation merge runs")

    from webserver.services.audiobook import AudiobookScheduler

    AudiobookScheduler().setup(book_db, SessionMaker)

    from webserver.services.update_checker import UpdateChecker

    class _UpdateCheckerWithDB(UpdateChecker):
        pass

    checker = UpdateChecker()
    checker.set_session_maker(SessionMaker)
    checker.start_background_check()

    import mimetypes

    mimetypes.add_type("application/javascript", ".js")

    themes_path = CONF.get("themes_path", "/data/books/themes/")
    os.makedirs(themes_path, exist_ok=True)

    theme_routes = [(r"/static/themes/(.*)", web.StaticFileHandler, {"path": themes_path})]
    app = web.Application(
        theme_routes + social_routes.SOCIAL_AUTH_ROUTES + handlers.routes(),
        **app_settings,
    )
    app._engine = engine
    from webserver.services.lan_discovery import DiscoveryManager

    app.settings["discovery_manager"] = DiscoveryManager(CONF)
    _resume_pending_booksource_checks(ScopedSession)
    return app


def _resume_pending_booksource_checks(scoped_session):
    """启动时重排"已启用但上次体检未通过"的书源，让失效源被置为 enabled=False。

    书源体检服务是内存线程队列：导入时书源先标成 enabled=True + status=pending 并调度
    后台体检，但后端一旦在体检完成前重启，内存队列即丢失，这些书源会永久停在
    pending（enabled=True 却从未真正验证）。由于搜索按 enabled 过滤，这些失效源会被一起
    搜索。这里在守护线程里把它们重新入队，体检会把死源置为 enabled=False。

    仅针对 enabled=True 且 last_check_ok=False 的书源；体检完成后它们不再满足该条件，
    因此是一次性收敛，不会每次启动都重复全量体检。可用配置
    BOOKSOURCE_RESUME_PENDING_CHECK_ON_START 关闭（书源限频时按需手动触发"检测全部"）。
    """
    if not CONF.get("BOOKSOURCE_RESUME_PENDING_CHECK_ON_START", True):
        return

    import threading

    def run():
        import time

        time.sleep(3)  # 让 app 初始化与自动导入先就绪
        _enqueue_pending_booksource_checks(scoped_session)

    t = threading.Thread(target=run, daemon=True, name="booksource-resume-check")
    t.start()


def _enqueue_pending_booksource_checks(scoped_session):
    """把"已启用但上次体检未通过"的书源重新入队体检，返回入队的书源 id 列表。

    与 _resume_pending_booksource_checks 的线程封装分离，便于单测同步调用。
    """
    from webserver.handlers.booksource_admin import schedule_source_checks
    from webserver.models import BookSourceModel

    session = scoped_session()
    try:
        rows = (
            session.query(BookSourceModel.id)
            .filter(BookSourceModel.enabled.is_(True), BookSourceModel.last_check_ok.is_(False))
            .all()
        )
        pending_ids = [i for (i,) in rows]
        if not pending_ids:
            return []
        logging.info("booksource: 重排 %d 个待检测书源", len(pending_ids))
        schedule_source_checks(pending_ids)
        return pending_ids
    except Exception as e:
        logging.warning("booksource: 待检测书源重排失败: %s", e)
        return []
    finally:
        scoped_session.remove()


def get_upload_size():
    # Tornado 的 max_buffer_size 是所有接口共用的传输层上限，必须容纳最大的合法单请求。
    # 电子书分片大小和合并后的总文件大小仍由 book.py 在业务层分别校验；这里取两项配置
    # 的较大值，也避免开启分片后把书源 JSON 等非分片请求误限为单分片大小。
    from webserver.utils import parse_size_safe

    upload_size = parse_size_safe(CONF.get("MAX_UPLOAD_SIZE", "100MB"), "100MB")
    chunk_size = parse_size_safe(CONF.get("UPLOAD_CHUNK_SIZE", "4MB"), "4MB")
    return max(upload_size, chunk_size)


def setup_logging():
    # tornado 的 默认log 已在supervisor中配置为file了，这里再增加一个console的
    # 创建控制台处理程序并设置格式
    logger = logging.getLogger()
    if options.log_file_prefix:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(tornado.log.LogFormatter())
        logger.addHandler(console_handler)


def pull_email_books():
    # IMAP 拉取、附件暂存和落库都是阻塞调用，放到独立线程里跑，避免卡住事件循环。
    def worker():
        try:
            from webserver.services.email_import import EmailImportService

            EmailImportService().pull()
        except Exception:
            logging.warning("Scheduled email import could not read or update its state")

    # 用守护线程：拉取还没结束时进程也能正常退出，定时任务不会拖住重启或关停。
    threading.Thread(target=worker, name="email-import-pull", daemon=True).start()


def schedule_email_import(loop):
    # PeriodicCallback 固定绑定 IOLoop.current()，调用方要传入正在运行的事件循环。
    from webserver.services.email_import import PULL_INTERVAL_MS

    email_poll = tornado.ioloop.PeriodicCallback(pull_email_books, PULL_INTERVAL_MS)
    email_poll.start()
    loop.add_callback(pull_email_books)
    return email_poll


def main():
    tornado.options.parse_command_line()
    setup_logging()

    app = make_app()
    http_server = tornado.httpserver.HTTPServer(app, xheaders=True, max_buffer_size=get_upload_size())
    http_server.listen(options.port, options.host)
    loop = tornado.ioloop.IOLoop.current()
    schedule_email_import(loop)
    manager = app.settings["discovery_manager"]
    # HTTP 开始监听后，由同一个 IOLoop 管理发现服务的启动和关闭。
    loop.add_callback(manager.start)

    async def shutdown():
        http_server.stop()
        await manager.close()
        loop.stop()

    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        if not stopping:
            stopping = True
            loop.add_callback_from_signal(shutdown)

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, stop)
    try:
        loop.start()
    finally:
        # 事件循环异常退出时也要释放发现服务占用的资源。
        loop.run_sync(manager.close)


if __name__ == "__main__":
    sys.path.append(os.path.dirname(__file__))
    sys.exit(main())
