"""Reviewed Unity PPtr repair requests."""

from jsonschema import Draft202012Validator

from grea.kernel.errors import fail


def _object(properties, required):
    return dict(type="object", properties=properties, required=list(required), additionalProperties=False)


PATH = dict(type="string", minLength=1)
GUID = dict(type="string", pattern="^[0-9a-f]{32}$")
HASH = dict(type="string", pattern="^[0-9a-f]{64}$")
FILE_ID = dict(type="integer", minimum=-(2**63), maximum=2**63 - 1, **{"not": {"const": 0}})
SOURCE = dict(type="object", minProperties=1)
BINDING = _object(dict(
    property=dict(type="string", pattern="^[A-Za-z_][A-Za-z_0-9]*$"),
    ordinal=dict(type="integer", minimum=0),
    guid=GUID, fileId=FILE_ID, type=dict(enum=[2, 3]), target=PATH,
    targetClassId=dict(type="integer", minimum=1), targetFileId=FILE_ID,
    targetScript=_object(dict(namespace=dict(type="string"), name=PATH), ("namespace", "name")),
    source=SOURCE,
), ("guid", "fileId", "type", "target"))
BINDING["anyOf"] = [{"required": ["property"]}, {"required": ["ordinal"]}]
BINDING["dependentRequired"] = {"targetClassId": ["targetFileId"], "targetFileId": ["targetClassId"],
                                "targetScript": ["targetClassId", "targetFileId"]}
BINDING["dependentSchemas"] = {"targetScript": {"properties": {"targetClassId": {"const": 115}}}}
REFERENCE = _object(dict(path=PATH, sha256=HASH, source=SOURCE,
                         bindings=dict(type="array", minItems=1, items=BINDING)),
                    ("path", "sha256", "source", "bindings"))
MOVE = _object({"from": PATH, "path": PATH, "guid": GUID, "source": SOURCE},
               ("from", "path", "guid", "source"))
REQUEST = _object(dict(schemaVersion=dict(const=1), references=dict(type="array", items=REFERENCE),
                       moves=dict(type="array", items=MOVE)), ("schemaVersion", "references"))
REQUEST["$schema"] = "https://json-schema.org/draft/2020-12/schema"
REQUEST["anyOf"] = [{"properties": {"references": {"minItems": 1}}},
                    {"required": ["moves"], "properties": {"moves": {"minItems": 1}}}]


def documents():
    return {"development/unity-reference-repair-request.schema.json": REQUEST}


def validate(spec):
    error = next(Draft202012Validator(REQUEST).iter_errors(spec), None)
    if error is not None:
        fail("UNITY_REFERENCE_REPAIR_SCHEMA", ".".join(map(str, error.absolute_path)) or "$", error.message)
