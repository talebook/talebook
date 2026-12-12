import json
import os
import time
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from social_sqlalchemy.storage import SQLAlchemyMixin
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.schema import CreateTable
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, create_signed_value

from webserver import loader, main, models
from webserver.handlers.admin import AdminInstall, AdminSettings, AdminUsers
from webserver.handlers.user import SignUp, SiteLocale
from webserver.migrate_db import compare_and_migrate


READERS = models.Reader.__table__


@pytest.fixture
def sqlite_engine(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'users.db').as_posix()}")
    yield engine
    engine.dispose()


def assert_duplicate_rejected(engine, **values):
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(READERS.insert().values(**values))


def create_legacy_readers(engine, rows, collation=None):
    with engine.begin() as connection:
        # CREATE TABLE alone omits the model's separately declared indexes.
        connection.execute(CreateTable(READERS))
        if collation:
            connection.exec_driver_sql(
                f"ALTER TABLE readers MODIFY username VARCHAR(200) CHARACTER SET utf8mb4 COLLATE {collation}"
            )
        connection.execute(READERS.insert(), rows)


@pytest.mark.parametrize("engine_fixture", ["sqlite_engine", "mysql_engine"])
def test_new_database_enforces_each_index_and_allows_missing_values(request, engine_fixture):
    engine = request.getfixturevalue(engine_fixture)
    models.user_syncdb(engine)
    with engine.begin() as connection:
        connection.execute(READERS.insert(), [{"username": "reader", "email": "r@example.com"}])
        connection.execute(READERS.insert(), [{"username": None, "email": None}] * 2)
    assert_duplicate_rejected(engine, username="reader", email="different@example.com")
    assert_duplicate_rejected(engine, username="different", email="r@example.com")


def test_social_profile_update_preserves_assigned_username_when_taken(sqlite_engine):
    models.user_syncdb(sqlite_engine)
    with sessionmaker(bind=sqlite_engine).begin() as session:
        existing = models.Reader(username="provider_name")
        social = models.Reader(username="provider_name2")
        session.add_all([existing, social])
        session.flush()

        info = SimpleNamespace(extra_data={"username": "provider_name"})
        social.check_and_update(info)
        assert social.username == "provider_name2"

        info.extra_data["username"] = "new_provider_name"
        social.check_and_update(info)
        assert social.username == "new_provider_name"


def test_legacy_database_upgrades_twice(sqlite_engine):
    create_legacy_readers(sqlite_engine, [{"id": 3, "username": "reader", "email": "r@example.com"}])
    assert compare_and_migrate(sqlite_engine)
    assert compare_and_migrate(sqlite_engine)
    assert_duplicate_rejected(sqlite_engine, username="reader")
    assert_duplicate_rejected(sqlite_engine, email="r@example.com")
    with sqlite_engine.connect() as connection:
        assert connection.execute(select(READERS.c.id)).scalars().all() == [3]


def test_syncdb_stops_on_legacy_duplicates_and_can_be_retried(sqlite_engine, monkeypatch):
    create_legacy_readers(sqlite_engine, [{"id": 1, "email": "r@example.com"}, {"id": 2, "email": "r@example.com"}])
    monkeypatch.setitem(main.CONF, "user_database", str(sqlite_engine.url))
    monkeypatch.setattr(main.options, "syncdb", True)
    monkeypatch.setattr(main, "init_social", lambda *_: None)
    monkeypatch.setattr(models, "bind_session", lambda _: None)

    with pytest.raises(SystemExit) as failure:
        main.make_app()
    assert failure.value.code == 1
    with sqlite_engine.begin() as connection:
        connection.execute(READERS.update().where(READERS.c.id == 2).values(email=None))

    with pytest.raises(SystemExit) as success:
        main.make_app()
    assert success.value.code == 0
    assert_duplicate_rejected(sqlite_engine, email="r@example.com")


def test_legacy_conflicts_preserve_accounts_and_relationships(sqlite_engine, caplog):
    with sqlite_engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE readers (id INTEGER PRIMARY KEY, username VARCHAR(200) COLLATE NOCASE, email VARCHAR(200))"
        )
        connection.exec_driver_sql("INSERT INTO readers VALUES (4, 'reader', ''), (7, 'Reader', '')")
        connection.exec_driver_sql("CREATE TABLE reader_notes (reader_id INTEGER REFERENCES readers(id), note TEXT)")
        connection.exec_driver_sql("INSERT INTO reader_notes VALUES (7, 'keep this note')")

    assert not compare_and_migrate(sqlite_engine)
    assert "Duplicate values in readers.username" in caplog.text
    assert "Duplicate values in readers.email" in caplog.text
    assert "(4, 7, 2)" in caplog.text
    assert "Keep the reader IDs" in caplog.text
    assert inspect(sqlite_engine).get_indexes("readers") == []
    with sqlite_engine.begin() as connection:
        assert connection.execute(text("SELECT id, username, email FROM readers ORDER BY id")).all() == [
            (4, "reader", ""),
            (7, "Reader", ""),
        ]
        connection.exec_driver_sql("UPDATE readers SET username = 'reader2', email = NULL WHERE id = 7")

    assert compare_and_migrate(sqlite_engine)
    assert_duplicate_rejected(sqlite_engine, username="READER")
    with sqlite_engine.connect() as connection:
        assert connection.execute(text("SELECT reader_id, note FROM reader_notes")).all() == [(7, "keep this note")]


@pytest.fixture
def mysql_engine():
    test_url = os.environ.get("TALEBOOK_TEST_MYSQL_URL")
    if not test_url:
        pytest.skip("set TALEBOOK_TEST_MYSQL_URL to a MySQL 8 test server with CREATE DATABASE permission")
    url = make_url(test_url)
    database = f"talebook_reader_test_{uuid4().hex}"
    server = create_engine(url)
    with server.begin() as connection:
        connection.exec_driver_sql(f"CREATE DATABASE {database} CHARACTER SET utf8mb4")
    engine = create_engine(url.set(database=database))
    try:
        yield engine
    finally:
        engine.dispose()
        with server.begin() as connection:
            connection.exec_driver_sql(f"DROP DATABASE {database}")
        server.dispose()


@pytest.mark.parametrize(
    "collation, first, second, conflicts",
    [
        ("utf8mb4_unicode_ci", "Cafe ", "CAFÉ", True),
        ("utf8mb4_0900_ai_ci", "Cafe ", "CAFÉ", False),
        ("utf8mb4_0900_ai_ci", "Cafe", "CAFÉ", True),
        ("utf8mb4_0900_as_cs", "Cafe", "CAFÉ", False),
    ],
)
def test_mysql_preflight_matches_full_column_index(mysql_engine, collation, first, second, conflicts):
    create_legacy_readers(
        mysql_engine,
        [{"id": 1, "username": first}, {"id": 2, "username": second}],
        collation=collation,
    )
    assert compare_and_migrate(mysql_engine) == (not conflicts)
    if conflicts:
        assert inspect(mysql_engine).get_indexes("readers") == []
        with mysql_engine.begin() as connection:
            connection.execute(READERS.update().where(READERS.c.id == 2).values(username="different"))
    assert compare_and_migrate(mysql_engine)
    with mysql_engine.connect() as connection:
        assert connection.execute(select(READERS.c.id).order_by(READERS.c.id)).scalars().all() == [1, 2]
    assert_duplicate_rejected(mysql_engine, username=first)
    if conflicts:
        assert_duplicate_rejected(mysql_engine, username=second)
    with mysql_engine.begin() as connection:
        connection.execute(READERS.update().where(READERS.c.id == 1).values(email="r@example.com"))
    assert_duplicate_rejected(mysql_engine, email="r@example.com")


class TestReaderIdentityEndpoints(AsyncHTTPTestCase):
    def get_app(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        models.user_syncdb(engine)
        self.session_maker = sessionmaker(bind=engine)
        scoped = scoped_session(self.session_maker)
        self.addCleanup(scoped.remove)
        self.enterContext(patch.object(models.Base, "_session", create=True))
        self.enterContext(patch.object(SQLAlchemyMixin, "_session"))
        self.enterContext(patch.object(SQLAlchemyMixin, "_save_instance"))
        models.bind_session(scoped)
        with self.session_maker.begin() as session:
            session.add(models.Reader(id=1, username="existing", email="r@example.com", admin=True))

        self.conf = loader.get_settings()
        self.enterContext(
            patch.dict(self.conf, {"ALLOW_REGISTER": True, "DEMO_MODE": False, "INVITE_MODE": False, "installed": True})
        )
        self.enterContext(patch("webserver.handlers.user.check_captcha", return_value=(True, "")))
        self.mail = self.enterContext(patch.object(SignUp, "send_active_email"))
        self.cookie_secret = "fixture-secret"
        return Application(
            [
                (r"/api/user/sign_up", SignUp),
                (r"/api/admin/users", AdminUsers),
                (r"/api/admin/install", AdminInstall),
                (r"/api/admin/settings", AdminSettings),
                (r"/api/site/locale", SiteLocale),
            ],
            SessionMaker=self.session_maker,
            legacy=SimpleNamespace(new_api=None),
            build_time=0,
            default_cover=None,
            cookie_secret=self.cookie_secret,
        )

    def admin_cookie(self):
        cookies = {"user_id": "1", "lt": str(int(time.time()))}
        return "; ".join(
            f"{name}={create_signed_value(self.cookie_secret, name, value).decode()}" for name, value in cookies.items()
        )

    def post_account(self, username, email, *, endpoint="/api/user/sign_up"):
        headers = {}
        fields = {"username": username, "email": email, "password": "Passw0rd!", "nickname": "Reader"}
        if endpoint == "/api/admin/users":
            fields["name"] = "Reader"
            body = json.dumps(fields)
            headers["Cookie"] = self.admin_cookie()
        else:
            fields["title"] = "My library"
            body = urlencode(fields)
        response = self.fetch(endpoint, method="POST", body=body, headers=headers)
        assert response.code == 200
        return json.loads(response.body)["err"]

    def test_signup_rejects_duplicate_username(self):
        assert self.post_account("Existing", "new@example.com") == "params.username.exist"
        self.mail.assert_not_called()

    def test_signup_rejects_duplicate_email(self):
        assert self.post_account("new_reader", "r@example.com") == "params.email.exist"
        self.mail.assert_not_called()

    def test_signup_handles_duplicate_at_save_after_rollback(self):
        original_check = models.Reader.identity_conflict

        def race_check(session, **values):
            # The second, real lookup requires the failed transaction to have been rolled back.
            return None if check.call_count == 1 else original_check(session, **values)

        with patch.object(models.Reader, "identity_conflict", side_effect=race_check) as check:
            assert self.post_account("new_reader", "r@example.com") == "params.email.exist"
            assert check.call_count == 2
        self.mail.assert_not_called()
        assert self.post_account("new_reader", "new@example.com") == "ok"
        self.mail.assert_called_once()

    def test_admin_creation_rejects_duplicate_fields(self):
        endpoint = "/api/admin/users"
        assert self.post_account("existing", "new@example.com", endpoint=endpoint) == "params.user.exist"
        assert self.post_account("new_reader", "r@example.com", endpoint=endpoint) == "params.email.exist"

    def test_admin_updates_permissions_without_changing_identity(self):
        with self.session_maker.begin() as session:
            session.add(models.Reader(id=2, username="other", email="other@example.com"))
        response = self.fetch(
            "/api/admin/users",
            method="POST",
            headers={"Cookie": self.admin_cookie()},
            body=json.dumps({"id": 2, "permission": "D", "username": "existing", "email": "r@example.com"}),
        )
        assert response.code == 200
        assert json.loads(response.body)["err"] == "ok"
        with self.session_maker() as session:
            reader = session.get(models.Reader, 2)
            assert not reader.can_delete()
            assert (reader.username, reader.email) == ("other", "other@example.com")

    def test_install_rejects_another_accounts_email(self):
        self.conf["installed"] = False
        assert self.post_account("new_admin", "r@example.com", endpoint="/api/admin/install") == "params.email.exist"

    def isolate_settings_files(self):
        settings_dir = Path(self.enterContext(TemporaryDirectory()))
        self.conf["settings_path"] = str(settings_dir)
        self.conf["nuxt_env_path"] = str(settings_dir / ".env")
        self.enterContext(patch.object(loader.SettingsLoader, "set_store_path", return_value=str(settings_dir)))
        return settings_dir / "auto.py"

    def get_site_locale(self):
        response = self.fetch("/api/site/locale")
        assert response.code == 200
        assert response.headers["Cache-Control"] == "no-store"
        return json.loads(response.body)["site_default_locale"]

    def test_install_persists_default_site_locale(self):
        settings_file = self.isolate_settings_files()
        self.conf["installed"] = False
        fields = {"username": "new_admin", "password": "Passw0rd!", "email": "new@example.com", "title": "Books"}

        response = self.fetch("/api/admin/install", method="POST", body=urlencode(fields | {"site_default_locale": "xx"}))
        assert json.loads(response.body)["err"] == "params.site_default_locale"
        assert not settings_file.exists()
        response = self.fetch("/api/admin/install", method="POST", body=urlencode(fields | {"site_default_locale": "en-US"}))
        assert json.loads(response.body)["err"] == "ok"
        assert run_path(str(settings_file))["settings"]["site_default_locale"] == "en-US"
        assert self.get_site_locale() == "en-US"

    def test_upgrade_loads_old_settings_and_persists_site_locale(self):
        settings_file = self.isolate_settings_files()
        legacy = {"installed": True, "site_title": "Existing library"}
        settings_file.write_text(f"settings = {legacy!r}\n", encoding="utf-8")
        with patch.dict("sys.modules", {"auto": SimpleNamespace(**run_path(str(settings_file))), "manual": None}):
            self.conf.update(loader.SettingsLoader())
            self.conf["settings_path"] = str(settings_file.parent)
            self.conf["nuxt_env_path"] = str(settings_file.with_name(".env"))
            headers = {"Cookie": self.admin_cookie()}

            assert self.get_site_locale() == ""
            response = self.fetch("/api/admin/settings", headers=headers)
            assert json.loads(response.body)["settings"]["site_default_locale"] == ""

            response = self.fetch(
                "/api/admin/settings", method="POST", headers=headers, body='{"site_default_locale":"ru-RU"}'
            )
            assert json.loads(response.body)["err"] == "ok"
            assert self.get_site_locale() == "ru-RU"
            persisted = run_path(str(settings_file))["settings"]
            assert persisted["site_default_locale"] == "ru-RU"
            assert persisted["site_title"] == legacy["site_title"]

            response = self.fetch("/api/admin/settings", method="POST", headers=headers, body='{"site_default_locale":null}')
            assert json.loads(response.body)["err"] == "params.site_default_locale"
            assert run_path(str(settings_file))["settings"] == persisted
