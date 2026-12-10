import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tornado import testing, web

from webserver import handlers
from webserver.handlers import swagger


SWAGGER_CONFIG = Path(__file__).resolve().parents[1] / "conf/swagger/swagger-initializer.js"
STOCK_INDEX = b'<html><div id="swagger-ui"></div><script src="./swagger-initializer.js"></script></html>'


class TestSwagger(testing.AsyncHTTPTestCase):
    def get_app(self):
        assets = self.enterContext(TemporaryDirectory())
        Path(assets, "index.html").write_bytes(STOCK_INDEX)
        Path(assets, "swagger-initializer.js").write_bytes(SWAGGER_CONFIG.read_bytes())
        for asset in (
            "swagger-ui.css",
            "index.css",
            "api-contents.css",
            "api-contents.js",
            "swagger-ui-bundle.js",
            "swagger-ui-standalone-preset.js",
            "favicon-16x16.png",
            "favicon-32x32.png",
        ):
            Path(assets, asset).write_bytes(asset.encode())
        self.enterContext(patch("webserver.base_path.BASE_PATH", "/library"))
        with (
            patch.dict(os.environ, {"TALEBOOK_UPGRADE_MODE": "dev"}),
            patch.object(swagger, "ASSETS_PATH", assets),
        ):
            return web.Application(handlers.routes())

    def test_docs_load_at_the_public_subpath(self):
        response = self.fetch("/docs/api", follow_redirects=False)
        self.assertEqual(response.code, 302)
        self.assertEqual(response.headers["Location"], "/library/docs/api/")

        page = self.fetch("/docs/api/")
        self.assertEqual(page.code, 200)
        self.assertEqual(page.body, STOCK_INDEX)
        config = self.fetch("/docs/api/swagger-initializer.js")
        self.assertEqual(config.code, 200)
        self.assertEqual(config.body, SWAGGER_CONFIG.read_bytes())
        for option in (
            b"./definition.json",
            b"supportedSubmitMethods: []",
            b"docExpansion: 'none'",
            b"filter: true",
            b"deepLinking: true",
            b"validatorUrl: null",
        ):
            self.assertIn(option, config.body)
        for asset in (
            "swagger-ui.css",
            "index.css",
            "api-contents.css",
            "api-contents.js",
            "swagger-ui-bundle.js",
            "swagger-ui-standalone-preset.js",
            "favicon-16x16.png",
            "favicon-32x32.png",
        ):
            with self.subTest(asset=asset):
                self.assertEqual(self.fetch("/docs/api/" + asset).body, asset.encode())
        self.assertEqual(self.fetch("/docs/api/README.md").code, 404)

    def test_previous_document_paths_are_unregistered(self):
        for path in ("/api/docs/", "/api/openapi.json", "/api/definition.json", "/docs/apis/definition.json"):
            with self.subTest(path=path):
                self.assertEqual(self.fetch(path, follow_redirects=False).code, 404)

    def test_openapi_lists_real_methods_and_examples(self):
        response = self.fetch("/docs/api/definition.json")
        self.assertEqual(response.code, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("application/json"))
        spec = json.loads(response.body)
        self.assertEqual(spec["openapi"], "3.0.3")
        self.assertEqual(spec["servers"], [{"url": "/library"}])
        paths = spec["paths"]
        self.assertIn("patch", paths["/api/audio-session/{session_id}"])
        self.assertIn("post", paths["/api/audio-session/{session_id}/close"])
        self.assertNotIn("post", paths["/api/favorites"])
        self.assertNotIn("post", paths["/api/shelf"])
        self.assertIn("get", paths["/api/book/{book_id}.{format}"])
        response = paths["/api/book/{book_id}.{format}"]["head"]["responses"]["200"]
        self.assertIn("ETag", response["headers"])
        self.assertIn("Last-Modified", response["headers"])
        self.assertNotIn("content", response)
        self.assertNotIn("head", paths["/api/index"])
        self.assertNotIn("head", paths["/api/admin/ssl"])
        self.assertIn("get", paths["/api/author/{name}"])
        self.assertIn("post", paths["/api/admin/plugins/{plugin_key}/metadata/search"])
        self.assertNotIn("/docs/api/", paths)
        self.assertNotIn("/docs/api/definition.json", paths)
        for path in ("/api/index", "/api/search", "/api/book/{book_id}", "/api/user/info"):
            with self.subTest(path=path):
                content = paths[path]["get"]["responses"]["200"]["content"]
                self.assertIn("example", content["application/json"])
        plugin_runs = paths["/api/plugins/runs"]["get"]
        self.assertEqual(plugin_runs["summary"], "查看个人插件运行历史")
        self.assertIn("最近 100 条", plugin_runs["description"])
        example = plugin_runs["responses"]["200"]["content"]["application/json"]["example"]
        self.assertEqual(example["runs"][0]["status"], "running")
        search_parameters = paths["/api/search"]["get"]["parameters"]
        self.assertEqual([p["name"] for p in search_parameters if p["required"]], ["name"])

    def test_all_operations_have_non_placeholder_contracts(self):
        spec = json.loads(self.fetch("/docs/api/definition.json").body)
        self.assertEqual(set(spec["components"]["securitySchemes"]), {"basicAuth", "userCookie", "sessionTime"})
        for path, item in spec["paths"].items():
            for method in item.keys() & set(swagger.HTTP_METHODS):
                with self.subTest(path=path, method=method):
                    operation = item[method]
                    self.assertRegex(operation["summary"], r"[\u4e00-\u9fff]")
                    self.assertTrue(operation["description"])
                    self.assertIn("security", operation)
                    responses = operation["responses"]
                    self.assertTrue(responses)
                    for status, response in responses.items():
                        self.assertRegex(status, r"^[1-5][0-9]{2}$")
                        self.assertTrue(response["description"])
                        if "application/json" in response.get("content", {}):
                            definition = response["content"]["application/json"]
                            self.assertTrue(definition["schema"]["properties"])
                            self.assertIn("example", definition)

    def test_docs_reject_missing_and_unused_contracts(self):
        with patch.dict(os.environ, {"TALEBOOK_UPGRADE_MODE": "spa"}):
            routes = handlers.routes()
        contracts = dict(swagger.CONTRACTS)
        del contracts["LibraryBook.get"]
        with patch.object(swagger, "CONTRACTS", contracts), self.assertRaisesRegex(ValueError, "GET /api/library"):
            swagger.build_openapi(routes)
        contracts = {**swagger.CONTRACTS, "RemovedHandler.get": {}}
        with (
            patch.object(swagger, "CONTRACTS", contracts),
            self.assertRaisesRegex(ValueError, "Unused OpenAPI contracts: RemovedHandler.get"),
        ):
            swagger.build_openapi(routes)

    def test_documents_real_request_locations_and_media_types(self):
        paths = json.loads(self.fetch("/docs/api/definition.json").body)["paths"]
        library = paths["/api/library"]["get"]
        self.assertEqual(
            {p["name"] for p in library["parameters"] if p["in"] == "query"},
            {"start", "size", "author", "publisher", "tag", "format", "stream"},
        )
        self.assertIn("application/x-ndjson", library["responses"]["200"]["content"])

        chunk = paths["/api/book/upload/chunk"]["post"]
        media = chunk["requestBody"]["content"]["multipart/form-data"]["schema"]
        self.assertEqual(set(media["required"]), {"upload_id", "chunk_index", "total_chunks", "chunk"})
        self.assertEqual(media["properties"]["chunk"]["format"], "binary")
        self.assertIn({}, chunk["security"])

        login = paths["/api/user/sign_in"]["post"]
        media = login["requestBody"]["content"]["application/x-www-form-urlencoded"]["schema"]
        self.assertEqual(set(media["required"]), {"username", "password"})

        progress = paths["/api/book/{book_id}/progress/conditional/{book_format}"]["post"]
        forms = progress["requestBody"]["content"]["application/json"]["schema"]["oneOf"]
        self.assertEqual([form["properties"]["operation"]["enum"][0] for form in forms], ["save", "keep"])
        self.assertIn("position", forms[0]["required"])
        self.assertNotIn("position", forms[1]["properties"])

        download = paths["/api/book/{book_id}.{format}"]["get"]
        self.assertIn("Range", {p["name"] for p in download["parameters"] if p["in"] == "header"})
        self.assertEqual(download["responses"]["206"]["content"]["application/octet-stream"]["schema"]["format"], "binary")

    def test_plugin_history_and_legacy_contracts(self):
        paths = json.loads(self.fetch("/docs/api/definition.json").body)["paths"]
        user = paths["/api/plugins/runs"]["get"]
        self.assertNotIn("parameters", user)
        self.assertNotIn("requestBody", user)
        self.assertIn({"basicAuth": []}, user["security"])

        admin = paths["/api/admin/plugins/runs"]["get"]
        self.assertEqual({p["name"] for p in admin["parameters"]}, {"connection_id", "include_items"})

        old = paths["/api/plugins/tools/epub-beautify/preview"]["post"]
        self.assertTrue(old["deprecated"])
        self.assertIn("/api/plugins/talebook.tool.epub-beautify/exec/tool.preview", old["description"])
        self.assertEqual(old["requestBody"]["content"]["application/json"]["schema"]["required"], ["book_id"])
        self.assertEqual(paths["/api/plugins/tools/epub-beautify/run"]["post"]["tags"], ["admin - plugins | 插件"])
        self.assertIn("GET /api/book-sources/browse", paths["/api/network/explore"]["get"]["description"])
        self.assertTrue(paths["/api/network/explore"]["get"]["deprecated"])

    def test_scan_mark_documents_the_success_response(self):
        paths = json.loads(self.fetch("/docs/api/definition.json").body)["paths"]
        mark = paths["/api/admin/scan/mark"]["post"]
        self.assertTrue(mark["deprecated"])
        self.assertEqual(
            mark["responses"]["200"]["content"]["application/json"]["example"],
            {
                "err": "ok",
                "msg": "发送成功",
            },
        )

    def test_deprecation_is_documented_per_operation(self):
        paths = json.loads(self.fetch("/docs/api/definition.json").body)["paths"]
        for path, method in (
            ("/api/admin/book/kindleconvert", "get"),
            ("/api/admin/scan/status", "get"),
            ("/api/admin/import/status", "get"),
            ("/api/admin/import/watch/status", "get"),
            ("/api/book/{book_id}/favorite", "get"),
            ("/api/book/{book_id}/shelf", "get"),
            ("/api/active/{username}/{code}", "post"),
            ("/api/audio-session/{session_id}/close", "patch"),
            ("/api/author/{name}/update", "post"),
            ("/api/publisher/{name}/update", "post"),
        ):
            with self.subTest(path=path, method=method):
                self.assertTrue(paths[path][method]["deprecated"])

        for path, method in (
            ("/api/admin/book/kindleconvert", "post"),
            ("/api/admin/scan/run", "post"),
            ("/api/admin/import/task", "get"),
            ("/api/book/{book_id}/favorite", "post"),
            ("/api/book/{book_id}/shelf", "post"),
            ("/api/active/{username}/{code}", "get"),
            ("/api/audio-session/{session_id}/close", "post"),
            ("/api/admin/opds/import/failed", "get"),
            ("/api/admin/opds/import/retry", "post"),
        ):
            with self.subTest(path=path, method=method):
                self.assertFalse(paths[path][method].get("deprecated", False))

        compatibility = paths["/api/network/search"]["get"]
        self.assertTrue(compatibility["deprecated"])
        self.assertIn("Moke 版本 f7fcaf3", compatibility["description"])
        self.assertIn("GET /api/book-sources/search", compatibility["description"])

    def test_book_resource_paths_appear_together_in_path_order(self):
        spec = json.loads(self.fetch("/docs/api/definition.json").body)
        paths = spec["paths"]
        book_paths = sorted(path for path in paths if path.startswith("/api/book/{book_id}"))
        self.assertEqual(list(paths)[: len(book_paths)], book_paths)
        self.assertEqual(book_paths[0], "/api/book/{book_id}")
        self.assertIn("/api/book/{book_id}.{format}", book_paths)
        for path in (
            "/api/book/{book_id}",
            "/api/book/{book_id}.{format}",
            "/api/book/{book_id}/annotations",
        ):
            with self.subTest(path=path):
                self.assertEqual(paths[path]["get"]["tags"], ["user - book_detail | 书籍详情与操作"])
        self.assertEqual(paths["/api/book/upload"]["post"]["tags"], ["user - book | 书库与上传"])

    def test_groups_by_domain_across_route_families(self):
        paths = json.loads(self.fetch("/docs/api/definition.json").body)["paths"]
        for path, method, tag in (
            ("/api/book/{book_id}/audio-backups", "delete", "admin - audiobook | 有声书"),
            ("/api/book/{book_id}/audio-jobs", "post", "user - audiobook | 有声书"),
            ("/api/audio/{edition_id}", "patch", "admin - audiobook | 有声书"),
            ("/api/admin/users/batch", "post", "admin - account | 账户"),
            ("/api/admin/book/list", "get", "admin - library | 书库管理"),
            ("/api/admin/library/reconnect", "post", "admin - library | 书库管理"),
            ("/api/admin/trash", "get", "admin - library | 书库管理"),
            ("/api/admin/opds/import/status", "get", "admin - opds | OPDS 订阅源与导入"),
            ("/api/admin/opds/sources", "get", "admin - opds | OPDS 订阅源与导入"),
            ("/api/admin/update", "get", "admin - upgrade | 版本与升级"),
            ("/api/admin/upgrade", "post", "admin - upgrade | 版本与升级"),
            ("/api/admin/settings", "get", "admin - system | 系统管理"),
            ("/api/reading/stats", "get", "user - reading_state | 书架（包含阅读状态）"),
            ("/api/favorites", "get", "user - reading_state | 书架（包含阅读状态）"),
            ("/api/book/{book_id}/readstate", "get", "user - reading_state | 书架（包含阅读状态）"),
            ("/api/book/{book_id}/readstate", "post", "user - reading_state | 书架（包含阅读状态）"),
        ):
            with self.subTest(path=path, method=method):
                self.assertEqual(paths[path][method]["tags"], [tag])

    def test_book_reading_operations_have_their_own_group(self):
        spec = json.loads(self.fetch("/docs/api/definition.json").body)
        reading_tag = "user - book_reading | 书籍阅读"
        self.assertIn({"name": reading_tag}, spec["tags"])
        actual = {
            (path, method)
            for path, item in spec["paths"].items()
            for method in item.keys() & set(swagger.HTTP_METHODS)
            if item[method]["tags"] == [reading_tag]
        }
        self.assertEqual(
            actual,
            {
                ("/api/book/{book_id}/reader-bootstrap", "get"),
                ("/api/book/txt/init", "get"),
                ("/api/read/txt", "get"),
                ("/api/book/{book_id}/comic/pages", "get"),
                ("/api/book/{book_id}/comic/pages/{page_index}", "get"),
                ("/api/book/{book_id}/comic/progress", "get"),
                ("/api/book/{book_id}/comic/progress", "post"),
                ("/api/book/{book_id}/progress", "get"),
                ("/api/book/{book_id}/progress", "post"),
                ("/api/book/{book_id}/progress/conditional/{book_format}", "get"),
                ("/api/book/{book_id}/progress/conditional/{book_format}", "post"),
                ("/api/reading-progress/conditional", "get"),
                ("/api/kosync", "post"),
            },
        )

    def test_admin_and_user_apis_have_separate_swagger_groups(self):
        spec = json.loads(self.fetch("/docs/api/definition.json").body)
        paths = spec["paths"]
        tags = [tag["name"] for tag in spec["tags"]]
        audiences = [tag.split(" - ", 1)[0] for tag in tags]
        self.assertEqual(audiences, sorted(audiences, key=lambda name: name == "admin"))
        self.assertEqual(set(audiences), {"user", "admin"})
        self.assertEqual(tags[0], "user - book_detail | 书籍详情与操作")
        for tag in tags:
            self.assertRegex(tag, r"^(user|admin) - [a-z][a-z0-9_]* \| [^|]*[\u4e00-\u9fff][^|]*$")
        self.assertIn("user - captcha | 验证码", tags)
        self.assertIn("admin - opds | OPDS 订阅源与导入", tags)

        for path, method, tag in (
            ("/api/admin/plugins", "get", "admin - plugins | 插件"),
            ("/api/admin/plugins/connections", "get", "admin - plugins | 插件"),
            ("/api/admin/plugins/{plugin_key}/metadata/search", "post", "admin - plugins | 插件"),
            ("/api/plugins/tools/book-actions", "get", "admin - plugins | 插件"),
            ("/api/plugins", "get", "user - plugins | 插件"),
            ("/api/plugins/connections", "get", "user - plugins | 插件"),
            ("/api/plugins/tools/books", "get", "user - plugins | 插件"),
            ("/api/plugins/{plugin_key}/exec/{action}", "post", "user - plugins | 插件"),
            ("/api/book/{book_id}/audios", "get", "user - audiobook | 有声书"),
            ("/api/book/{book_id}/audios", "delete", "admin - audiobook | 有声书"),
            ("/api/themes/activate", "post", "admin - theme | 主题"),
            ("/api/themes/active", "get", "user - theme | 主题"),
        ):
            with self.subTest(path=path, method=method):
                self.assertEqual(paths[path][method]["tags"], [tag])

        for path, method in swagger.MANAGEMENT_OPERATIONS:
            self.assertTrue(paths[path][method]["tags"][0].startswith("admin - "))

        for path, item in paths.items():
            if path.startswith("/api/admin/"):
                for method in item.keys() & set(swagger.HTTP_METHODS):
                    self.assertTrue(item[method]["tags"][0].startswith("admin - "))

    def test_all_api_routes_have_openapi_paths(self):
        with patch.dict(os.environ, {"TALEBOOK_UPGRADE_MODE": "spa"}):
            routes = handlers.routes()
        expected = {route for route, *_ in routes if route.startswith("/api/")}
        paths = swagger.build_openapi(routes)["paths"]
        self.assertEqual({item["x-talebook-route"] for item in paths.values()}, expected)
        for path, item in paths.items():
            with self.subTest(path=path):
                parameters = item.get("parameters", [])
                self.assertEqual(re.findall(r"\{(\w+)\}", path), [parameter["name"] for parameter in parameters])
                self.assertTrue(all(p["required"] and p["in"] == "path" for p in parameters))


class TestSwaggerDisabled(testing.AsyncHTTPTestCase):
    def get_app(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TALEBOOK_UPGRADE_MODE", None)
            return web.Application(handlers.routes())

    def test_document_routes_are_closed_by_default(self):
        for path in ("/docs/api", "/docs/api/", "/docs/api/swagger-ui.css", "/docs/api/definition.json"):
            with self.subTest(path=path):
                self.assertEqual(self.fetch(path, follow_redirects=False).code, 404)
