"""Release builds: the project's own release settings, the identity of one build and the browser check."""

from .qa_smoke import SCHEMA, SHA256, closed

CONFIG = "grea-release-config/1"
MANIFEST = "grea-release/1"
SMOKE = "grea-release-smoke/1"
CONFIG_PATH = "Release/release.json"
CONFIG_FILE = "release-config.schema.json"
MANIFEST_FILE = "release-manifest.schema.json"
SMOKE_FILE = "release-smoke.schema.json"

_TEXT = {"type": "string", "minLength": 1}
_MAYBE = {"type": ["string", "null"]}
_COUNT = {"type": "integer", "minimum": 0}
_PATHS = {"type": "array", "items": _TEXT, "uniqueItems": True}
_SIZE = closed(["bytes", "compressedBytes"], bytes=_COUNT, compressedBytes={"type": ["integer", "null"], "minimum": 0})

# Written by the project's owner and kept in the game project. Credentials have no field here on purpose.
CONFIG_DOCUMENT = {
    "$schema": SCHEMA,
    "title": CONFIG,
    **closed(
        ["contract"],
        contract={"const": CONFIG},
        # Scenes in build order. Default: the enabled scenes of the project's build settings.
        scenes={**_PATHS, "items": {"type": "string", "pattern": r"^Assets/.+\.unity$"}, "minItems": 1},
        viewport={"type": "string", "pattern": "^[0-9]{2,4}x[0-9]{2,4}$"},
        # Static parameterless C# method that builds the project's own content (bundles, entry scene) before the Player.
        contentBuild={"type": "string", "pattern": r"^[A-Za-z_][\w.+]*\.[A-Za-z_]\w*$"},
        # Files or folders outside Assets, Packages and ProjectSettings that contentBuild reads.
        extraInputs=_PATHS,
    ),
}

# `schemaVersion` and `files` follow the payload manifest, so `build payload-verify` checks the same document.
MANIFEST_DOCUMENT = {
    "$schema": SCHEMA,
    "title": MANIFEST,
    **closed(
        ["schemaVersion", "contract", "releaseId", "createdUtc", "source", "tools", "parameters", "artifact", "sizes", "files"],
        schemaVersion={"const": 1}, contract={"const": MANIFEST}, releaseId=_TEXT, createdUtc=_TEXT,
        # commit/dirty are null outside a Git repository; inputsSha256 always covers every file the build could read.
        source=closed(["commit", "dirty", "ignoredInputs", "inputsSha256", "inputFiles"], commit=_MAYBE,
                      dirty={"type": ["boolean", "null"]}, ignoredInputs={"type": ["integer", "null"], "minimum": 0},
                      inputsSha256=SHA256, inputFiles=_COUNT),
        tools=closed(["grea", "unity", "emscripten", "host", "buildScriptsSha256"], grea=_TEXT, unity=_TEXT,
                     emscripten=_MAYBE, host=_TEXT, buildScriptsSha256=SHA256),
        parameters=closed(["platform", "development", "scenes", "contentBuild", "viewport", "library"], platform={"enum": ["web"]},
                          development={"type": "boolean"}, scenes=_PATHS, contentBuild=_MAYBE,
                          viewport=_MAYBE, library={"enum": ["cold", "reused"]}),
        artifact=closed(
            ["root", "contentSha256", "normalized"], root=_TEXT,
            # Identity of the delivered bytes alone: two builds are the same exactly when this value is the same.
            contentSha256=SHA256,
            # Random values Unity writes that were replaced by one derived from the source. Nothing else is altered.
            normalized={"type": "array", "items": closed(["path", "entry", "field"], path=_TEXT, entry=_TEXT, field=_TEXT)}),
        sizes=closed(
            ["total", "roles", "data", "largest"], total=_SIZE, roles={"type": "object", "additionalProperties": _SIZE},
            data={"type": "array", "items": closed(["name", "bytes"], name=_TEXT, bytes=_COUNT)},
            largest={"type": "array", "items": closed(["path", "bytes"], path=_TEXT, bytes=_COUNT)}),
        files={"type": "array", "minItems": 1, "items": closed(["path", "bytes", "sha256"], path=_TEXT, bytes=_COUNT, sha256=SHA256)},
    ),
}

SMOKE_DOCUMENT = {
    "$schema": SCHEMA,
    "title": SMOKE,
    **closed(
        ["contract", "status", "reasons", "contentSha256", "browser", "renderer", "viewport", "startSeconds", "heapBytes",
         "screenshots", "issues", "notVerified"],
        contract={"const": SMOKE}, status={"enum": ["passed", "failed"]}, reasons={"type": "array", "items": _TEXT},
        contentSha256=SHA256, browser=_TEXT, renderer=_MAYBE, viewport=_TEXT,
        startSeconds={"type": ["number", "null"], "minimum": 0}, heapBytes={"type": ["integer", "null"], "minimum": 0},
        screenshots={"type": "array", "items": closed(["path", "sha256", "dominantShare"], path=_TEXT, sha256=SHA256,
                                                     dominantShare={"type": "number", "minimum": 0, "maximum": 1})},
        issues={"type": "array", "items": closed(["kind", "text", "count"], text=_TEXT, count=_COUNT,
                                                kind={"enum": ["exception", "console", "dialog", "banner", "request"]})},
        notVerified={"type": "array", "items": _TEXT},
    ),
}


def documents():
    return {CONFIG_FILE: CONFIG_DOCUMENT, MANIFEST_FILE: MANIFEST_DOCUMENT, SMOKE_FILE: SMOKE_DOCUMENT}
