import ast
import itertools
import re
from pathlib import Path
from urllib.parse import urljoin

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFINITION = REPO_ROOT / "conf/swagger/definition.yaml"


def test_swagger_path_parameters_and_api_root():
    definition = yaml.safe_load(DEFINITION.read_text(encoding="utf-8"))
    server = definition["servers"][0]["url"]
    assert urljoin("/docs/api/definition.yaml", server) == "/"
    assert urljoin("/library/docs/api/definition.yaml", server) == "/library/"

    for path, item in definition["paths"].items():
        parameters = item.get("parameters", [])
        assert re.findall(r"\{(\w+)\}", path) == [parameter["name"] for parameter in parameters], path
        assert all(parameter["in"] == "path" and parameter["required"] for parameter in parameters), path


def test_swagger_documents_key_operation_groups_and_deprecations():
    paths = yaml.safe_load(DEFINITION.read_text(encoding="utf-8"))["paths"]
    assert paths["/api/plugins"]["get"]["tags"] == ["user - plugins | 插件"]
    assert paths["/api/admin/plugins"]["get"]["tags"] == ["admin - plugins | 插件"]
    assert paths["/api/book/{book_id}/reader-bootstrap"]["get"]["tags"] == ["user - book_reading | 书籍阅读"]
    assert paths["/api/book/{book_id}/readstate"]["post"]["tags"] == ["user - reading_state | 书架（包含阅读状态）"]
    assert paths["/api/admin/scan/mark"]["post"]["deprecated"] is True
    assert not paths["/api/admin/scan/run"]["post"].get("deprecated")
    shelf = paths["/api/book/{book_id}/shelf"]
    assert shelf["get"]["deprecated"] is True
    assert not shelf["post"].get("deprecated")

    response = paths["/api/book/{book_id}.{format}"]["head"]["responses"]["200"]
    assert {"ETag", "Last-Modified", "Accept-Ranges"} <= response["headers"].keys()
    assert "content" not in response


def _registered_api_routes():
    routes = set()
    for source in sorted((REPO_ROOT / "webserver/handlers").glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Tuple) or len(node.elts) != 2:
                continue
            route = node.elts[0]
            if isinstance(route, ast.Constant) and isinstance(route.value, str) and route.value.startswith("/api/"):
                routes.add(route.value)
    return routes


def test_swagger_documents_every_registered_api_route():
    paths = yaml.safe_load(DEFINITION.read_text(encoding="utf-8"))["paths"]
    samples = ["1", "10", "x", "epub", "a" * 32, "123e4567-e89b-12d3-a456-426614174000"]
    candidates = set()
    for path in paths:
        names = re.findall(r"\{([^}]+)\}", path)
        if not names:
            candidates.add(path)
            continue
        for combo in itertools.product(samples, repeat=len(names)):
            candidate = path
            for name, value in zip(names, combo, strict=True):
                candidate = candidate.replace("{" + name + "}", value, 1)
            candidates.add(candidate)
    missing = []
    for route in sorted(_registered_api_routes()):
        pattern = re.compile("^" + route + "$")
        if not any(pattern.match(candidate) for candidate in candidates):
            missing.append(route)
    assert missing == []


def test_swagger_kobo_reading_services_contract_and_protocol_boundary():
    definition = yaml.safe_load(DEFINITION.read_text(encoding="utf-8"))
    paths = definition["paths"]
    assert "/kobo/" in definition["info"]["description"]
    scheme = definition["components"]["securitySchemes"]["koboBearer"]
    assert scheme["type"] == "http"
    assert scheme["scheme"] == "bearer"

    storage = paths["/api/UserStorage/{subpath}"]
    assert [parameter["name"] for parameter in storage["parameters"]] == ["subpath"]
    assert storage["parameters"][0]["in"] == "path"
    assert storage["parameters"][0]["required"] is True
    for method in ("get", "post", "put", "patch", "delete"):
        operation = storage[method]
        assert {"koboBearer": []} in operation["security"]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"]["type"] == "object"
    metadata_schema = storage["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert {"continuationToken", "metadata"} <= metadata_schema["properties"].keys()

    notebooks = paths["/api/internal/notebooks"]
    assert {"get", "post"} <= notebooks.keys()
    for method in ("get", "post"):
        operation = notebooks[method]
        assert {"koboBearer": []} in operation["security"]
        schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema["type"] == "object"
        assert {"data", "totalResults"} <= schema["properties"].keys()
