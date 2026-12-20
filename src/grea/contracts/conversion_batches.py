"""Portable requests for bounded Unity conversion and additive merge."""
from jsonschema import Draft202012Validator

from grea.kernel.errors import fail


def _object(properties, required=()):
    return dict(type="object", properties=properties, required=list(required), additionalProperties=False)


def _array(items, minimum=0):
    return dict(type="array", items=items, minItems=minimum)


_PATH = dict(type="string", minLength=1)
_ID = dict(type="string", minLength=1)
_FILE_FIELDS = dict(path=_PATH, bytes=dict(type="integer", minimum=0),
                    sha256=dict(type="string", pattern="^[0-9a-f]{64}$"))
_FILE = _object(_FILE_FIELDS, _FILE_FIELDS)


def _request(fields, required):
    return dict(
        _object(dict(schemaVersion=dict(const=1), **fields), ("schemaVersion", *required)),
        **{"$schema": "https://json-schema.org/draft/2020-12/schema"},
    )


PLAN = _request(dict(
    roots=_array(_ID, 1),
    bundles=_array(_object(dict(_FILE_FIELDS, id=_ID, dependencies=_array(_ID)), (*_FILE_FIELDS, "id")), 1),
    maxFiles=dict(type="integer"),
    maxBytes=dict(type="integer"),
), ("roots", "bundles"))

RUN = _request(dict(
    source=_FILE,
    plan=_FILE,
    batches=_array(_object(dict(id=_ID, bundles=_FILE, textures=_FILE, previousLog=_FILE, previousResult=_FILE),
                           ("id", "bundles")), 1),
    schema=_FILE,
    baseTextures=_FILE,
    textureRoots=_array(_PATH),
    budgetSeconds=dict(type="integer"),
), ("source",))
RUN["oneOf"] = [{"required": ["plan"]}, {"required": ["batches"]}]

MERGE = _request(dict(
    project=_PATH,
    batches=_array(_object(dict(project=_PATH, receipt=_FILE), ("project",)), 1),
    bundles=_array(_PATH, 1),
    generatedScripts=dict(type="boolean", description="Also copy generated scripts that the project does not have yet"),
), ("project", "batches"))


def documents():
    return {
        "recovery/conversion-plan-request.schema.json": PLAN,
        "recovery/conversion-run-request.schema.json": RUN,
        "development/conversion-merge-request.schema.json": MERGE,
    }


def validate(spec, schema):
    error = next(Draft202012Validator(schema).iter_errors(spec), None)
    if error is not None:
        location = ".".join(map(str, error.absolute_path)) or "$"
        fail("CONVERSION_SCHEMA", location, error.message)
