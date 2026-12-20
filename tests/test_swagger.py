import re
from pathlib import Path
from urllib.parse import urljoin

import yaml


DEFINITION = Path(__file__).resolve().parents[1] / "conf/swagger/definition.yaml"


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
