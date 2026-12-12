"""Versioned input manifests for background Player smoke QA."""

SCHEMA = "https://json-schema.org/draft/2020-12/schema"
SHA256 = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
COMMAND_ID = {"oneOf": [{"type": "integer"}, {"type": "string", "minLength": 1, "maxLength": 256}]}


def closed(required, **properties):
    return {"type": "object", "required": required, "additionalProperties": False, "properties": properties}


def file_reference(**properties):
    return closed(
        ["path", "sha256", *properties],
        path={"type": "string", "minLength": 1},
        sha256=SHA256,
        **properties,
    )


def manifest(contract, required, **properties):
    return {
        "$schema": SCHEMA,
        **closed(
            ["schemaVersion", "contract", *required],
            schemaVersion={"type": "integer", "const": 1},
            contract={"const": contract},
            **properties,
        ),
    }


def documents():
    return {
        "qa-smoke-prepare.schema.json": manifest(
            "grea-qa-smoke-prepare/1", ["adapter"], adapter=file_reference(),
        ),
        "qa-smoke-report.schema.json": manifest(
            "grea-qa-smoke-report/1", ["results"],
            results=file_reference(format={"enum": ["grea-smoke-v1", "entries-v1", "windows-v1"]}),
            gateway=file_reference(),
            tailSeconds={"type": "number", "minimum": 0, "maximum": 60},
            ignoreCommands={
                "type": "array", "uniqueItems": True, "maxItems": 4096, "items": COMMAND_ID,
            },
        ),
    }
