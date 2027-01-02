"""插件契约检查：注册期就能发现契约违反，而不是等到运行时报通用错误。"""

import os
from pathlib import Path

import pytest

import webserver.plugins.register as plugin_register
import webserver.plugins.runtime as plugin_contract
from webserver.plugins.runtime import CheckReport, PluginContext, PluginManifest, contract_violations
from webserver.plugins.source.legado import PLUGIN_ID as LEGADO_PLUGIN_ID
from webserver.plugins.source.opds import PLUGIN_ID as OPDS_PLUGIN_ID
from webserver.services import source_catalog
from webserver.services.plugin_runtime import REGISTRY, PluginRegistry


def _metadata_manifest(plugin_id):
    return {
        **REGISTRY.get("talebook.combo.open-library").manifest,
        "id": plugin_id,
        "categories": ["metadata"],
        "capabilities": ["metadata.lookup"],
    }


def test_every_builtin_provider_satisfies_the_contract():
    """S4 把告警改为抛错的前提：现有内置 provider 必须全部合规。"""
    providers = REGISTRY.providers()
    assert providers, "注册表不应为空"

    violations = {}
    for provider in providers:
        manifest = PluginManifest.validate(provider.manifest)
        problems = contract_violations(provider, manifest)
        if problems:
            violations[type(provider).__name__] = problems
    assert violations == {}, "存在不满足契约的内置插件：%s" % violations

    assert not hasattr(plugin_contract, "PluginProvider"), "通用 PluginProvider 已被七类能力接口取代"


def test_all_book_source_plugins_use_the_source_namespace():
    expected = {
        "talebook.source.opds",
        "talebook.source.legado",
        "talebook.source.kavita",
        "talebook.source.komga",
        "talebook.source.booklore",
        "talebook.source.standard-ebooks",
        "talebook.source.gutenberg",
        "talebook.source.internet-archive",
        "talebook.source.webdav",
        "talebook.source.watch-folder",
        "talebook.source.tomato-downloader",
        "talebook.source.venera",
    }

    source_providers = [
        provider for provider in REGISTRY.providers() if provider.manifest["id"].startswith("talebook.source.")
    ]
    actual = {provider.manifest["id"] for provider in source_providers}

    if os.name == "nt":
        expected.remove("talebook.source.venera")
    assert actual == expected
    for provider in source_providers:
        manifest = provider.manifest
        assert "sources" in manifest["categories"]
        assert any(capability.startswith("sources.") for capability in manifest["capabilities"])
        assert not any(value.startswith("book_") for value in manifest["categories"] + manifest["capabilities"])


def test_legado_is_the_single_lifecycle_owner_for_online_source_metadata():
    manifests = {provider.manifest["id"]: provider.manifest for provider in REGISTRY.providers()}

    assert "talebook.meta.book-source" not in manifests
    assert set(manifests[LEGADO_PLUGIN_ID]["capabilities"]) == {
        "sources.browse",
        "sources.search",
        "sources.acquire",
        "metadata.lookup",
    }


def test_calibre_bridge_is_not_exposed_as_a_plugin():
    plugin_ids = {provider.manifest["id"] for provider in REGISTRY.providers()}

    assert "talebook.meta.calibre" in plugin_ids
    assert "talebook.meta.calibre-provider-bridge" not in plugin_ids


def test_test_only_providers_are_not_registered_as_builtin_plugins():
    plugin_ids = {provider.manifest["id"] for provider in REGISTRY.providers()}

    assert not any(plugin_id.startswith("talebook.mock.") for plugin_id in plugin_ids)
    assert not (Path(__file__).resolve().parents[1] / "webserver" / "plugins" / "mock").exists()


def test_ai_metadata_is_not_registered_until_it_is_reworked():
    plugin_ids = {provider.manifest["id"] for provider in REGISTRY.providers()}

    assert "talebook.meta.ai" not in plugin_ids


def test_brs_plugin_name_describes_the_server_integration():
    manifest = REGISTRY.get("talebook.annotation.brs").manifest

    assert manifest["name"] == "talebook-brs 章评服务器"
    assert manifest["config_schema"]["properties"]["endpoint"]["default"] == "https://brs.talebook.org"


def test_push_plugins_declare_personal_device_management_route():
    device_types = set()
    for provider in plugin_register.PUSH_PROVIDERS:
        manifest = provider.manifest
        assert manifest["id"].startswith("talebook.push.")
        assert manifest["connection_owners"] == ["user"]
        assert manifest["ui"]["manage_route"] == "/me/devices"
        assert "manage_label_key" not in manifest["ui"]
        device_types.add(manifest["ui"]["device_type"])

    assert "kindle" in device_types


def test_management_action_labels_are_derived_from_connection_owners():
    for provider in plugin_register.ALL_BUILTIN_PROVIDERS:
        assert "manage_label_key" not in (provider.manifest.get("ui") or {})


def test_fixed_external_services_declare_safe_local_brand_icons():
    branded_plugin_ids = {
        "talebook.combo.weread",
        "talebook.combo.open-library",
        "talebook.source.legado",
        "talebook.source.kavita",
        "talebook.source.komga",
        "talebook.source.booklore",
        "talebook.source.standard-ebooks",
        "talebook.source.gutenberg",
        "talebook.source.internet-archive",
        "talebook.meta.baike",
        "talebook.meta.douban-v2",
        "talebook.meta.qimao",
        "talebook.meta.tomato",
        "talebook.meta.xhsd",
        "talebook.meta.neodb",
        "talebook.meta.calibre",
        "talebook.review.neodb",
        "talebook.review.google-books",
        "talebook.review.hardcover",
        "talebook.review.bangumi",
        "talebook.review.anilist",
        "talebook.push.boox",
        "talebook.push.kindle",
        "talebook.push.dangdang",
        "talebook.push.duokan",
        "talebook.push.hanwang",
        "talebook.push.ireader",
        "talebook.push.purelibro",
    }
    manifests = {provider.manifest["id"]: provider.manifest for provider in REGISTRY.providers()}
    public_dir = Path(__file__).resolve().parents[1] / "app" / "public"

    for plugin_id in branded_plugin_ids:
        icon = manifests[plugin_id]["ui"].get("brand_icon", "")
        assert icon.startswith("/images/plugin-icons/"), plugin_id
        asset = public_dir / icon.removeprefix("/")
        assert asset.is_file(), "%s points to missing icon %s" % (plugin_id, asset)
        assert asset.stat().st_size <= 200 * 1024, "%s icon is unexpectedly large" % plugin_id
        if asset.suffix == ".svg":
            svg = asset.read_text(encoding="utf-8").lower()
            assert "<script" not in svg
            assert 'href="http' not in svg and "href='http" not in svg


def test_registration_has_one_primary_group_and_platform_managed_lifecycle():
    grouped = [provider for providers in plugin_register.PROVIDER_GROUPS.values() for provider in providers]

    assert grouped == list(plugin_register.ALL_BUILTIN_PROVIDERS)
    assert len(grouped) == len({id(provider) for provider in grouped})
    assert set(plugin_register.__all__) == {
        "ALL_BUILTIN_PROVIDERS",
        "PROVIDER_GROUPS",
        "PUSH_PROVIDERS",
        "PUSH_PROVIDERS_BY_DEVICE",
        "SOURCE_PROVIDERS",
        "TOOL_PROVIDERS",
    }
    # 旧来源选项的迁移策略由各元数据 provider 自己声明，不在注册表维护第二套 id 映射。
    for provider in plugin_register.META_PROVIDERS:
        if "metadata.lookup" in provider.manifest["capabilities"]:
            assert callable(getattr(provider, "initial_enabled", None))
    assert not any(hasattr(provider, "auto_install") for provider in grouped)


def test_source_catalog_reuses_canonical_ids_from_concrete_plugins():
    assert LEGADO_PLUGIN_ID == "talebook.source.legado"
    assert OPDS_PLUGIN_ID == "talebook.source.opds"
    assert source_catalog.LEGADO_PLUGIN_ID == LEGADO_PLUGIN_ID
    assert source_catalog.OPDS_PLUGIN_ID == OPDS_PLUGIN_ID


def test_concrete_plugins_live_outside_the_platform_runtime():
    runtime_dir = Path(plugin_contract.__file__).parent
    plugins_dir = runtime_dir.parent
    assert not (plugins_dir.parent / "handlers" / "plugin_weread.py").exists()
    assert {path.name for path in runtime_dir.glob("*.py")} == {
        "__init__.py",
        "domains.py",
        "interfaces.py",
        "protocol.py",
        "safe_http.py",
        "triggers.py",
    }
    # 旧源码不得回流；本地切换分支后残留的忽略项 __pycache__ 不属于平台实现。
    assert not list((plugins_dir / "texttools").glob("*.py"))
    assert not list((plugins_dir / "meta" / "weread").glob("*.py"))
    assert not (plugins_dir / "meta" / "open_library.py").exists()
    for legacy_module in (
        "builtin_capabilities.py",
        "enrichment.py",
        "legado.py",
        "mock.py",
        "push.py",
        "weread.py",
    ):
        assert not (runtime_dir / legacy_module).exists()
    assert not (plugins_dir / "push" / "devices.py").exists()

    for relative_path, concrete_prefix in {
        "source/base.py": "talebook.source.",
        "meta/base.py": "talebook.meta.",
        "review/base.py": "talebook.review.",
        "push/base.py": "talebook.push.",
        "tool/base.py": "talebook.tool.",
        "tool/common.py": "talebook.tool.",
    }.items():
        assert concrete_prefix not in (plugins_dir / relative_path).read_text(encoding="utf-8")

    for type_name in ("source", "meta", "review", "annotation", "tool", "push", "combo"):
        type_init = (plugins_dir / type_name / "__init__.py").read_text(encoding="utf-8")
        assert "PROVIDER" not in type_init, "%s/__init__.py 不应维护第二份装配表" % type_name

    for relative_path in ("tool/epub.py", "tool/text_replace/transform.py", "tool/zh_converter/transform.py"):
        source = (plugins_dir / relative_path).read_text(encoding="utf-8")
        assert "plugins.tool.txt_fixer" not in source

    expected_modules = {
        "talebook.combo.weread": "webserver.plugins.combo.weread.provider",
        "talebook.source.opds": "webserver.plugins.source.opds",
        "talebook.source.legado": "webserver.plugins.source.legado",
        "talebook.source.kavita": "webserver.plugins.source.kavita",
        "talebook.source.komga": "webserver.plugins.source.komga",
        "talebook.source.booklore": "webserver.plugins.source.booklore",
        "talebook.source.standard-ebooks": "webserver.plugins.source.standard_ebooks",
        "talebook.source.gutenberg": "webserver.plugins.source.gutenberg",
        "talebook.source.internet-archive": "webserver.plugins.source.internet_archive",
        "talebook.source.webdav": "webserver.plugins.source.webdav",
        "talebook.source.watch-folder": "webserver.plugins.source.watch_folder",
        "talebook.source.tomato-downloader": "webserver.plugins.source.tomato_downloader",
        "talebook.source.venera": "webserver.plugins.source.venera",
        "talebook.combo.open-library": "webserver.plugins.combo.open_library",
        "talebook.meta.douban-v2": "webserver.plugins.meta.douban_v2.plugin",
        "talebook.meta.baike": "webserver.plugins.meta.baike.api",
        "talebook.meta.calibre": "webserver.plugins.meta.calibre.api",
        "talebook.meta.xhsd": "webserver.plugins.meta.xhsd.api",
        "talebook.meta.tomato": "webserver.plugins.meta.tomato.api",
        "talebook.meta.qimao": "webserver.plugins.meta.qimao.api",
        "talebook.meta.neodb": "webserver.plugins.meta.neodb.plugin",
        "talebook.review.hardcover": "webserver.plugins.review.hardcover",
        "talebook.review.neodb": "webserver.plugins.review.neodb",
        "talebook.review.google-books": "webserver.plugins.review.google_books",
        "talebook.review.bangumi": "webserver.plugins.review.bangumi",
        "talebook.review.anilist": "webserver.plugins.review.anilist",
        "talebook.review.file-import": "webserver.plugins.review.file_import",
        "talebook.annotation.brs": "webserver.plugins.annotation.brs",
        "talebook.tool.text-replace": "webserver.plugins.tool.text_replace.provider",
        "talebook.tool.zh-converter": "webserver.plugins.tool.zh_converter.provider",
        "talebook.tool.txt-fixer": "webserver.plugins.tool.txt_fixer.provider",
        "talebook.tool.epub-beautify": "webserver.plugins.tool.epub_beautify.provider",
        "talebook.tool.format-pruning": "webserver.plugins.tool.format_pruning.provider",
        "talebook.tool.epub-repair": "webserver.plugins.tool.epub_repair.provider",
        "talebook.tool.epub-merge": "webserver.plugins.tool.epub_merge_provider",
        "talebook.push.duokan": "webserver.plugins.push.duokan",
        "talebook.push.boox": "webserver.plugins.push.boox",
        "talebook.push.hanwang": "webserver.plugins.push.hanwang",
        "talebook.push.ireader": "webserver.plugins.push.ireader",
        "talebook.push.kindle": "webserver.plugins.push.kindle",
        "talebook.push.dangdang": "webserver.plugins.push.dangdang",
        "talebook.push.purelibro": "webserver.plugins.push.purelibro",
        "talebook.push.koreader": "webserver.plugins.push.koreader",
    }
    providers = {provider.manifest["id"]: provider for provider in REGISTRY.providers()}
    register_source = (plugins_dir / "register.py").read_text(encoding="utf-8")

    if os.name == "nt":
        expected_modules.pop("talebook.source.venera")
    assert set(providers) == set(expected_modules)
    assert {plugin_id: provider.__class__.__module__ for plugin_id, provider in providers.items()} == expected_modules
    for module in expected_modules.values():
        assert "from %s import PROVIDER" % module in register_source
    assert not any(plugin_id.startswith(("talebook.reviews.", "talebook.annotations.")) for plugin_id in providers)


def test_contract_violations_detects_missing_manifest():
    class NoManifest:
        def search_books(self, query, context):
            return []

    problems = contract_violations(NoManifest())
    assert any("manifest" in item for item in problems)


def test_registry_accepts_typed_provider_without_execute():
    """标准能力插件只实现其 Protocol，不再被迫保留通用 execute。"""

    class TypedMetadata:
        manifest = _metadata_manifest("talebook.test.typed-only")

        def search_books(self, query, context):
            return []

        def get_metadata(self, external_id, context):
            return None

        def get_cover(self, cover_url, context):
            return None

        def self_check(self, context):
            return CheckReport(healthy=True, message="ready")

    provider = TypedMetadata()
    PluginRegistry().register(provider)
    assert not hasattr(provider, "execute")

    for builtin in REGISTRY.providers():
        if builtin.manifest["id"].startswith(("talebook.tool.", "talebook.push.")):
            assert not hasattr(builtin, "execute"), builtin.manifest["id"]


def test_registry_rejects_typed_only_test_action_without_self_check():
    class UntestableMetadata:
        manifest = _metadata_manifest("talebook.test.missing-self-check")

        def search_books(self, query, context):
            return []

        def get_metadata(self, external_id, context):
            return None

        def get_cover(self, cover_url, context):
            return None

    with pytest.raises(TypeError) as exc:
        PluginRegistry().register(UntestableMetadata())

    assert "self_check" in str(exc.value)


def test_registry_rejects_provider_without_declared_capability_interface():
    """契约违反在注册期失败，而不是等到用户调用时报通用错误。"""

    class Broken:
        manifest = dict(REGISTRY.providers()[0].manifest)

    Broken.manifest["id"] = "talebook.test.broken-contract"
    registry = PluginRegistry()
    with pytest.raises(TypeError) as exc:
        registry.register(Broken())

    assert "未满足契约" in str(exc.value)
    assert "MetadataProvider" in str(exc.value)


def test_registry_rejects_capability_without_its_typed_interface():
    """声明能力却没有对应方法时，应在注册阶段指出具体接口。"""

    class MissingMetadataMethods:
        manifest = _metadata_manifest("talebook.test.missing-metadata-interface")

    with pytest.raises(TypeError) as exc:
        PluginRegistry().register(MissingMetadataMethods())

    assert "metadata.lookup" in str(exc.value)
    assert "MetadataProvider" in str(exc.value)


def test_registry_rejects_unknown_capability_instead_of_ignoring_it():
    class UnknownCapability:
        manifest = {
            **_metadata_manifest("talebook.test.unknown-capability"),
            "capabilities": ["metadata.unmapped"],
        }

        def search_books(self, query, context):
            return []

        def get_metadata(self, external_id, context):
            return None

        def get_cover(self, cover_url, context):
            return None

    with pytest.raises(TypeError) as exc:
        PluginRegistry().register(UnknownCapability())

    assert "metadata.unmapped" in str(exc.value)
    assert "未知" in str(exc.value)


def test_registry_requires_extra_feature_interface_when_features_are_declared():
    class MissingExtraFeatureInterface:
        manifest = {
            **_metadata_manifest("talebook.test.missing-extra-feature"),
            "extra_features": {
                "inspect": {"mode": "read", "schema": {}, "required_scopes": []},
            },
        }

        def search_books(self, query, context):
            return []

        def get_metadata(self, external_id, context):
            return None

        def get_cover(self, cover_url, context):
            return None

    with pytest.raises(TypeError) as exc:
        PluginRegistry().register(MissingExtraFeatureInterface())

    assert "ExtraFeatureProvider" in str(exc.value)


def test_registry_rejects_book_source_download_mode_mismatch():
    provider = REGISTRY.get("talebook.source.gutenberg")

    class MismatchedSource:
        manifest = {**provider.manifest, "id": "talebook.test.mode-mismatch", "download_mode": "by_chapters"}
        download_mode = "single_book"
        execute = provider.execute
        search = provider.search
        browse = provider.browse
        get_categories = provider.get_categories
        get_book = provider.get_book
        download = provider.download
        get_toc = provider.get_toc
        get_chapter = provider.get_chapter
        self_check = provider.self_check

    with pytest.raises(TypeError) as exc:
        PluginRegistry().register(MismatchedSource())

    assert "download_mode" in str(exc.value)


def test_plugin_context_round_trips_every_documented_key():
    context = PluginContext(
        action="run",
        attempt=2,
        deadline="2026-08-25T00:00:00",
        config={"a": 1},
        cursor={"offset": 3},
        secrets={"token": "unit-test-token"},
        scopes=["books.read"],
        target_external_ids=["x-1"],
        input_data={"allowed_book_ids": [1]},
        platform={"import_allowed_roots": ["/data"]},
    )
    payload = context.as_dict()

    assert set(payload) == {
        "action",
        "attempt",
        "config",
        "cursor",
        "secrets",
        "scopes",
        "target_external_ids",
        "input_data",
        "deadline",
        "platform",
    }
    assert payload["attempt"] == 2
    assert payload["secrets"] == {"token": "unit-test-token"}

    # as_dict 必须返回副本，插件改动不得回写到运行时持有的状态
    payload["config"]["a"] = 999
    assert context.config["a"] == 1


def test_plugin_context_rejects_unknown_field():
    with pytest.raises(TypeError):
        PluginContext(action="run", attempt=1, deadline="", cursors={})
