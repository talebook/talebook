"""Small builders for the checked-in API contracts."""

STRING = {"type": "string"}
INTEGER = {"type": "integer"}
NUMBER = {"type": "number"}
BOOLEAN = {"type": "boolean"}
OBJECT = {"type": "object"}
BINARY = {"type": "string", "format": "binary"}

PUBLIC = "访客可访问，仍受站点访问码与资源可见性约束。"
LOGIN = "需要登录。"
ADMIN = "需要站点管理员权限。"
OWNER = "需要登录，并拥有此书或具有管理员权限。"
INTERNAL = "仅供服务内部调用。"

SECURITY_SCHEMES = {
    "basicAuth": {"type": "http", "scheme": "basic"},
    "userCookie": {"type": "apiKey", "in": "cookie", "name": "user_id"},
    "sessionTime": {"type": "apiKey", "in": "cookie", "name": "lt"},
}
SESSION_OR_BASIC = [{"userCookie": [], "sessionTime": []}, {"basicAuth": []}]


def array(items=OBJECT):
    return {"type": "array", "items": items}


def object_schema(properties, required=()):
    schema = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    return schema


def enum(*values, default=None):
    data_type = "integer" if isinstance(values[0], int) else "string"
    schema = {"type": data_type, "enum": list(values)}
    if default is not None:
        schema["default"] = default
    return schema


def request_body(fields=None, required=(), *, media="application/json", schema=None, description="", required_body=None):
    result = {
        "required": bool(required) if required_body is None else required_body,
        "content": {media: {"schema": schema if schema is not None else object_schema(fields or {}, required)}},
    }
    if description:
        result["description"] = description
    return result


def form(fields, required=(), *, description=""):
    return request_body(fields, required, media="application/x-www-form-urlencoded", description=description)


def upload(fields, required=(), *, description=""):
    return request_body(fields, required, media="multipart/form-data", description=description)


def _sample(schema):
    if "example" in schema:
        return schema["example"]
    if "default" in schema:
        return schema["default"]
    if "enum" in schema:
        return schema["enum"][0]
    if "oneOf" in schema:
        return _sample(schema["oneOf"][0])
    if schema["type"] == "object":
        return {name: _sample(value) for name, value in schema.get("properties", {}).items()}
    if schema.get("format") == "date-time":
        return "2026-12-10T09:00:00+08:00"
    return {"string": "示例", "integer": 1, "number": 1.0, "boolean": False, "array": []}[schema["type"]]


def json_response(fields=None, *, errors=(), err="ok", msg=True, example=None, description="JSON 响应。"):
    properties = {}
    if err is not None or errors:
        properties["err"] = {**STRING, "example": err or errors[0]}
    if msg:
        properties["msg"] = {**STRING, "example": ""}
    properties.update(fields or {})
    if errors:
        description += " 业务结果由 err 表示。常见错误包括 " + "、".join(errors) + "。"
    schema = object_schema(properties)
    return {
        "description": description,
        "content": {
            "application/json": {
                "schema": schema,
                "example": example if example is not None else _sample(schema),
            }
        },
    }


def media_response(description, media_types, schema=BINARY):
    return {"description": description, "content": {media: {"schema": schema} for media in media_types}}


def operation(
    summary,
    access,
    *,
    query=None,
    headers=None,
    required_query=(),
    required_headers=(),
    body=None,
    fields=None,
    errors=(),
    responses=None,
    description="",
    example=None,
    err="ok",
    msg=True,
    deprecated=False,
    optional_session=False,
):
    parameters = []
    for location, schemas, required in (("query", query, required_query), ("header", headers, required_headers)):
        parameters.extend(
            {"name": name, "in": location, "required": name in required, "schema": schema}
            for name, schema in (schemas or {}).items()
        )
    if responses is None:
        if access in (LOGIN, ADMIN, OWNER):
            errors = (*errors, "user.need_login")
        if access == ADMIN:
            errors = (*errors, "permission.not_admin")
        responses = {"200": json_response(fields, errors=errors, err=err, msg=msg, example=example)}
    security = [] if access in (PUBLIC, INTERNAL) else SESSION_OR_BASIC
    if optional_session:
        security = [{}, *SESSION_OR_BASIC]
    result = {
        "summary": summary,
        "description": " ".join(part for part in (access, description) if part),
        "security": security,
        "responses": responses,
    }
    if parameters:
        result["parameters"] = parameters
    if body is not None:
        result["requestBody"] = body
    if deprecated:
        result["deprecated"] = True
    return result


PAGING = {
    "start": {**INTEGER, "minimum": 0, "default": 0, "description": "从 0 开始的结果偏移量。"},
    "size": {**INTEGER, "minimum": 1, "description": "返回条数，上限受站点配置约束。"},
}
BOOK_SUMMARY = object_schema(
    {
        "id": INTEGER,
        "title": {**STRING, "example": "三体"},
        "authors": array(STRING),
        "author": {**STRING, "example": "刘慈欣"},
        "author_sort": STRING,
        "rating": {**NUMBER, "nullable": True},
        "timestamp": STRING,
        "pubdate": STRING,
        "tag": STRING,
        "tags": array(STRING),
        "publisher": STRING,
        "comments": STRING,
        "series": {**STRING, "nullable": True},
        "language": {**STRING, "nullable": True},
        "isbn": {**STRING, "nullable": True},
        "img": STRING,
        "thumb": STRING,
        "collector": {**STRING, "nullable": True},
        "count_visit": INTEGER,
        "count_download": INTEGER,
        "media_type": STRING,
        "media_type_locked": BOOLEAN,
        "online_readable": BOOLEAN,
    }
)
BOOK_LIST = {"title": STRING, "total": INTEGER, "books": array(BOOK_SUMMARY)}
