"""Bounded candidate JSON Schema subset. No refs, imports, regex or IO."""

from typing import Any, cast

from .types import Schema, bounded_json

SUPPORTED = frozenset(
    {
        "$schema",
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "minItems",
        "maxItems",
    }
)
TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})
SECRET_NAMES = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "apikey",
        "authorization",
        "credential",
        "credentials",
        "connectionstring",
        "privatekey",
    }
)


def _schema_types(value: object) -> tuple[str, ...]:
    if type(value) is str and value in TYPES:
        return (value,)
    if (
        type(value) is list
        and len(value) == 2
        and type(value[0]) is str
        and value[0] in TYPES - {"null"}
        and value[1] == "null"
    ):
        return (value[0], "null")
    raise ValueError("unapproved nullable schema type")


def secret_name(name: str) -> bool:
    normalized = "".join(c for c in name.lower() if c.isalnum())
    parts = name.lower().replace("-", "_").replace(".", "_").split("_")
    return normalized in SECRET_NAMES or any(p in SECRET_NAMES for p in parts)


def check_schema(schema: Schema) -> dict[str, Any]:
    schema = Schema.model_validate(schema)
    bounded_json(schema.document)
    if type(schema.document) is not dict or schema.document.get("type") != "object":
        raise ValueError("object schema required")
    document = cast(dict[str, Any], schema.document)
    stack: list[tuple[Any, int]] = [(document, 0)]
    while stack:
        node, depth = stack.pop()
        if type(node) is not dict or depth > 16 or set(node) - SUPPORTED:
            raise ValueError("unapproved schema subset")
        kinds = _schema_types(node.get("type"))
        if (
            "$schema" in node
            and node["$schema"] != "https://json-schema.org/draft/2020-12/schema"
        ):
            raise ValueError("schema dialect mismatch")
        for lower, upper, bound in [
            ("minLength", "maxLength", 4096),
            ("minItems", "maxItems", 1024),
        ]:
            for keyword in (lower, upper):
                if keyword in node and (
                    type(node[keyword]) is not int or not 0 <= node[keyword] <= bound
                ):
                    raise ValueError("invalid schema bounds")
            if node.get(lower, 0) > node.get(upper, bound):
                raise ValueError("inverted schema bounds")
        for keyword in ("minimum", "maximum"):
            if keyword in node and type(node[keyword]) not in (int, float):
                raise ValueError("numeric schema limit required")
        if (
            "minimum" in node
            and "maximum" in node
            and node["minimum"] > node["maximum"]
        ):
            raise ValueError("inverted numeric bounds")
        if "enum" in node and (
            type(node["enum"]) is not list
            or not node["enum"]
            or len(node["enum"]) > 200
        ):
            raise ValueError("bounded enum required")
        if "object" in kinds:
            props = node.get("properties")
            required = node.get("required", [])
            if (
                node.get("additionalProperties") is not False
                or type(props) is not dict
                or type(required) is not list
                or any(type(k) is not str or k not in props for k in required)
                or len(required) != len(set(required))
            ):
                raise ValueError("closed object schema required")
            for key, child in props.items():
                if secret_name(key):
                    raise ValueError("secret field/ref classification not admitted")
                stack.append((child, depth + 1))
        elif "array" in kinds:
            if "maxItems" not in node:
                raise ValueError("bounded array schema required")
            stack.append((node.get("items"), depth + 1))
        elif "string" in kinds and "maxLength" not in node:
            raise ValueError("bounded string schema required")
    if set(document["properties"]) != set(schema.nonsecret_fields):
        raise ValueError("complete nonsecret field classification required")
    return document


def _json_equal(left: Any, right: Any) -> bool:
    """Bounded JSON instance equality; bool is never a numeric value."""
    if type(left) in (int, float) and type(right) in (int, float):
        return bool(left == right)
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return left.keys() == right.keys() and all(
            _json_equal(left[k], right[k]) for k in left
        )
    if type(left) is list:
        return len(left) == len(right) and all(
            _json_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    return bool(left == right)


def validate(schema: Schema, value: object) -> tuple[str, ...]:
    document = check_schema(schema)
    bounded_json(value)
    errors: list[str] = []

    def visit(node: dict[str, Any], candidate: object, path: str) -> None:
        kinds = _schema_types(node["type"])
        if candidate is None and "null" in kinds:
            if "enum" in node and not any(_json_equal(None, x) for x in node["enum"]):
                errors.append(path + ":enum")
            return
        kind = kinds[0]
        valid = {
            "object": type(candidate) is dict,
            "array": type(candidate) is list,
            "string": type(candidate) is str,
            "integer": type(candidate) is int,
            "number": type(candidate) in (int, float),
            "boolean": type(candidate) is bool,
            "null": candidate is None,
        }[str(kind)]
        if not valid:
            errors.append(path + ":type")
            return
        if "enum" in node and not any(_json_equal(candidate, x) for x in node["enum"]):
            errors.append(path + ":enum")
        if type(candidate) is dict:
            props = node["properties"]
            for key in node.get("required", []):
                if key not in candidate:
                    errors.append(path + "." + key + ":required")
            for key, item in candidate.items():
                if key not in props:
                    errors.append(path + ":additionalProperties")
                else:
                    visit(props[key], item, path + "." + key)
        elif type(candidate) is list:
            if not node.get("minItems", 0) <= len(candidate) <= node["maxItems"]:
                errors.append(path + ":items")
            for item in candidate:
                visit(node["items"], item, path + "[]")
        elif type(candidate) is str:
            if not node.get("minLength", 0) <= len(candidate) <= node["maxLength"]:
                errors.append(path + ":length")
        elif type(candidate) in (int, float):
            if candidate < node.get("minimum", float("-inf")) or candidate > node.get(
                "maximum", float("inf")
            ):
                errors.append(path + ":range")

    visit(document, value, "$")
    return tuple(sorted(set(errors))[:200])
