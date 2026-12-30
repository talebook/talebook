import json
from unittest import mock

from tests.test_main import (
    BID_EPUB,
    TestWithAdminUser,
    TestWithUserLogin,
    enabled_builtin_plugin,
    get_db,
    temporary_book_scope,
)
from tests.test_main import setUpModule as init
from webserver import loader
from webserver.models import (
    PluginConnection,
    PluginDefinition,
    PluginEntityMatch,
    PluginInstallation,
    PluginPermission,
    PluginRun,
    PluginRunItem,
    PluginSecret,
    Reader,
)
from webserver.plugins.combo.weread import WereadProvider
from webserver.plugins.runtime import (
    BookMetadata,
    MetadataQuery,
    Page,
    Review,
    SourceBook,
    UpstreamAuthError,
    UpstreamRateLimitError,
)
from webserver.services.plugin_runtime import REGISTRY, grant_declared_permissions_if_missing


def setUpModule():
    init()


class OrdinaryUserMixin:
    """让普通用户 API 测试真的以非管理员身份执行。"""

    def setUp(self):
        super().setUp()
        session = get_db()
        user = session.get(Reader, 1)
        self._original_admin = bool(user.admin)
        user.admin = False
        session.commit()

    def tearDown(self):
        session = get_db()
        user = session.get(Reader, 1)
        user.admin = self._original_admin
        session.commit()
        super().tearDown()


class TestPluginsApi(TestWithAdminUser):
    def _enable_plugin_for_test(self, plugin_key):
        self.json("/api/admin/plugins")
        session = get_db()
        installation = session.query(PluginInstallation).filter(PluginInstallation.plugin_key == plugin_key).one()
        previous = bool(installation.enabled)
        installation.enabled = True
        grant_declared_permissions_if_missing(session, installation, 1)
        session.commit()

        def restore():
            cleanup = get_db()
            cleanup.query(PluginInstallation).filter(PluginInstallation.plugin_key == plugin_key).update(
                {PluginInstallation.enabled: previous}
            )
            cleanup.commit()

        self.addCleanup(restore)

    def test_catalog_bootstraps_builtin_capabilities_without_excluded_sources(self):
        data = self.json("/api/admin/plugins")

        self.assertEqual(data["err"], "ok")
        definitions = {item["plugin_key"]: item for item in data["definitions"]}
        self.assertNotIn("talebook.meta.builtin", definitions)
        self.assertNotIn("talebook.meta.embedded-file", definitions)
        self.assertNotIn("talebook.meta.book-source", definitions)
        self.assertNotIn("talebook.meta.calibre-provider-bridge", definitions)
        self.assertNotIn("talebook.meta.ai", definitions)
        self.assertFalse(any(plugin_key.startswith("talebook.mock.") for plugin_key in definitions))
        self.assertIn("talebook.source.opds", definitions)
        self.assertIn("talebook.source.legado", definitions)
        self.assertIn("metadata.lookup", definitions["talebook.source.legado"]["capabilities"])
        self.assertEqual(definitions["talebook.meta.calibre"]["connection_owners"], ["instance"])
        payload = json.dumps(data, ensure_ascii=False).lower()
        self.assertNotIn("calibre content server", payload)
        self.assertNotIn("calibre-web", payload)
        self.assertNotIn('"ai"', payload)
        self.assertIn("builtin_state", data)
        self.assertEqual(
            {item["plugin_key"] for item in data["installations"]},
            set(definitions),
            "所有系统内置插件都应由平台物化，管理员只负责启停",
        )

    def test_discovery_list_requires_active_installations_and_matches_exact_capability(self):
        plugin_key = "talebook.meta.calibre"
        with enabled_builtin_plugin(plugin_key):
            discovery = self.json("/api/plugins/list")
            self.assertEqual(discovery["err"], "ok")
            plugins = discovery["plugins"]
            by_key = {item["plugin_key"]: item for item in plugins}
            self.assertEqual(len(plugins), len(by_key))

            session = get_db()
            active = {item.plugin_key for item in session.query(PluginInstallation).filter_by(enabled=True, status="active")}
            registered = {provider.manifest["id"] for provider in REGISTRY.providers()}
            self.assertEqual(set(by_key), active & registered)
            for item in plugins:
                self.assertEqual(set(item), {"plugin_key", "name", "capabilities", "icon", "route"})
                self.assertIsInstance(item["capabilities"], list)

            self.assertIsNone(by_key[plugin_key]["route"])
            matches = self.json("/api/plugins/list?capability=metadata.lookup")
            self.assertEqual(matches["err"], "ok")
            self.assertEqual(
                {item["plugin_key"]: item for item in matches["plugins"]},
                {key: item for key, item in by_key.items() if "metadata.lookup" in item["capabilities"]},
            )
            unmatched = self.json("/api/plugins/list?capability=metadata")
            self.assertEqual((unmatched["err"], unmatched["plugins"]), ("ok", []))

            installation = session.query(PluginInstallation).filter_by(plugin_key=plugin_key).one()
            installation.status = "inactive"
            session.commit()
            inactive = self.json("/api/plugins/list")
            self.assertEqual(inactive["err"], "ok")
            self.assertNotIn(plugin_key, {item["plugin_key"] for item in inactive["plugins"]})

    def test_legado_global_config_is_declared_validated_and_persisted(self):
        catalog = self.json("/api/admin/plugins")
        definition = next(item for item in catalog["definitions"] if item["plugin_key"] == "talebook.source.legado")
        installation = next(
            item for item in catalog["installations"] if item["plugin_key"] == "talebook.source.legado"
        )
        connection = next(
            item
            for item in self.json("/api/admin/plugins/connections")["connections"]
            if item["installation_id"] == installation["id"]
        )
        original = dict(connection.get("config") or {})

        def restore():
            cleanup = get_db()
            item = cleanup.get(PluginConnection, connection["id"])
            item.config = original
            cleanup.commit()

        self.addCleanup(restore)
        properties = definition["config_schema"]["properties"]
        self.assertEqual(properties["search_result_limit"]["default"], 5)
        self.assertEqual(properties["search_concurrency"]["default"], 20)
        self.assertEqual(properties["save_concurrency"]["default"], 10)
        self.assertEqual(properties["host_concurrency"]["default"], 10)
        self.assertTrue(properties["private_network_protection"]["default"])

        config = {
            "search_result_limit": 7,
            "search_concurrency": 4,
            "save_concurrency": 3,
            "host_concurrency": 2,
            "private_network_protection": False,
        }
        saved = self.json(
            "/api/admin/plugins/connections",
            method="POST",
            body=json.dumps(
                {
                    "installation_id": installation["id"],
                    "role": connection["role"],
                    "name": connection["name"],
                    "config": config,
                }
            ),
        )
        invalid = self.json(
            "/api/admin/plugins/connections",
            method="POST",
            body=json.dumps(
                {
                    "installation_id": installation["id"],
                    "role": connection["role"],
                    "name": connection["name"],
                    "config": {**config, "host_concurrency": 0},
                }
            ),
        )

        self.assertEqual(saved["err"], "ok")
        self.assertEqual(saved["connection"]["config"], config)
        self.assertEqual(invalid["err"], "config.range_invalid")

    def test_catalog_hides_stale_builtin_definitions_removed_from_the_registry(self):
        session = get_db()
        definition = PluginDefinition(
            plugin_key="talebook.meta.removed-parser",
            version="1.0.0",
            protocol_version="talebook.plugin/v1",
            name="Removed parser",
            runtime_kind="builtin",
            categories=["metadata"],
            capabilities=["metadata.extract"],
            actions=["test"],
            permissions=[],
        )
        session.add(definition)
        session.flush()
        installation = PluginInstallation(
            plugin_key=definition.plugin_key,
            definition_id=definition.id,
            version=definition.version,
            installed_by=1,
        )
        session.add(installation)
        session.commit()
        definition_id, installation_id = definition.id, installation.id

        def cleanup():
            cleanup_session = get_db()
            cleanup_session.query(PluginInstallation).filter(PluginInstallation.id == installation_id).delete()
            cleanup_session.query(PluginDefinition).filter(PluginDefinition.id == definition_id).delete()
            cleanup_session.commit()

        self.addCleanup(cleanup)
        data = self.json("/api/admin/plugins")

        self.assertNotIn(definition.plugin_key, {item["plugin_key"] for item in data["definitions"]})
        self.assertNotIn(definition.plugin_key, {item["plugin_key"] for item in data["installations"]})
        self.assertNotIn(definition.plugin_key, {item["plugin_key"] for item in self.json("/api/plugins/list")["plugins"]})

    def test_installation_state_can_be_disabled_and_reenabled_without_deleting_connection(self):
        catalog = self.json("/api/admin/plugins")
        installation = next(item for item in catalog["installations"] if item["plugin_key"] == "talebook.source.opds")
        connections_before = self.json("/api/admin/plugins/connections")["connections"]

        disabled = self.json(
            "/api/admin/plugins/installations/%d/state" % installation["id"],
            method="POST",
            body=json.dumps({"enabled": False}),
        )
        self.assertEqual(disabled["err"], "ok")
        self.assertFalse(disabled["installation"]["enabled"])
        self.assertEqual(len(self.json("/api/admin/plugins/connections")["connections"]), len(connections_before))
        self.assertNotIn(installation["plugin_key"], {item["plugin_key"] for item in self.json("/api/plugins/list")["plugins"]})

        enabled = self.json(
            "/api/admin/plugins/installations/%d/state" % installation["id"],
            method="POST",
            body=json.dumps({"enabled": True}),
        )
        self.assertEqual(enabled["err"], "ok")
        self.assertTrue(enabled["installation"]["enabled"])

    def test_opds_service_setting_is_managed_by_the_plugin_api_without_resetting_legacy_value(self):
        settings = loader.get_settings()
        original = settings.get("OPDS_ENABLED", True)
        self.addCleanup(settings.__setitem__, "OPDS_ENABLED", original)
        settings["OPDS_ENABLED"] = False

        catalog = self.json("/api/admin/plugins")
        state = catalog["builtin_state"]["talebook.source.opds"]
        self.assertFalse(state["service_enabled"])

        with mock.patch("webserver.handlers.admin.SettingsSaverLogic.save_extra_settings") as save:
            save.return_value = {"err": "ok"}
            result = self.json(
                "/api/admin/plugins/opds-service",
                method="POST",
                body=json.dumps({"enabled": True}),
            )

        self.assertEqual(result["err"], "ok")
        self.assertTrue(result["enabled"])
        self.assertTrue(save.call_args.args[0]["OPDS_ENABLED"])

    def test_opds_service_setting_rejects_non_boolean_values(self):
        result = self.json(
            "/api/admin/plugins/opds-service",
            method="POST",
            body=json.dumps({"enabled": "false"}),
        )

        self.assertEqual(result["err"], "plugin.request_invalid")

    def test_plugin_preferences_expose_metadata_behavior_and_global_devices(self):
        settings = loader.get_settings()
        with mock.patch.dict(
            settings,
            {
                "auto_fill_meta": True,
                "auto_fill_keep_cover": False,
                "DEVICES": [{"name": "客厅 BOOX", "type": "boox", "ip": "192.168.1.9", "port": 8085, "schema": "http"}],
            },
        ):
            result = self.json("/api/admin/plugins/preferences")

        self.assertEqual(result["err"], "ok")
        self.assertEqual(result["metadata"], {"auto_fill_meta": True, "auto_fill_keep_cover": False})
        self.assertEqual(result["devices"][0]["type"], "boox")

    def test_plugin_preferences_save_only_the_supplied_plugin_center_settings(self):
        with mock.patch("webserver.handlers.admin.SettingsSaverLogic.save_extra_settings") as save:
            save.return_value = {"err": "ok"}
            result = self.json(
                "/api/admin/plugins/preferences",
                method="POST",
                body=json.dumps({"metadata": {"auto_fill_meta": True, "auto_fill_keep_cover": True}}),
            )

        self.assertEqual(result["err"], "ok")
        candidate = save.call_args.args[0]
        self.assertTrue(candidate["auto_fill_meta"])
        self.assertTrue(candidate["auto_fill_keep_cover"])

    def test_plugin_preferences_reject_invalid_global_devices(self):
        result = self.json(
            "/api/admin/plugins/preferences",
            method="POST",
            body=json.dumps({"devices": [{"name": "坏设备", "type": "boox", "port": 70000}]}),
        )

        self.assertEqual(result["err"], "plugin.request_invalid")

    def test_run_detail_returns_not_found_without_leaking_internal_data(self):
        data = self.json("/api/admin/plugins/runs/999999")
        self.assertEqual(data["err"], "plugin.run_missing")
        self.assertNotIn("traceback", json.dumps(data).lower())

    def test_admin_cannot_execute_list_or_read_user_owned_plugin_runs(self):
        self.json("/api/admin/plugins")
        session = get_db()
        installation = session.query(PluginInstallation).filter_by(plugin_key="talebook.combo.weread").one()
        connection = PluginConnection(
            installation_id=installation.id,
            owner_type="user",
            owner_id=2,
            role="security-private-run",
            name="private user connection",
            config={},
            scopes=[],
        )
        session.add(connection)
        session.flush()
        run = PluginRun(
            connection_id=connection.id,
            action="run",
            status="succeeded",
            requested_by=2,
            counts={},
            cursor_before={},
            cursor_after={},
            input_data={"private": "user two input"},
        )
        session.add(run)
        session.flush()
        item = PluginRunItem(
            run_id=run.id,
            external_id="user-two-private-note",
            entity_type="annotation",
            status="succeeded",
            data={"content": "user two private highlight"},
        )
        session.add(item)
        session.commit()
        connection_id, run_id = connection.id, run.id

        def cleanup():
            cleanup_session = get_db()
            cleanup_session.query(PluginRunItem).filter(PluginRunItem.run_id == run_id).delete()
            cleanup_session.query(PluginRun).filter(PluginRun.id == run_id).delete()
            cleanup_session.query(PluginConnection).filter(PluginConnection.id == connection_id).delete()
            cleanup_session.commit()

        self.addCleanup(cleanup)
        with mock.patch("webserver.handlers.plugins._prepare_action_run") as prepare:
            action = self.json(
                "/api/admin/plugins/connections/%d/run" % connection_id,
                method="POST",
                body="{}",
            )
        state = self.json(
            "/api/admin/plugins/connections/%d/state" % connection_id,
            method="POST",
            body=json.dumps({"enabled": False}),
        )
        listed = self.json("/api/admin/plugins/runs?include_items=true")
        detail = self.json("/api/admin/plugins/runs/%d" % run_id)

        self.assertEqual(action["err"], "plugin.connection_forbidden")
        self.assertEqual(state["err"], "plugin.connection_forbidden")
        prepare.assert_not_called()
        self.assertNotIn(run_id, [value["id"] for value in listed["runs"]])
        self.assertNotIn("user-two-private-note", json.dumps(listed, ensure_ascii=False))
        self.assertEqual(detail["err"], "plugin.run_missing")
        self.assertNotIn("user two private highlight", json.dumps(detail, ensure_ascii=False))

    def test_input_data_must_be_an_object(self):
        catalog = self.json("/api/admin/plugins")
        installation = next(item for item in catalog["installations"] if item["plugin_key"] == "talebook.source.opds")
        connections = self.json("/api/admin/plugins/connections")["connections"]
        connection = next(item for item in connections if item["installation_id"] == installation["id"])

        for invalid in ("not-an-object", []):
            with self.subTest(invalid=invalid):
                data = self.json(
                    "/api/admin/plugins/connections/%d/test" % connection["id"],
                    method="POST",
                    body=json.dumps({"input_data": invalid}),
                )
                self.assertEqual(data["err"], "plugin.request_invalid")

    def test_metadata_probe_calls_metadata_provider_search_contract(self):
        plugin_key = "talebook.meta.calibre"
        self._enable_plugin_for_test(plugin_key)
        provider = REGISTRY.get(plugin_key)
        candidate = BookMetadata.from_dict(
            {
                "title": "活着",
                "authors": ["余华"],
                "publisher": "作家出版社",
                "isbn": "9787506365437",
                "provider_value": "calibre:alive",
                "_calibre_mi": object(),
            }
        )

        with mock.patch.object(provider, "search_books", return_value=[candidate]) as search:
            data = self.json(
                "/api/plugins/%s/exec/metadata.search" % plugin_key,
                method="POST",
                body=json.dumps({"params": {"title": "活着", "authors": ["余华"]}}),
            )
            legacy = self.json(
                "/api/admin/plugins/%s/metadata/search" % plugin_key,
                method="POST",
                body=json.dumps({"query": {"title": "活着", "authors": ["余华"]}}),
            )

        self.assertEqual(data["err"], "ok")
        self.assertEqual(legacy, data)
        self.assertEqual(data["capability"], "metadata.lookup")
        self.assertEqual(data["items"][0]["title"], "活着")
        self.assertNotIn("_calibre_mi", data["items"][0])
        self.assertEqual(search.call_count, 2)
        for call in search.call_args_list:
            query = call.args[0]
            self.assertIsInstance(query, MetadataQuery)
            self.assertEqual(query.authors, ("余华",))

    def test_source_probe_calls_source_provider_search_contract(self):
        plugin_key = "talebook.source.standard-ebooks"
        self._enable_plugin_for_test(plugin_key)
        provider = REGISTRY.get(plugin_key)
        page = Page(
            items=[
                SourceBook(
                    external_id="standard-ebooks:pride-and-prejudice",
                    title="Pride and Prejudice",
                    authors=("Jane Austen",),
                    format="epub",
                    access="download",
                )
            ],
            health_message="found one book",
        )

        with mock.patch.object(provider, "search", return_value=page) as search:
            data = self.json(
                "/api/plugins/%s/exec/source.search" % plugin_key,
                method="POST",
                body=json.dumps({"params": {"query": "Pride"}}),
            )
            legacy = self.json(
                "/api/admin/plugins/%s/source/search" % plugin_key,
                method="POST",
                body=json.dumps({"query": "Pride"}),
            )

        self.assertEqual(data["err"], "ok")
        self.assertEqual(legacy, data)
        self.assertEqual(data["capability"], "sources.search")
        self.assertEqual(data["items"][0]["title"], "Pride and Prejudice")
        self.assertEqual([call.args[:2] for call in search.call_args_list], [("Pride", {}), ("Pride", {})])

    def test_review_probe_calls_review_provider_lookup_contract(self):
        plugin_key = "talebook.review.google-books"
        self._enable_plugin_for_test(plugin_key)
        provider = REGISTRY.get(plugin_key)
        page = Page(
            items=[
                Review.from_rating(
                    "google_books",
                    "google-books:9787506365437",
                    4.5,
                    5,
                    sample_count=120,
                )
            ]
        )

        with mock.patch.object(provider, "get_reviews", return_value=page) as lookup:
            data = self.json(
                "/api/plugins/%s/exec/review.lookup" % plugin_key,
                method="POST",
                body=json.dumps({"params": {"isbn": "9787506365437"}}),
            )
            legacy = self.json(
                "/api/admin/plugins/%s/reviews/lookup" % plugin_key,
                method="POST",
                body=json.dumps({"query": {"isbn": "9787506365437"}}),
            )

        self.assertEqual(data["err"], "ok")
        self.assertEqual(legacy, data)
        self.assertEqual(data["capability"], "reviews.lookup")
        self.assertEqual(data["items"][0]["rating"]["value"], 4.5)
        self.assertEqual([call.args[0]["isbn"] for call in lookup.call_args_list], ["9787506365437", "9787506365437"])

    def test_probe_uses_only_the_selected_enabled_instance_connection(self):
        plugin_key = "talebook.source.standard-ebooks"
        self._enable_plugin_for_test(plugin_key)
        session = get_db()
        installation_id = session.query(PluginInstallation.id).filter_by(plugin_key=plugin_key).scalar()
        created = self.json(
            "/api/admin/plugins/connections",
            method="POST",
            body=json.dumps({"installation_id": installation_id, "role": "probe-explicit", "credentials": {}}),
        )
        self.assertEqual(created["err"], "ok")
        connection_id = created["connection"]["id"]
        run_url = "/api/admin/plugins/runs?connection_id=%d" % connection_id
        prior_run_ids = {run["id"] for run in self.json(run_url)["runs"]}

        def cleanup():
            cleanup_session = get_db()
            cleanup_session.query(PluginRun).filter(
                PluginRun.connection_id == connection_id, PluginRun.id.not_in(prior_run_ids)
            ).delete(synchronize_session=False)
            cleanup_session.query(PluginConnection).filter_by(id=connection_id).delete()
            cleanup_session.commit()

        self.addCleanup(cleanup)
        provider = REGISTRY.get(plugin_key)
        endpoint = "/api/plugins/%s/exec/source.search" % plugin_key
        body = json.dumps({"params": {"query": "Pride"}, "connection_id": connection_id})

        with mock.patch.object(provider, "search", return_value=Page()) as search:
            result = self.json(endpoint, method="POST", body=body)
            self.assertEqual(result["err"], "ok")
            runs = self.json(run_url)["runs"]
            new_runs = [run for run in runs if run["id"] not in prior_run_ids]
            self.assertEqual([(run["connection_id"], run["status"]) for run in new_runs], [(connection_id, "succeeded")])

            disabled = self.json(
                "/api/admin/plugins/connections/%d/state" % connection_id,
                method="POST",
                body=json.dumps({"enabled": False}),
            )
            self.assertEqual(disabled["err"], "ok")
            self.assertFalse(disabled["connection"]["enabled"])
            rejected = self.json(endpoint, method="POST", body=body)

        self.assertEqual(rejected["err"], "plugin.connection_forbidden")
        search.assert_called_once()
        self.assertEqual(self.json(run_url)["runs"], runs)

    def test_probe_cannot_use_connection_from_another_plugin_or_owner(self):
        plugin_key = "talebook.source.standard-ebooks"
        self._enable_plugin_for_test(plugin_key)
        catalog = self.json("/api/admin/plugins")
        opds_id = next(item["id"] for item in catalog["installations"] if item["plugin_key"] == "talebook.source.opds")
        connections = self.json("/api/admin/plugins/connections")["connections"]
        wrong_plugin = next(item["id"] for item in connections if item["installation_id"] == opds_id)

        weread_key = "talebook.combo.weread"
        self._enable_plugin_for_test(weread_key)
        personal = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": weread_key, "credentials": {}, "role": "probe-personal"}),
        )
        self.assertEqual(personal["err"], "ok")
        wrong_owner = personal["connection"]["id"]

        def cleanup():
            session = get_db()
            session.query(PluginConnection).filter_by(id=wrong_owner).delete()
            session.commit()

        self.addCleanup(cleanup)
        for key, action, params, connection_id in (
            (plugin_key, "source.search", {"query": "Pride"}, wrong_plugin),
            (weread_key, "metadata.search", {"title": "活着"}, wrong_owner),
        ):
            with self.subTest(action=action):
                result = self.json(
                    "/api/plugins/%s/exec/%s" % (key, action),
                    method="POST",
                    body=json.dumps({"params": params, "connection_id": connection_id}),
                )
                self.assertEqual(result["err"], "plugin.connection_forbidden")

    def test_exec_rejects_malformed_envelopes_before_provider_dispatch(self):
        cases = (
            ("talebook.meta.calibre", "metadata.search"),
            ("talebook.source.standard-ebooks", "source.search"),
            ("talebook.review.google-books", "review.lookup"),
            ("talebook.combo.weread", "search"),
        )
        invalid_bodies = ("{", "[]", "null", '{"params": []}', '{"params": null}', '{"unexpected": true}')
        for plugin_key, action in cases:
            for body in invalid_bodies:
                with self.subTest(action=action, body=body):
                    data = self.json("/api/plugins/%s/exec/%s" % (plugin_key, action), method="POST", body=body)
                    self.assertEqual(data["err"], "plugin.request_invalid")
                    self.assertNotIn("traceback", data["msg"].lower())

    def test_probe_connection_id_requires_a_positive_integer(self):
        for connection_id in (0, -1, True, "1", 1.5):
            with self.subTest(connection_id=connection_id):
                data = self.json(
                    "/api/plugins/talebook.source.standard-ebooks/exec/source.search",
                    method="POST",
                    body=json.dumps({"params": {"query": "Pride"}, "connection_id": connection_id}),
                )
                self.assertEqual(data["err"], "plugin.request_invalid")

    def test_capability_probe_rejects_the_wrong_provider_protocol(self):
        plugin_key = "talebook.source.standard-ebooks"
        self._enable_plugin_for_test(plugin_key)
        data = self.json(
            "/api/plugins/%s/exec/metadata.search" % plugin_key,
            method="POST",
            body=json.dumps({"params": {"title": "Pride"}}),
        )
        self.assertEqual(data["err"], "plugin.capability_not_supported")

    def tearDown(self):
        session = get_db()
        session.query(PluginInstallation).filter(PluginInstallation.plugin_key == "talebook.source.opds").update(
            {PluginInstallation.enabled: True}
        )
        session.commit()


class TestWereadIntegrationApi(OrdinaryUserMixin, TestWithUserLogin):
    api_key = "wrk-unit-test-only"

    def _clear_user_connection(self):
        session = get_db()
        connections = (
            session.query(PluginConnection)
            .filter(PluginConnection.owner_type == "user", PluginConnection.owner_id == 1, PluginConnection.name == "微信读书")
            .all()
        )
        secret_ids = [item.secret_id for item in connections if item.secret_id]
        for connection in connections:
            session.delete(connection)
        session.commit()
        if secret_ids:
            session.query(PluginSecret).filter(PluginSecret.id.in_(secret_ids)).delete(synchronize_session=False)
        installation = (
            session.query(PluginInstallation).filter(PluginInstallation.plugin_key == "talebook.combo.weread").first()
        )
        if installation is not None:
            installation.enabled = True
            grant_declared_permissions_if_missing(session, installation, 1)
        session.commit()

    def setUp(self):
        super().setUp()
        self._clear_user_connection()

    def tearDown(self):
        self._clear_user_connection()
        super().tearDown()

    def test_personal_catalog_only_returns_current_users_configurable_plugins(self):
        data = self.json("/api/plugins")

        self.assertEqual(data["err"], "ok")
        plugins = {item["plugin_key"]: item for item in data["plugins"]}
        self.assertIn("talebook.combo.weread", plugins)
        self.assertIn("talebook.annotation.brs", plugins)
        self.assertIn("talebook.push.boox", plugins)
        self.assertNotIn("talebook.meta.calibre", plugins)
        self.assertFalse(any(plugin_key.startswith("talebook.mock.") for plugin_key in plugins))
        self.assertTrue(all("user" in item["connection_owners"] for item in plugins.values()))
        self.assertTrue(all(connection["owner_id"] == 1 for item in plugins.values() for connection in item["connections"]))
        self.assertEqual(self.json("/api/plugins/list")["err"], "permission.not_admin")
        self.assertEqual(self.json("/api/plugins"), data)

        session = get_db()
        installation = session.query(PluginInstallation).filter(PluginInstallation.plugin_key == "talebook.combo.weread").one()
        installation.enabled = False
        session.commit()
        self.addCleanup(self._clear_user_connection)

        disabled = {item["plugin_key"]: item for item in self.json("/api/plugins")["plugins"]}
        self.assertFalse(disabled["talebook.combo.weread"]["installation"]["enabled"])

    def test_personal_catalog_hides_stale_unregistered_or_hidden_definitions(self):
        session = get_db()
        manifest = dict(REGISTRY.get("talebook.combo.weread").manifest)
        manifest.update({"id": "talebook.mock.removed-fixture", "name": "Removed fixture"})
        manifest["ui"] = {**manifest.get("ui", {}), "hidden": True}
        definition = PluginDefinition(
            plugin_key=manifest["id"],
            version=manifest["version"],
            protocol_version=manifest["protocol_version"],
            name=manifest["name"],
            runtime_kind=manifest["runtime_kind"],
            categories=list(manifest["categories"]),
            capabilities=list(manifest["capabilities"]),
            actions=list(manifest["actions"]),
            auth_schema=dict(manifest["auth_schema"]),
            config_schema=dict(manifest["config_schema"]),
            permissions=list(manifest["permissions"]),
            data_policy=dict(manifest["data_policy"]),
            compatibility=dict(manifest["compatibility"]),
            homepage=manifest["homepage"],
            license=manifest["license"],
            manifest=manifest,
        )
        session.add(definition)
        session.flush()
        installation = PluginInstallation(
            plugin_key=definition.plugin_key,
            definition_id=definition.id,
            version=definition.version,
            installed_by=1,
        )
        session.add(installation)
        session.commit()
        definition_id, installation_id = definition.id, installation.id

        def cleanup():
            cleanup_session = get_db()
            cleanup_session.query(PluginInstallation).filter(PluginInstallation.id == installation_id).delete()
            cleanup_session.query(PluginDefinition).filter(PluginDefinition.id == definition_id).delete()
            cleanup_session.commit()

        self.addCleanup(cleanup)

        plugin_keys = {item["plugin_key"] for item in self.json("/api/plugins")["plugins"]}
        self.assertNotIn(definition.plugin_key, plugin_keys)

    def test_generic_state_advertises_every_declared_workbench_feature(self):
        data = self.json("/api/plugins/talebook.combo.weread")

        self.assertEqual(data["err"], "ok")
        self.assertEqual(
            set(data["plugin"]["extra_features"]),
            {
                "search",
                "book_info",
                "chapters",
                "progress",
                "shelf",
                "statistics",
                "notebooks",
                "highlights",
                "my_reviews",
                "popular_highlights",
                "underline_stats",
                "highlight_reviews",
                "review_detail",
                "public_reviews",
                "recommendations",
                "similar",
                "friends_reading",
            },
        )
        self.assertEqual(data["connections"], [])
        self.assertEqual(data["runs"], [])

        self.assertIn("metadata", data["plugin"]["categories"])
        self.assertIn("metadata.lookup", data["plugin"]["capabilities"])

    @mock.patch(
        "webserver.handlers.plugins.loader.get_settings",
        return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key", "cookie_secret": "unused"},
    )
    @mock.patch.object(WereadProvider, "_gateway")
    def test_every_workbench_query_uses_the_generic_feature_route(self, gateway, _settings):
        gateway.return_value = {"results": []}

        data = self.json(
            "/api/plugins/talebook.combo.weread/exec/search",
            method="POST",
            body=json.dumps(
                {
                    "credentials": {"api_key": self.api_key},
                    "params": {"keyword": "活着"},
                }
            ),
        )

        self.assertEqual(data["err"], "ok")
        self.assertEqual(data["data"], {"results": []})
        gateway.assert_called_once_with(self.api_key, "/store/search", keyword="活着")
        self.assertNotIn(self.api_key, json.dumps(data, ensure_ascii=False))

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    @mock.patch.object(WereadProvider, "_gateway", return_value={"results": []})
    def test_legacy_feature_route_keeps_request_and_response_compatible(self, gateway, _settings):
        legacy = self.json(
            "/api/plugins/talebook.combo.weread/features/search",
            method="POST",
            body=json.dumps({"credentials": {"api_key": self.api_key}, "params": {"keyword": "活着"}}),
        )
        current = self.json(
            "/api/plugins/talebook.combo.weread/exec/search",
            method="POST",
            body=json.dumps({"params": {"keyword": "活着"}}),
        )

        self.assertEqual(legacy["err"], "ok")
        self.assertEqual(current["err"], "ok")
        self.assertEqual(legacy["data"], current["data"])
        self.assertEqual(legacy["connection"]["id"], current["connection"]["id"])
        self.assertNotIn(self.api_key, json.dumps(legacy, ensure_ascii=False))
        expected = mock.call(self.api_key, "/store/search", keyword="活着")
        self.assertEqual(gateway.call_args_list, [expected, expected])

    def test_ordinary_user_cannot_access_probes_through_either_route(self):
        for plugin_key, legacy_path, action in (
            ("talebook.meta.calibre", "metadata/search", "metadata.search"),
            ("talebook.source.standard-ebooks", "source/search", "source.search"),
            ("talebook.review.google-books", "reviews/lookup", "review.lookup"),
        ):
            for endpoint in (
                "/api/admin/plugins/%s/%s" % (plugin_key, legacy_path),
                "/api/plugins/%s/exec/%s" % (plugin_key, action),
            ):
                with self.subTest(endpoint=endpoint):
                    response = self.json(endpoint, method="POST", body="{}")
                    self.assertEqual(response["err"], "permission.not_admin")

    def test_extra_feature_rejects_undeclared_action_and_unknown_params(self):
        unsupported = self.json(
            "/api/plugins/talebook.combo.weread/exec/delete_account",
            method="POST",
            body=json.dumps({"credentials": {"api_key": self.api_key}, "params": {}}),
        )
        self.assertEqual(unsupported["err"], "plugin.feature_not_supported")

        invalid = self.json(
            "/api/plugins/talebook.combo.weread/exec/statistics",
            method="POST",
            body=json.dumps({"credentials": {"api_key": self.api_key}, "params": {"surprise": True}}),
        )
        self.assertEqual(invalid["err"], "feature.unknown_field")

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    @mock.patch.object(WereadProvider, "_gateway")
    def test_feature_stores_key_for_owner_but_redacts_it_from_response(self, gateway, _settings):
        gateway.return_value = {
            "api_key": self.api_key,
            "nested": "upstream echoed %s" % self.api_key,
            "title": "活着",
        }

        data = self.json(
            "/api/plugins/talebook.combo.weread/exec/search",
            method="POST",
            body=json.dumps({"credentials": {"api_key": self.api_key}, "params": {"keyword": "活着"}}),
        )

        self.assertEqual(data["err"], "ok")
        self.assertEqual(data["data"]["api_key"], "[REDACTED]")
        self.assertNotIn(self.api_key, json.dumps(data, ensure_ascii=False))
        gateway.assert_called_once_with(self.api_key, "/store/search", keyword="活着")
        self.assertEqual(data["connection"]["owner_type"], "user")
        self.assertEqual(data["connection"]["owner_id"], 1)
        self.assertTrue(data["connection"]["secret"]["configured"])

        state = self.json("/api/plugins/talebook.combo.weread")
        self.assertEqual(state["connections"][0]["owner_id"], 1)
        self.assertNotIn(self.api_key, json.dumps(state, ensure_ascii=False))

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    @mock.patch.object(WereadProvider, "_gateway")
    def test_feature_maps_auth_and_rate_limit_errors_without_returning_key(self, gateway, _settings):
        for error, code in (
            (UpstreamAuthError("credential rejected"), "provider_unauthorized"),
            (UpstreamRateLimitError("too many requests"), "provider_rate_limited"),
        ):
            gateway.side_effect = error
            data = self.json(
                "/api/plugins/talebook.combo.weread/exec/notebooks",
                method="POST",
                body=json.dumps({"credentials": {"api_key": self.api_key}, "params": {"count": 1}}),
            )
            self.assertEqual(data["err"], code)
            self.assertNotIn(self.api_key, json.dumps(data, ensure_ascii=False))

        connection = self.json("/api/plugins/talebook.combo.weread")["connections"][0]
        self.assertFalse(connection["secret"]["configured"])

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    @mock.patch.object(WereadProvider, "_gateway")
    def test_inline_credentials_change_only_after_success_and_preserve_connection_settings(self, gateway, _settings):
        plugin_key = "talebook.combo.weread"
        rejected_key, replacement_key = "rejected-unit-test-key", "replacement-unit-test-key"
        config = {"max_retries": 0, "backoff_seconds": 1}
        scopes = ["profile.read"]
        schedule = "0 9 * * *"
        response = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps(
                {
                    "plugin_key": plugin_key,
                    "credentials": {"api_key": self.api_key},
                    "config": config,
                    "scopes": scopes,
                    "schedule": schedule,
                }
            ),
        )
        self.assertEqual(response["err"], "ok")
        saved = response["connection"]
        success = {"results": []}
        gateway.side_effect = [UpstreamAuthError("Rejected %s" % rejected_key), success, success, success]
        endpoint = "/api/plugins/%s/exec/search" % plugin_key
        params = {"keyword": "活着"}
        for candidate, expected_code in (
            (rejected_key, "provider_unauthorized"),
            (None, "ok"),
            (replacement_key, "ok"),
            (None, "ok"),
        ):
            with self.subTest(expected_code=expected_code, rotating=candidate is not None):
                body = {"params": params}
                if candidate is not None:
                    body["credentials"] = {"api_key": candidate}
                response = self.json(endpoint, method="POST", body=json.dumps(body))
                self.assertEqual(response["err"], expected_code)
                if candidate is not None:
                    self.assertNotIn(candidate, json.dumps(response, ensure_ascii=False))
                connection = self.json("/api/plugins/%s" % plugin_key)["connections"][0]
                self.assertEqual(connection["id"], saved["id"])
                self.assertEqual(connection["config"], config)
                self.assertEqual(connection["scopes"], scopes)
                self.assertEqual(connection["schedule"], schedule)
                if expected_code == "provider_unauthorized":
                    self.assertEqual(connection["health"], saved["health"])

        used_keys = (rejected_key, self.api_key, replacement_key, replacement_key)
        self.assertEqual(gateway.call_args_list, [mock.call(key, "/store/search", keyword="活着") for key in used_keys])

    @mock.patch("webserver.services.AsyncService.async_mode", return_value=False)
    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    @mock.patch.object(WereadProvider, "_fetch_all", return_value=[])
    @mock.patch.object(WereadProvider, "_gateway", return_value={"results": []})
    def test_generic_import_preview_reuses_saved_connection_without_api_key(self, gateway, fetch_all, _settings, _async_mode):
        connected = self.json(
            "/api/plugins/talebook.combo.weread/exec/search",
            method="POST",
            body=json.dumps({"credentials": {"api_key": self.api_key}, "params": {"keyword": "活着"}}),
        )
        self.assertEqual(connected["err"], "ok")

        preview = self.json(
            "/api/plugins/connections/%d/preview" % connected["connection"]["id"],
            method="POST",
            body=json.dumps({"input_data": {}}),
        )

        self.assertEqual(preview["err"], "ok")
        self.assertEqual(preview["run"]["status"], "succeeded")
        detail = self.json("/api/plugins/runs/%d" % preview["run"]["id"])
        self.assertEqual(detail["err"], "ok")
        self.assertEqual(detail["items"], [])
        fetch_all.assert_called_once_with(self.api_key)

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_user_connection_can_be_created_by_plugin_key_without_a_private_bootstrap_route(self, _settings):
        data = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": "talebook.combo.weread", "credentials": {"api_key": self.api_key}}),
        )

        self.assertEqual(data["err"], "ok")
        self.assertEqual(data["connection"]["owner_type"], "user")
        self.assertEqual(data["connection"]["owner_id"], 1)
        self.assertTrue(data["connection"]["secret"]["configured"])
        self.assertNotIn(self.api_key, json.dumps(data, ensure_ascii=False))

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_generic_state_does_not_leak_another_users_connections_or_runs(self, _settings):
        own = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": "talebook.combo.weread", "credentials": {}}),
        )["connection"]
        session = get_db()
        foreign = PluginConnection(
            installation_id=own["installation_id"],
            owner_type="user",
            owner_id=999,
            role="default",
            name="other user",
            scopes=[],
            enabled=True,
        )
        session.add(foreign)
        session.commit()
        own_run = PluginRun(connection_id=own["id"], action="test", status="succeeded", requested_by=1)
        foreign_run = PluginRun(connection_id=foreign.id, action="test", status="succeeded", requested_by=1)
        session.add_all([own_run, foreign_run])
        session.commit()
        foreign_id = foreign.id
        own_run_id = own_run.id
        foreign_run_id = foreign_run.id

        try:
            state = self.json("/api/plugins/talebook.combo.weread")
            self.assertEqual([item["id"] for item in state["connections"]], [own["id"]])
            self.assertIn(own_run_id, [item["id"] for item in state["runs"]])
            self.assertNotIn(foreign_run_id, [item["id"] for item in state["runs"]])
            runs = self.json("/api/plugins/runs")
            self.assertEqual(runs["err"], "ok")
            self.assertIn(own_run_id, [run["id"] for run in runs["runs"]])
            self.assertNotIn(foreign_run_id, [run["id"] for run in runs["runs"]])
            self.assertEqual(self.json("/api/plugins/runs/%d" % foreign_run_id)["err"], "plugin.run_missing")
            foreign_preview = self.json("/api/plugins/connections/%d/preview" % foreign_id, method="POST", body="{}")
            self.assertEqual(foreign_preview["err"], "plugin.connection_forbidden")
        finally:
            cleanup = get_db()
            cleanup.query(PluginRun).filter(PluginRun.id.in_([own_run_id, foreign_run_id])).delete(synchronize_session=False)
            cleanup.query(PluginConnection).filter(PluginConnection.id == foreign_id).delete()
            cleanup.commit()


class TestGenericActionInputData(OrdinaryUserMixin, TestWithUserLogin):
    """通用动作端点透传 input_data：weread 不再需要私有端点，且服务端受控字段不可被伪造。"""

    def _weread_connection(self):
        session = get_db()
        installation = (
            session.query(PluginInstallation).filter(PluginInstallation.plugin_key == "talebook.combo.weread").first()
        )
        return (
            session.query(PluginConnection)
            .filter(
                PluginConnection.installation_id == installation.id,
                PluginConnection.owner_type == "user",
                PluginConnection.owner_id == 1,
            )
            .first()
        )

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_weread_no_longer_rejected_by_generic_action_endpoint(self, mocked):
        with mock.patch.object(WereadProvider, "_gateway", return_value={"books": []}):
            self.json(
                "/api/plugins/talebook.combo.weread/exec/shelf",
                method="POST",
                body=json.dumps({"credentials": {"api_key": "unit-test-key"}, "params": {}}),
            )
        connection = self._weread_connection()
        self.assertIsNotNone(connection, "微信读书连接应已建立")

        with mock.patch.object(WereadProvider, "_gateway", return_value={"books": [], "hasMore": False}):
            data = self.json(
                "/api/plugins/connections/%d/preview" % connection.id,
                method="POST",
                body=json.dumps({"input_data": {}}),
            )

        self.assertNotEqual(data.get("err"), "plugin.action_requires_import_endpoint")
        self.assertEqual(data["err"], "ok")
        self.assertEqual(data["run"]["action"], "preview")

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_client_supplied_allowed_book_ids_is_discarded(self, mocked):
        with mock.patch.object(WereadProvider, "_gateway", return_value={"books": []}):
            self.json(
                "/api/plugins/talebook.combo.weread/exec/shelf",
                method="POST",
                body=json.dumps({"credentials": {"api_key": "unit-test-key"}, "params": {}}),
            )
        connection = self._weread_connection()

        with mock.patch.object(WereadProvider, "_gateway", return_value={"books": [], "hasMore": False}):
            data = self.json(
                "/api/plugins/connections/%d/preview" % connection.id,
                method="POST",
                body=json.dumps({"input_data": {"allowed_book_ids": [999999], "keep": "me"}}),
            )
        self.assertEqual(data["err"], "ok")

        session = get_db()
        run = session.get(PluginRun, data["run"]["id"])
        self.assertEqual(run.input_data.get("keep"), "me", "非受控字段应原样透传")
        self.assertNotIn(999999, run.input_data.get("allowed_book_ids") or [], "客户端伪造的可见书籍白名单必须被丢弃")

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_annotation_matches_are_platform_owned_and_reject_invisible_books(self, _settings):
        created = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": "talebook.combo.weread", "credentials": {}}),
        )
        self.assertEqual(created["err"], "ok")

        rejected = self.json(
            "/api/plugins/connections/%d/preview" % created["connection"]["id"],
            method="POST",
            body=json.dumps({"input_data": {"export": [], "matches": {"source-1": 999999}}}),
        )
        self.assertEqual(rejected["err"], "plugin.match_book_forbidden")
        self.assertEqual(
            get_db().query(PluginEntityMatch).filter(PluginEntityMatch.connection_id == created["connection"]["id"]).count(), 0
        )
        invalid = self.json(
            "/api/plugins/connections/%d/preview" % created["connection"]["id"],
            method="POST",
            body=json.dumps({"input_data": {"export": [], "matches": []}}),
        )
        self.assertEqual(invalid["err"], "plugin.request_invalid")

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_invalid_retry_does_not_persist_confirmed_matches(self, _settings):
        created = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": "talebook.combo.weread", "credentials": {}}),
        )

        rejected = self.json(
            "/api/plugins/connections/%d/retry" % created["connection"]["id"],
            method="POST",
            body=json.dumps(
                {
                    "parent_run_id": 999999,
                    "input_data": {"export": [], "matches": {"source-visible": BID_EPUB}},
                }
            ),
        )

        self.assertEqual(rejected["err"], "plugin.parent_run_invalid")
        self.assertEqual(
            get_db().query(PluginEntityMatch).filter(PluginEntityMatch.connection_id == created["connection"]["id"]).count(),
            0,
        )

    @mock.patch("webserver.handlers.plugins.execute_plugin_run")
    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_retry_replaces_stale_parent_book_visibility_with_the_current_user_scope(self, _settings, _execute_plugin_run):
        created = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": "talebook.combo.weread", "credentials": {}}),
        )
        session = get_db()
        parent = PluginRun(
            connection_id=created["connection"]["id"],
            action="preview",
            status="failed",
            requested_by=1,
            input_data={"export": [], "allowed_book_ids": [BID_EPUB]},
        )
        session.add(parent)
        session.commit()
        parent_id = parent.id

        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            response = self.json(
                "/api/plugins/connections/%d/retry" % created["connection"]["id"],
                method="POST",
                body=json.dumps({"parent_run_id": parent_id, "input_data": {}}),
            )

        self.assertEqual(response["err"], "ok")
        retry = get_db().get(PluginRun, response["run"]["id"])
        self.assertNotIn(BID_EPUB, retry.input_data["allowed_book_ids"])
        self.assertEqual(retry.input_data["export"], [])

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_match_batch_rolls_back_when_a_later_selection_is_forbidden(self, _settings):
        created = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": "talebook.combo.weread", "credentials": {}}),
        )

        rejected = self.json(
            "/api/plugins/connections/%d/preview" % created["connection"]["id"],
            method="POST",
            body=json.dumps(
                {
                    "input_data": {
                        "export": [],
                        "matches": {"source-visible": BID_EPUB, "source-forbidden": 999999},
                    }
                }
            ),
        )

        self.assertEqual(rejected["err"], "plugin.match_book_forbidden")
        self.assertEqual(
            get_db().query(PluginEntityMatch).filter(PluginEntityMatch.connection_id == created["connection"]["id"]).count(),
            0,
        )

    @mock.patch("webserver.handlers.plugins.loader.get_settings", return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"})
    def test_annotation_matches_are_not_forwarded_to_the_provider(self, _settings):
        created = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": "talebook.combo.weread", "credentials": {}}),
        )
        response = self.json(
            "/api/plugins/connections/%d/preview" % created["connection"]["id"],
            method="POST",
            body=json.dumps({"input_data": {"export": [], "matches": {}}}),
        )

        self.assertEqual(response["err"], "ok")
        run = get_db().get(PluginRun, response["run"]["id"])
        self.assertNotIn("matches", run.input_data)


class TestConnectionRoleAtRealEntrypoints(TestWithAdminUser):
    """连接创建入口必须传 role。

    save_connection 有 `role = role or name` 的兼容兜底，因此入口只要漏传 role，
    就会退回按展示名定位——正是 role 列要根除的失败。原先的测试只覆盖了显式
    传 role 的路径，恰好绕开了这两个真实入口。
    """

    def _opds_installation(self):
        catalog = self.json("/api/admin/plugins")
        return next(item for item in catalog["installations"] if item["plugin_key"] == "talebook.source.opds")

    def test_admin_created_connection_is_keyed_by_role_not_name(self):
        installation = self._opds_installation()
        created = self.json(
            "/api/admin/plugins/connections",
            method="POST",
            body=json.dumps({"installation_id": installation["id"], "name": "我的 OPDS", "credentials": {}}),
        )
        self.assertEqual(created["err"], "ok")
        self.assertEqual(created["connection"]["role"], "default", "入口必须传 role，不能退回按名字定位")

        renamed = self.json(
            "/api/admin/plugins/connections",
            method="POST",
            body=json.dumps({"installation_id": installation["id"], "name": "改了个名", "credentials": {}}),
        )
        self.assertEqual(renamed["err"], "ok")
        self.assertEqual(renamed["connection"]["id"], created["connection"]["id"], "改名不得产生第二条连接")
        self.assertEqual(renamed["connection"]["name"], "改了个名")

    def test_explicit_role_still_allows_multiple_connections(self):
        installation = self._opds_installation()
        primary = self.json(
            "/api/admin/plugins/connections",
            method="POST",
            body=json.dumps({"installation_id": installation["id"], "name": "主力", "role": "primary", "credentials": {}}),
        )
        backup = self.json(
            "/api/admin/plugins/connections",
            method="POST",
            body=json.dumps({"installation_id": installation["id"], "name": "备用", "role": "backup", "credentials": {}}),
        )
        self.assertEqual(primary["err"], "ok")
        self.assertEqual(backup["err"], "ok")
        self.assertNotEqual(primary["connection"]["id"], backup["connection"]["id"])


class TestUserPluginConnectionAuthorization(OrdinaryUserMixin, TestWithUserLogin):
    plugin_key = "talebook.review.file-import"

    def _delete_plugin_state(self):
        session = get_db()
        installation = session.query(PluginInstallation).filter(PluginInstallation.plugin_key == self.plugin_key).first()
        if installation is not None:
            connection_ids = [
                item.id
                for item in session.query(PluginConnection).filter(PluginConnection.installation_id == installation.id).all()
            ]
            if connection_ids:
                session.query(PluginRun).filter(PluginRun.connection_id.in_(connection_ids)).delete(synchronize_session=False)
                secret_ids = [
                    item.secret_id
                    for item in session.query(PluginConnection).filter(PluginConnection.id.in_(connection_ids)).all()
                    if item.secret_id
                ]
                session.query(PluginConnection).filter(PluginConnection.id.in_(connection_ids)).delete(
                    synchronize_session=False
                )
                if secret_ids:
                    session.query(PluginSecret).filter(PluginSecret.id.in_(secret_ids)).delete(synchronize_session=False)
            session.query(PluginPermission).filter(PluginPermission.installation_id == installation.id).delete(
                synchronize_session=False
            )
            session.delete(installation)
            session.commit()

    def _restore_plugin_state(self):
        from webserver.services.plugin_runtime import ensure_builtin_installations

        self._delete_plugin_state()
        session = get_db()
        ensure_builtin_installations(session, 1, loader.get_settings())
        installation = session.query(PluginInstallation).filter(PluginInstallation.plugin_key == self.plugin_key).one()
        installation.enabled = False
        installation.status = "active"
        session.commit()

    def setUp(self):
        super().setUp()
        self._delete_plugin_state()
        self.addCleanup(self._restore_plugin_state)

    def test_ordinary_user_cannot_materialize_or_enable_default_disabled_plugin(self):
        denied = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": self.plugin_key}),
        )

        self.assertEqual(denied["err"], "plugin.installation_disabled")
        session = get_db()
        installation = session.query(PluginInstallation).filter(PluginInstallation.plugin_key == self.plugin_key).one()
        self.assertFalse(installation.enabled)
        self.assertEqual(
            session.query(PluginPermission).filter(PluginPermission.installation_id == installation.id).count(), 0
        )
        self.assertEqual(
            session.query(PluginConnection)
            .filter(
                PluginConnection.installation_id == installation.id,
                PluginConnection.owner_type == "user",
                PluginConnection.owner_id == 1,
            )
            .count(),
            0,
        )

    def test_admin_enable_approves_permissions_then_ordinary_user_can_connect(self):
        denied = self.json(
            "/api/plugins/connections",
            method="POST",
            body=json.dumps({"plugin_key": self.plugin_key}),
        )
        self.assertEqual(denied["err"], "plugin.installation_disabled")

        session = get_db()
        user = session.get(Reader, 1)
        user.admin = True
        session.commit()
        try:
            catalog = self.json("/api/admin/plugins")
            installation = next(item for item in catalog["installations"] if item["plugin_key"] == self.plugin_key)
            enabled = self.json(
                "/api/admin/plugins/installations/%d/state" % installation["id"],
                method="POST",
                body=json.dumps({"enabled": True}),
            )
        finally:
            session = get_db()
            user = session.get(Reader, 1)
            user.admin = False
            session.commit()

        self.assertEqual(enabled["err"], "ok")
        approved = (
            get_db()
            .query(PluginPermission)
            .filter(
                PluginPermission.installation_id == installation["id"],
                PluginPermission.revoked_at.is_(None),
            )
            .all()
        )
        self.assertEqual({item.permission for item in approved}, {"plugin_records.write"})

        with mock.patch(
            "webserver.handlers.plugins.loader.get_settings",
            return_value={"PLUGIN_SECRET_KEY": "weread-api-test-key"},
        ):
            created = self.json(
                "/api/plugins/connections",
                method="POST",
                body=json.dumps(
                    {
                        "plugin_key": self.plugin_key,
                        "credentials": {"content": "[]"},
                        "config": {"format": "json", "source": "generic"},
                    }
                ),
            )
        self.assertEqual(created["err"], "ok")
        self.assertEqual(created["connection"]["owner_type"], "user")
        self.assertEqual(created["connection"]["owner_id"], 1)

    def test_ordinary_user_catalog_does_not_materialize_disabled_plugin_permissions(self):
        catalog = self.json("/api/plugins")
        self.assertEqual(catalog["err"], "ok")
        session = get_db()
        installation = session.query(PluginInstallation).filter(PluginInstallation.plugin_key == self.plugin_key).one()
        self.assertFalse(installation.enabled)
        self.assertEqual(
            session.query(PluginPermission).filter(PluginPermission.installation_id == installation.id).count(), 0
        )

        user = session.get(Reader, 1)
        user.admin = True
        session.commit()
        try:
            enabled = self.json(
                "/api/admin/plugins/installations/%d/state" % installation.id,
                method="POST",
                body=json.dumps({"enabled": True}),
            )
        finally:
            session = get_db()
            user = session.get(Reader, 1)
            user.admin = False
            session.commit()

        self.assertEqual(enabled["err"], "ok")
        approved = (
            get_db()
            .query(PluginPermission)
            .filter(
                PluginPermission.installation_id == installation.id,
                PluginPermission.revoked_at.is_(None),
            )
            .all()
        )
        self.assertEqual({item.permission for item in approved}, {"plugin_records.write"})
