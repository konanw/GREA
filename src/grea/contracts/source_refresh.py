"""Input manifests for refreshing the source layer of an assembled Unity project."""
from . import obj, string


def documents():
    digest = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
    pin = obj(dict(path=string(), sha256=digest), ["path", "sha256"])
    replay = obj(dict(receipt=pin, inputs=pin, methods=pin, candidates=string()),
                 ["receipt", "inputs", "methods", "candidates"])
    fields = dict(schemaVersion={"const": 1}, project=string(), scriptsRoot=string(),
                  assemblies={"type": "array", "items": string(), "minItems": 1, "uniqueItems": True},
                  old=replay, new=replay, localLayer=pin)
    file = obj(dict(path=string(), sha256=digest, reason=string()), ["path", "sha256", "reason"])
    member = obj(dict(path=string(), sha256=digest, reason=string(), member=string(),
                      metadataMethodIndex={"type": "integer", "minimum": 0}), ["path", "sha256", "reason"])
    member["oneOf"] = [{"required": [key]} for key in ("member", "metadataMethodIndex")]
    local = dict(schemaVersion={"const": 1}, files={"type": "array", "items": file},
                 members={"type": "array", "items": member})
    return {
        "refresh-unity-sources-input.schema.json": obj(fields, [k for k in fields if k != "localLayer"]),
        "refresh-unity-sources-local-layer.schema.json": obj(local, list(local)),
    }
