"""Release package of a game server: its settings (release.json) and the report of a rehearsal."""

SETTINGS = "grea-server-release/1"
REHEARSAL = "grea-server-rehearsal/1"
SETTINGS_FILE = "server-release.schema.json"
REHEARSAL_FILE = "server-rehearsal.schema.json"

OWNERS = ("login", "world", "game", "billing", "chat")
SERVICES = ("server", "mysql", "redis")

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT}
_NAME = {"type": "string", "pattern": "^[a-z][a-z0-9-]{0,30}$"}
_COUNT = {"type": "integer", "minimum": 0}
_SIZE = {"type": "string", "pattern": "^[0-9]+[mg]$"}


def closed(required, optional=(), **properties):
    return {"type": "object", "additionalProperties": False, "required": [k for k in properties if k in required or required == "all" and k not in optional],
            "properties": properties}


# What the person who runs the server may change on the server (etc/ops.json).
OPERATOR = closed(
    "all",
    # Address and port the load balancer reaches. Docker opens a published port past the host firewall.
    listen={"type": "string", "pattern": r"^.*:[0-9]{2,5}$"},
    # https address players use, for the check of the certificate. Empty: not checked.
    publicUrl={"type": "string"},
    # Origins that browsers and mini-games send, for the check of the origin list. Empty: not checked.
    webOrigins=_TEXTS,
    startSeconds={"type": "integer", "minimum": 5, "maximum": 3600},
    stopSeconds={"type": "integer", "minimum": 5, "maximum": 3600},
    backup=closed("all", keepDaily={"type": "integer", "minimum": 1}, at={"type": "string", "pattern": "^([01][0-9]|2[0-3]):[0-5][0-9]$"},
                  copyTo={"type": "string"}, verifyRestore={"type": "boolean"}),
    disk=closed("all", minFreePercent={"type": "integer", "minimum": 0, "maximum": 90}, minFreeMegabytes=_COUNT),
    bandwidth=closed("all", players=_COUNT, kilobitsPerPlayer={"type": "number", "minimum": 0}, linkMegabits={"type": "number", "minimum": 0}),
    keepReleases={"type": "integer", "minimum": 2},
)

SETTINGS_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": SETTINGS,
    **closed(
        "all",
        contract={"const": SETTINGS},
        # The game of the server configuration; names images, the Redis account and the folder /run/<game> of the containers.
        game={"type": "string", "pattern": "^[a-z][a-z0-9-]{1,23}$"},
        package={"type": "string", "pattern": "^\\./cmd/[A-Za-z0-9_-]+$"},
        # Folders and files of the server project that go into the image below /app, beside the program.
        assets=_TEXTS,
        services=closed("all", **{name: _NAME for name in SERVICES}),
        # One database per data owner; its account has the same name.
        databases=closed("all", **{name: {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,31}$"} for name in OWNERS}),
        # Port of the gateway inside the container, and the path of its WebSocket.
        port={"type": "integer", "minimum": 1024, "maximum": 65535},
        socketPath={"type": "string", "pattern": "^/"},
        timeZone=_TEXT,
        images=closed("all", mysql={"type": "string", "pattern": "@sha256:[0-9a-f]{64}$"}, redis={"type": "string", "pattern": "@sha256:[0-9a-f]{64}$"}),
        memory=closed("all", **{name: _SIZE for name in SERVICES}),
        mysqlOptions={"type": "array", "items": {"type": "string", "pattern": "^--"}},
        # Installation folder; it must belong to the account that runs ops.py.
        home={"type": "string", "pattern": "^/[^:,%]+$"},
        # Files that a person puts below secrets/ on the server. Their content never goes into the package.
        secrets={"type": "array", "items": closed("all", file={"type": "string", "pattern": "^[a-z]+/[A-Za-z0-9._-]+$"}, purpose=_TEXT)},
        # Arguments of the server program, run inside the live container. {config} and {minutes} are filled in; minutes 0 means now.
        hooks=closed("all", notice=_TEXTS, close=_TEXTS, open=_TEXTS),
        # Keys of server.json that a reset may change, e.g. module.openDate.
        resetSettings=_TEXTS,
        certificateDays={"type": "integer", "minimum": 30, "maximum": 3650},
        operator=OPERATOR,
    ),
}

STATES = ("passed", "failed", "not_run")

REHEARSAL_DOCUMENT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": REHEARSAL,
    **closed(
        "all",
        contract={"const": REHEARSAL},
        # passed: every step ran and passed. not_run steps are named and keep the verdict at incomplete.
        verdict={"enum": ["passed", "failed", "incomplete"]},
        createdUtc=_TEXT,
        machine=closed("all", system=_TEXT, architecture=_TEXT, docker=_TEXT, note=_TEXT),
        packages=closed("all", old=closed("all", version=_TEXT, sha256=_TEXT), new=closed("all", version=_TEXT, sha256=_TEXT)),
        steps={"type": "array", "items": closed(
            ["id", "title", "state", "message"], id=_TEXT, title=_TEXT, state={"enum": list(STATES)}, message={"type": "string"},
            # Seconds without an answer on the port players use, measured from outside the server.
            downSeconds={"type": "number", "minimum": 0},
            # Tables whose content differs, without those the framework itself keeps changing.
            changedTables=_TEXTS)},
        notes=_TEXTS,
    ),
}


def documents():
    return {SETTINGS_FILE: SETTINGS_DOCUMENT, REHEARSAL_FILE: REHEARSAL_DOCUMENT}
