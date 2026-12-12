"""Configuration for a reflection-driven Unity window smoke run."""

CONTRACT = "grea-ui-smoke/1"
IDENTIFIER = r"^[A-Za-z_][A-Za-z0-9_]*$"
TYPE = r"^[A-Za-z_][A-Za-z0-9_]*(?:[.+][A-Za-z_][A-Za-z0-9_]*)*$"
FILENAME = "ui-smoke-config.schema.json"


def closed(properties, required=()):
    return dict(type="object", properties=properties, required=list(required), additionalProperties=False)


def array(items, limit, *, unique=False):
    return dict(type="array", items=items, maxItems=limit, uniqueItems=unique)


def name(pattern):
    return dict(type="string", pattern=pattern, maxLength=256)


def member_list():
    return dict(array(name(IDENTIFIER), 8), minItems=1)


def call():
    argument = closed({
        "type": name(TYPE),
        "value": {"type": ["string", "null"], "maxLength": 4096},
    }, ("type", "value"))
    return closed({
        "type": name(TYPE),
        "target": member_list(),
        "method": name(IDENTIFIER),
        "args": array(argument, 16),
    }, ("method",))


def documents():
    binding = closed({
        "type": name(TYPE),
        "path": member_list(),
    }, ("type", "path"))
    context = closed({
        "window": name(TYPE), "before": array(call(), 8), "entry": call(),
        "onCreated": array(call(), 8),
    }, ("window",))
    config = closed({
        "contract": {"const": CONTRACT},
        "windowBase": name(TYPE),
        "manager": binding,
        "ready": binding,
        "windows": member_list(),
        "stacks": closed({"path": member_list(), "items": member_list()}, ("path", "items")),
        "root": name(IDENTIFIER),
        "loading": name(IDENTIFIER),
        "close": name(IDENTIFIER),
        "open": name(IDENTIFIER),
        "openArgs": array({"type": "boolean"}, 8),
        "exclude": array(name(TYPE), 10000, unique=True),
        "excludeNameContains": array({"type": "string", "minLength": 1, "maxLength": 80}, 100, unique=True),
        "only": array(name(TYPE), 10000, unique=True),
        "contexts": array(context, 10000),
        "missingPrefixes": array({"type": "string", "minLength": 1, "maxLength": 256}, 20, unique=True),
        "errorPrefixes": array({"type": "string", "minLength": 1, "maxLength": 256}, 20, unique=True),
        "startDelay": {"type": "number", "minimum": 0, "maximum": 300},
        "readySeconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 900},
        "openSeconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 120},
        "settleSeconds": {"type": "number", "minimum": 0, "maximum": 60},
        "cleanupSeconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 30},
    }, ("contract", "windowBase", "manager", "windows", "root", "close", "open"))
    return {FILENAME: {"$schema": "https://json-schema.org/draft/2020-12/schema", **config}}
