"""Manifests for the candidate method review workflow."""
from . import obj, string

PACKAGE_BODY = "body.cs.txt"
PACKAGE_EVIDENCE = ("evidence.md", "package.json", "source-binding.json", "body.wat.txt", "shared-body.wat.txt")
PACKAGE_INITIALIZERS = ("initializer.txt", "initializer.cs.txt")


def documents():
    index = {"type": "integer", "minimum": 0}
    digest = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
    pin = obj({"path": string(), "sha256": digest},
              ["path", "sha256"])
    review = dict(metadataMethodIndex=index, body=pin, initializer=pin,
                  evidence={"type": "array", "items": pin, "minItems": 1, "maxItems": 64})
    member = dict(declaration=string(), compact={"type": "boolean"})
    binding = dict(moduleSha256=digest, bodySha256=digest, functionIndex=index,
                   slot=index, instance=string())
    required = ["metadataMethodIndex", "body", "evidence"]
    amendment = {"replaceExistingBodySha256": digest, "initializerOnly": {"const": True}}
    package = obj({
        "path": string(),
        "files": obj({name: digest for name in (PACKAGE_BODY, *PACKAGE_EVIDENCE, *PACKAGE_INITIALIZERS)},
                     [PACKAGE_BODY, PACKAGE_EVIDENCE[0]]),
    }, ["path", "files"])

    def manifest(fields, optional=()):
        fields = dict(schemaVersion={"const": 1}, **fields)
        return dict(obj(fields, [key for key in fields if key not in optional]),
                    **{"$schema": "https://json-schema.org/draft/2020-12/schema"})

    def reviews(fields):
        return {"type": "array", "minItems": 1, "maxItems": 4096, "items": fields}

    return {
        "gap-families-input.schema.json": manifest(dict(methods=pin)),
        "gap-packages-input.schema.json": manifest(dict(
            methods=pin, corpusRoot=string(), sourceRequest=pin,
            methodIndices={"type": "array", "items": index, "minItems": 1, "maxItems": 128,
                           "uniqueItems": True},
        )),
        "apply-reviewed-bodies-input.schema.json": manifest(dict(
            methods=pin, scriptsRoot=string(),
            reviews=reviews(obj(dict(review, target=pin, **member), [*required, "target"])),
        )),
        "collect-reviewed-input.schema.json": manifest(dict(
            methods=pin, sourceRequest=pin, recipe=pin,
            reviews=reviews({"oneOf": [
                obj(dict(review, **member, **amendment, sourceBinding=obj(binding, list(binding))), required),
                obj(dict(metadataMethodIndex=index, package=package, **member, **amendment),
                    ["metadataMethodIndex", "package"]),
            ]}),
        ), optional=("recipe",)),
    }
