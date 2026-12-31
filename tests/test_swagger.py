import ast
import itertools
import re
from pathlib import Path
from urllib.parse import urljoin

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFINITION = REPO_ROOT / "conf/swagger/definition.yaml"
HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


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


class _Unknown:
    def __repr__(self):
        return "UNKNOWN"


_UNKNOWN = _Unknown()


class _NameRef:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return "NameRef(%s)" % self.name


class _AttrRef:
    def __init__(self, text):
        self.text = text


_FRAMEWORK_HANDLERS = {
    "web.StaticFileHandler": {"get": (1, 2), "head": (1, 2)},
}


def _bind_target(target, value, env):
    if isinstance(target, ast.Name):
        env[target.id] = value
    elif isinstance(target, (ast.Tuple, ast.List)):
        items = value if isinstance(value, (list, tuple)) else ()
        for index, element in enumerate(target.elts):
            _bind_target(element, items[index] if index < len(items) else _UNKNOWN, env)


def _eval_expr(node, env):
    """Evaluate the literal/formatting subset used by route tables without importing Tornado or Calibre."""
    if node is None:
        return None
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id, _NameRef(node.id))
    if isinstance(node, ast.Attribute):
        return _AttrRef(ast.unparse(node))
    if isinstance(node, (ast.List, ast.Tuple)):
        values = []
        for element in node.elts:
            if isinstance(element, ast.Starred):
                starred = _eval_expr(element.value, env)
                if isinstance(starred, (list, tuple)):
                    values.extend(starred)
            else:
                values.append(_eval_expr(element, env))
        return values if isinstance(node, ast.List) else tuple(values)
    if isinstance(node, ast.Dict):
        return {
            _eval_expr(key, env) if key is not None else None: _eval_expr(value, env)
            for key, value in zip(node.keys, node.values, strict=True)
        }
    if isinstance(node, ast.BinOp):
        left = _eval_expr(node.left, env)
        right = _eval_expr(node.right, env)
        try:
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Mod):
                return left % right
        except (TypeError, ValueError, KeyError):
            return _UNKNOWN
        return _UNKNOWN
    if isinstance(node, ast.ListComp):
        results = []

        def walk(index, scope):
            if index == len(node.generators):
                results.append(_eval_expr(node.elt, scope))
                return
            generator = node.generators[index]
            iterable = _eval_expr(generator.iter, scope)
            if not isinstance(iterable, (list, tuple, dict, range)):
                return
            for item in iterable:
                inner = dict(scope)
                _bind_target(generator.target, item, inner)
                if all(_eval_expr(condition, inner) is not False for condition in generator.ifs):
                    walk(index + 1, inner)

        walk(0, env)
        return results
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "routes":
            return []  # aggregated from the module that defines routes()
        if isinstance(func, ast.Name) and func.id == "routes":
            return []
        return _UNKNOWN
    return _UNKNOWN


def _run_routes_body(body, env):
    for statement in body:
        if isinstance(statement, ast.Return):
            return _eval_expr(statement.value, env)
        if isinstance(statement, ast.Assign):
            value = _eval_expr(statement.value, env)
            for target in statement.targets:
                _bind_target(target, value, env)
        elif isinstance(statement, ast.AugAssign) and isinstance(statement.target, ast.Name):
            value = _eval_expr(statement.value, env)
            current = env.get(statement.target.id, [])
            if isinstance(statement.op, ast.Add) and isinstance(current, list) and isinstance(value, (list, tuple)):
                env[statement.target.id] = current + list(value)
            else:
                env[statement.target.id] = _UNKNOWN
    return None


def _method_arity(function):
    positional = list(function.args.posonlyargs) + list(function.args.args)
    if positional and positional[0].arg == "self":
        positional = positional[1:]
    required = len(positional) - len(function.args.defaults)
    return required, None if function.args.vararg is not None else len(positional)


class _RouteScanner:
    def __init__(self):
        self._classes = {}
        self._by_name = {}

    def add_module(self, module, tree):
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            methods = {}
            for statement in node.body:
                if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)) and statement.name in HTTP_METHODS:
                    methods[statement.name] = _method_arity(statement)
            bases = [base.id if isinstance(base, ast.Name) else ast.unparse(base) for base in node.bases]
            info = (module, node.name, methods, bases)
            self._classes[(module, node.name)] = info
            self._by_name.setdefault(node.name, []).append(info)

    def _lookup(self, module, name):
        info = self._classes.get((module, name))
        if info is not None:
            return info
        candidates = self._by_name.get(name, [])
        return candidates[0] if len(candidates) == 1 else None

    def methods_for(self, ref, module):
        if isinstance(ref, _AttrRef) and ref.text in _FRAMEWORK_HANDLERS:
            return _FRAMEWORK_HANDLERS[ref.text]
        if not isinstance(ref, _NameRef):
            return {}
        info = self._lookup(module, ref.name)
        if info is None:
            return {}
        methods = {}
        pending = [info]
        seen = set()
        while pending:
            current_module, current_name, current_methods, bases = pending.pop()
            if (current_module, current_name) in seen:
                continue
            seen.add((current_module, current_name))
            for name, arity in current_methods.items():
                methods.setdefault(name, arity)
            for base in bases:
                if base in _FRAMEWORK_HANDLERS:
                    for name, arity in _FRAMEWORK_HANDLERS[base].items():
                        methods.setdefault(name, arity)
                    continue
                base_info = self._lookup(current_module, base)
                if base_info is not None:
                    pending.append(base_info)
        return methods


def _module_routes(tree, module, scanner):
    env = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            value = _eval_expr(node.value, env)
            for target in node.targets:
                _bind_target(target, value, env)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            _bind_target(node.target, _eval_expr(node.value, env), env)
    for node in tree.body:
        if not (isinstance(node, ast.FunctionDef) and node.name == "routes"):
            continue
        result = _run_routes_body(node.body, dict(env))
        if not isinstance(result, (list, tuple)):
            continue
        for entry in result:
            assert isinstance(entry, (list, tuple)) and len(entry) in (2, 3), (module, entry)
            pattern = entry[0]
            assert isinstance(pattern, str), (module, entry)
            if not pattern.startswith("/api/"):
                continue
            groups = re.compile(pattern).groups
            methods = {
                method
                for method, (required, maximum) in scanner.methods_for(entry[1], module).items()
                if required <= groups and (maximum is None or groups <= maximum)
            }
            yield pattern, methods


def _collect_api_routes(sources):
    scanner = _RouteScanner()
    trees = {}
    for module, source in sorted(sources.items()):
        tree = ast.parse(source)
        trees[module] = tree
        if module != "webserver/handlers/base.py":
            scanner.add_module(module, tree)
    routes = {}
    for module, tree in trees.items():
        for pattern, methods in _module_routes(tree, module, scanner):
            routes.setdefault(pattern, set()).update(methods)
    return {pattern: frozenset(methods) for pattern, methods in routes.items()}


def _read_module_sources(root=REPO_ROOT):
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted((root / "webserver").rglob("*.py"))
    }


def _registered_api_routes():
    return _collect_api_routes(_read_module_sources())


def _swagger_candidates(paths):
    samples = ["1", "10", "x", "epub", "a" * 32, "123e4567-e89b-12d3-a456-426614174000"]
    candidates = []
    for path in paths:
        names = re.findall(r"\{([^}]+)\}", path)
        if not names:
            candidates.append((path, path))
            continue
        for combo in itertools.product(samples, repeat=len(names)):
            candidate = path
            for name, value in zip(names, combo, strict=True):
                candidate = candidate.replace("{" + name + "}", value, 1)
            candidates.append((candidate, path))
    return candidates


def _swagger_gaps(routes, paths):
    candidates = _swagger_candidates(paths)
    missing_routes = []
    missing_methods = []
    for pattern, methods in sorted(routes.items()):
        regex = re.compile("^" + pattern + "$")
        matched = {path for candidate, path in candidates if regex.match(candidate)}
        if not matched:
            missing_routes.append(pattern)
            continue
        documented = {method for path in matched for method in paths[path] if method in HTTP_METHODS}
        gap = set(methods) - documented
        if gap:
            missing_methods.append((pattern, sorted(gap)))
    return missing_routes, missing_methods


def test_swagger_documents_every_registered_api_route():
    paths = yaml.safe_load(DEFINITION.read_text(encoding="utf-8"))["paths"]
    missing_routes, _ = _swagger_gaps(_registered_api_routes(), paths)
    assert missing_routes == []


def test_swagger_documents_every_registered_api_method():
    paths = yaml.safe_load(DEFINITION.read_text(encoding="utf-8"))["paths"]
    _, missing_methods = _swagger_gaps(_registered_api_routes(), paths)
    assert missing_methods == []


def test_swagger_route_scanner_collects_triple_and_dynamic_routes():
    routes = _registered_api_routes()
    for tool, verb in (
        ("text-replace", "preview"),
        ("text-replace", "run"),
        ("txt-fixer", "analyze"),
        ("txt-fixer", "run"),
        ("zh-converter", "run"),
        ("epub-beautify", "preview"),
        ("epub-beautify", "run"),
    ):
        pattern = "/api/plugins/tools/%s/%s" % (tool, verb)
        assert pattern in routes
        assert routes[pattern] == frozenset({"post"})

    synthetic = """
TOOLS = (("alpha", "run"), ("beta", "preview"))

class DemoHandler:
    def get(self, item_id=None):
        pass

    def post(self, item_id):
        pass

class CollectionHandler:
    def get(self):
        pass

    def post(self):
        pass

def routes():
    return [
        ("/api/demo/%s/([0-9]+)" % name, DemoHandler, {"name": name}) for name, action in TOOLS
    ] + [
        ("/api/demo/collection", CollectionHandler, {"flag": True}),
        ("/api/demo/scoped", DemoHandler),
    ]
"""
    scanned = _collect_api_routes({"webserver/handlers/synthetic.py": synthetic})
    assert scanned == {
        "/api/demo/alpha/([0-9]+)": frozenset({"get", "post"}),
        "/api/demo/beta/([0-9]+)": frozenset({"get", "post"}),
        "/api/demo/collection": frozenset({"get", "post"}),
        "/api/demo/scoped": frozenset({"get"}),
    }


def test_swagger_gap_detection_reports_missing_routes_and_methods():
    paths = {
        "/api/demo/{name}": {"get": {}},
        "/api/other": {"post": {}},
    }
    routes = {
        "/api/demo/([a-z]+)": frozenset({"get", "post"}),
        "/api/undocumented": frozenset({"get"}),
    }
    missing_routes, missing_methods = _swagger_gaps(routes, paths)
    assert missing_routes == ["/api/undocumented"]
    assert missing_methods == [("/api/demo/([a-z]+)", ["post"])]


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

    sync = paths["/kobo/{token}/v1/library/sync"]
    assert [parameter["name"] for parameter in sync["parameters"]] == ["token"]
    assert sync["get"]["responses"]["200"]["content"]["application/json"]["schema"]["type"] == "array"
    assert "x-kobo-synctoken" in sync["get"]["responses"]["200"]["headers"]
    for path in (
        "/kobo/{token}",
        "/kobo/{token}/v1/initialization",
        "/kobo/{token}/v1/auth/{action}",
        "/kobo/{token}/v1/user/add-device",
        "/kobo/{token}/oauth/.well-known/openid-configuration",
        "/kobo/{token}/oauth/{subpath}",
        "/kobo/{token}/v1/library/{resource}",
        "/kobo/{token}/v1/library/{book_id}/metadata",
        "/kobo/{token}/v1/library/{book_id}/state",
        "/kobo/{token}/v1/library/{book_id}",
        "/kobo/{token}/v1/download/{filename}",
        "/kobo/{token}/{image_id}/{width}/{height}/{quality}/{is_greyscale}/image.jpg",
        "/kobo/{token}/{image_id}/{width}/{height}/{quality}/image.jpg",
        "/kobo/{token}/{subpath}",
    ):
        assert path in paths, path
        assert "get" in paths[path] or "post" in paths[path], path
