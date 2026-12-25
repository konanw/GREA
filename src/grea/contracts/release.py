"""Release builds: the project's own release settings, the identity of one build, its sizes, its start check and the signed packages."""

from .qa_smoke import SCHEMA, SHA256, closed

CONFIG = "grea-release-config/1"
MANIFEST = "grea-release/1"
SMOKE = "grea-release-smoke/1"
ASSETS = "grea-release-assets/1"
SIZE = "grea-release-size/1"
PACKAGE = "grea-release-package/1"
CONFIG_PATH = "Release/release.json"
CONFIG_FILE = "release-config.schema.json"
MANIFEST_FILE = "release-manifest.schema.json"
SMOKE_FILE = "release-smoke.schema.json"
ASSETS_FILE = "release-assets.schema.json"
SIZE_FILE = "release-size.schema.json"
PACKAGE_FILE = "release-package.schema.json"

_TEXT = {"type": "string", "minLength": 1}
_MAYBE = {"type": ["string", "null"]}
_COUNT = {"type": "integer", "minimum": 0}
_PATHS = {"type": "array", "items": _TEXT, "uniqueItems": True}
_SIZE = closed(["bytes", "compressedBytes"], bytes=_COUNT, compressedBytes={"type": ["integer", "null"], "minimum": 0})
_APP = closed(["id", "version", "buildNumber"], id=_TEXT, version=_TEXT, buildNumber=_TEXT)
_FILE = closed(["path", "bytes", "sha256"], path=_TEXT, bytes=_COUNT, sha256=SHA256)
# A byte count, or a number with a binary unit: 1 MiB is 1,048,576 bytes.
BUDGET_TEXT = r"^[0-9]+(\.[0-9]+)?(KiB|MiB|GiB)$"
_BUDGET = {"oneOf": [{"type": "integer", "minimum": 1}, {"type": "string", "pattern": BUDGET_TEXT}]}
# main: the main package, package: main package and subpackages, startup: what is downloaded before the first scene.
BUDGETS = ("main", "package", "startup")
PLATFORMS = ("weixin", "googleplay")
TARGETS = ("web", "android", "ios")
ARCHITECTURES = ("arm64-v8a", "armeabi-v7a")
# The identifier rules of both stores together are narrower; the Editor reports what its platform refuses.
APPLICATION_ID = r"^[A-Za-z][A-Za-z0-9_-]*(\.[A-Za-z][A-Za-z0-9_-]*)+$"
CHANNEL = r"^[a-z0-9][a-z0-9_-]{0,31}$"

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
        # Unity's manifest of the asset bundles contentBuild makes, relative to the project. Without it, engine code that only the
        # bundles use is stripped from the Player.
        bundleManifest={"type": "string", "pattern": r"^(?!/)(?!.*(^|/)\.\.(/|$)).+\.manifest$"},
        # Files or folders outside Assets, Packages and ProjectSettings that contentBuild reads.
        extraInputs=_PATHS,
        # The project's own targets for the delivered (compressed) bytes. Missing one gives a reminder; only the platform's
        # hard limits fail a build, and a target cannot relax them.
        budget={**closed([], **{name: _BUDGET for name in BUDGETS}), "minProperties": 1},
        # Where the data file goes on a mini-game platform: in the package, or (the default) on the content server.
        startupData={"enum": ["package", "remote"]},
        # Android and iOS. The version and build number change with every release, so they are arguments of the build.
        applicationId={"type": "string", "pattern": APPLICATION_ID},
        androidArchitectures={"type": "array", "items": {"enum": list(ARCHITECTURES)}, "uniqueItems": True, "minItems": 1},
        # Folders, relative to the project, where contentBuild writes what is served from a server instead of the package.
        remote={**_PATHS, "minItems": 1},
        # WeChat mini-game, read by weixin-export and weixin-check. The platform's own limits are built in; these are the project's.
        weixin=closed(
            [],
            # Size limits by subpackage name; over one fails the check.
            subpackages={"type": "object", "minProperties": 1, "additionalProperties": _BUDGET},
            # Assemblies, type names or script files that only a test build may contain.
            testCode=_PATHS,
            # A smaller program counts as stripped by mistake. Default: 4 MiB, uncompressed.
            smallestCode=_BUDGET,
            # Read by weixin-export. Memory the engine takes at the start; a phone that has to enlarge it later may stop the game.
            memoryMegabytes={"type": "integer", "minimum": 64, "maximum": 1023},
            # Default: the project's own, unless it lets the phone decide.
            orientation={"enum": ["portrait", "landscape", "landscapeLeft", "landscapeRight"]},
            # Scripting symbols of the mini-game Player alone; the Editor and other platforms do not have them.
            defines={"type": "array", "uniqueItems": True, "items": {"type": "string", "pattern": r"^[A-Za-z_]\w*$"}},
            # Where the player's StreamingAssets and bundles are served.
            cdn={"type": "string", "pattern": r"^https://[^\s/?#]+(/[^\s?#]*)?$"}),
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
        parameters=closed(["platform", "development", "scenes", "contentBuild", "viewport", "library"], platform={"enum": list(TARGETS)},
                          # Android and iOS only. null: the project's own setting.
                          package={"enum": ["apk", "aab", "xcode"]}, applicationId=_MAYBE, version=_MAYBE,
                          buildNumber={"type": ["integer", "null"], "minimum": 1}, architectures=_PATHS,
                          development={"type": "boolean"}, scenes=_PATHS, contentBuild=_MAYBE,
                          viewport=_MAYBE, library={"enum": ["cold", "reused"]}),
        artifact=closed(
            ["root", "contentSha256", "normalized"], root=_TEXT,
            # Identity of the delivered bytes alone: two builds are the same exactly when this value is the same.
            contentSha256=SHA256,
            # Random values Unity writes that were replaced by one derived from the source. Nothing else is altered.
            normalized={"type": "array", "items": closed(["path", "entry", "field"], path=_TEXT, entry=_TEXT, field=_TEXT)}),
        # compressedBytes is null where nothing is delivered yet: an Xcode project is compiled and packed later.
        sizes=closed(
            ["total", "roles", "data", "largest"], total=_SIZE, roles={"type": "object", "additionalProperties": _SIZE},
            data={"type": "array", "items": closed(["name", "bytes"], name=_TEXT, bytes=_COUNT)},
            largest={"type": "array", "items": closed(["path", "bytes"], path=_TEXT, bytes=_COUNT)},
            # Delivered bytes of every file that is compressed; all other files are delivered as they are.
            compressed={"type": "array", "items": closed(["path", "compressedBytes"], path=_TEXT, compressedBytes=_COUNT)}),
        files={"type": "array", "minItems": 1, "items": _FILE},
        # What Unity packed into the data file, kept beside the manifest (release-assets.schema.json).
        assets=closed(["path", "sha256"], path=_TEXT, sha256=SHA256),
        # Android and iOS: the identity the player and the store see.
        app=_APP,
        # What turns the addresses of a native crash back into function names. It is kept beside the build, never in the package.
        symbols=closed(["path", "bytes", "sha256", "libraries"], path=_TEXT, bytes=_COUNT, sha256=SHA256,
                       libraries={"type": "array", "items": closed(["name", "buildId", "symbols"], name=_TEXT, buildId=_MAYBE,
                                                                   symbols={"type": "boolean"})}),
        # The project's remote folders after the build; paths are relative to the project copy.
        remote=closed(["roots", "missing", "files"], roots=_PATHS, missing=_PATHS, files={"type": "array", "items": _FILE}),
    ),
}

# Written by the build script in the project copy, from Unity's detailed build report.
ASSETS_DOCUMENT = {
    "$schema": SCHEMA,
    "title": ASSETS,
    **closed(
        ["contract", "files", "scenes"], contract={"const": ASSETS},
        # Serialized files inside the data file (level0, sharedassets0.assets, ...) and the source assets packed into each.
        files={"type": "array", "items": closed(
            ["file", "overhead", "assets"], file=_TEXT, overhead=_COUNT,
            assets={"type": "array", "items": closed(["path", "type", "bytes"], path={"type": "string"}, type=_TEXT, bytes=_COUNT)})},
        # Which built scenes refer to an asset.
        scenes={"type": "array", "items": closed(["asset", "scenes"], asset=_TEXT, scenes={"type": "array", "items": _TEXT})},
    ),
}

_LARGEST = {"type": "array", "items": closed(["path", "bytes", "compressedBytes"], path=_TEXT, bytes=_COUNT, compressedBytes=_COUNT)}
_PART = closed(["bytes", "compressedBytes", "files", "largest"], bytes=_COUNT, compressedBytes=_COUNT, files=_COUNT, largest=_LARGEST)
_SOURCE = closed(["path", "bytes", "types", "files", "scenes", "reason"], path=_TEXT, bytes=_COUNT,
                 types={"type": "array", "items": _TEXT}, files={"type": "array", "items": _TEXT},
                 scenes={"type": "array", "items": _TEXT}, reason={"enum": ["scene", "resources", "builtin", "other"]})

SIZE_DOCUMENT = {
    "$schema": SCHEMA,
    "title": SIZE,
    **closed(
        ["contract", "verdict", "platform", "limits", "contentSha256", "partitions", "checks", "problems", "warnings", "data",
         "sources", "notes"],
        contract={"const": SIZE},
        # exceeded: over a platform's hard limit. not_checked: no hard limit could be measured on this build.
        verdict={"enum": ["within", "exceeded", "not_checked"]}, platform={"enum": list(PLATFORMS)}, contentSha256=SHA256,
        # The platform's hard limits, with the documents they come from and when those were read.
        limits=closed(["values", "sources", "checked", "unit"], values=closed([], **{name: _COUNT for name in BUDGETS}),
                      sources={"type": "array", "items": _TEXT}, checked=_TEXT, unit=_TEXT),
        partitions=closed(["package"], main=_PART, package=_PART, startup=_PART, remote=_PART),
        # within / exceeded the hard limit, target_missed: within the limit but over the project's target,
        # not_checked: the build cannot tell (a web build has no main package without --weixin-package).
        checks={"type": "array", "items": closed(
            ["budget", "state", "limit", "target", "actual", "over"], budget={"enum": list(BUDGETS)},
            state={"enum": ["within", "exceeded", "target_missed", "not_checked"]}, limit={"type": ["integer", "null"], "minimum": 0},
            target={"type": ["integer", "null"], "minimum": 0}, actual={"type": ["integer", "null"], "minimum": 0}, over=_COUNT)},
        problems={"type": "array", "items": closed(["code", "message"], code=_TEXT, message=_TEXT, budget={"enum": list(BUDGETS)},
                                                   file=_MAYBE, source={"oneOf": [{"type": "null"}, _SOURCE]})},
        warnings={"type": "array", "items": closed(["code", "message"], code=_TEXT, message=_TEXT, budget={"enum": list(BUDGETS)},
                                                   file=_MAYBE, source={"oneOf": [{"type": "null"}, _SOURCE]})},
        # The data file's entries, and the serialized files inside its engine content (uncompressed bytes).
        data=closed(["entries", "packed"], entries={"type": "array", "items": closed(["name", "bytes"], name=_TEXT, bytes=_COUNT)},
                    packed={"type": "array", "items": closed(["file", "bytes"], file=_TEXT, bytes=_COUNT)}),
        # Largest source assets by uncompressed packed bytes; null when the build recorded no asset list.
        sources={"oneOf": [{"type": "null"}, {"type": "array", "items": _SOURCE}]},
        notes={"type": "array", "items": _TEXT},
    ),
}

SMOKE_DOCUMENT = {
    "$schema": SCHEMA,
    "title": SMOKE,
    **closed(
        ["contract", "status", "reasons", "contentSha256", "browser", "renderer", "viewport", "startSeconds", "heapBytes",
         "screenshots", "issues", "notVerified"],
        # Android instead of browser and renderer: the device the game ran on, and its memory at the end.
        device=closed(["serial", "model", "android", "abi"], serial=_TEXT, model=_TEXT, android=_TEXT, abi=_TEXT),
        memoryBytes={"type": ["integer", "null"], "minimum": 0},
        contract={"const": SMOKE}, status={"enum": ["passed", "failed"]}, reasons={"type": "array", "items": _TEXT},
        contentSha256=SHA256, browser=_MAYBE, renderer=_MAYBE, viewport=_TEXT,
        startSeconds={"type": ["number", "null"], "minimum": 0}, heapBytes={"type": ["integer", "null"], "minimum": 0},
        screenshots={"type": "array", "items": closed(["path", "sha256", "dominantShare"], path=_TEXT, sha256=SHA256,
                                                     dominantShare={"type": "number", "minimum": 0, "maximum": 1})},
        issues={"type": "array", "items": closed(["kind", "text", "count"], text=_TEXT, count=_COUNT,
                                                kind={"enum": ["exception", "console", "dialog", "banner", "request", "crash"]})},
        notVerified={"type": "array", "items": _TEXT},
    ),
}


# Written by release-package. The signing key never appears, only the public certificate's fingerprint.
PACKAGE_DOCUMENT = {
    "$schema": SCHEMA,
    "title": PACKAGE,
    **closed(
        ["contract", "createdUtc", "releaseId", "contentSha256", "commit", "app", "format", "signing", "packages", "warnings"],
        contract={"const": PACKAGE}, createdUtc=_TEXT, releaseId=_TEXT, contentSha256=SHA256, commit=_MAYBE, app=_APP,
        format={"enum": ["apk", "aab"]},
        signing=closed(["mode", "certificateSha256"], mode={"enum": ["release", "test"]}, certificateSha256=SHA256),
        packages={"type": "array", "minItems": 1, "items": closed(
            ["channel", "path", "bytes", "sha256"], channel={"type": ["string", "null"]}, path=_TEXT, bytes=_COUNT, sha256=SHA256)},
        warnings={"type": "array", "items": _TEXT},
    ),
}


def documents():
    return {CONFIG_FILE: CONFIG_DOCUMENT, MANIFEST_FILE: MANIFEST_DOCUMENT, SMOKE_FILE: SMOKE_DOCUMENT, ASSETS_FILE: ASSETS_DOCUMENT,
            SIZE_FILE: SIZE_DOCUMENT, PACKAGE_FILE: PACKAGE_DOCUMENT}
