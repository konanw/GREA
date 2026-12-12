"""Versioned input for a background Player progression suite."""

from .qa_smoke import closed, manifest

CONTRACT = "grea-qa-progression-suite/1"
RESULT_CONTRACT = "grea-qa-progression-results/1"
SCHEMA_NAME = "qa-progression-suite.schema.json"

STRING = {"type": "string", "minLength": 1, "pattern": r"^[^\x00]+$"}
ABSOLUTE = {**STRING, "pattern": r"^/[^\x00]*$"}
RELATIVE = {**STRING, "pattern": r"^(?!/)(?!.*(?:^|/)\.\.?(/|$))[^\x00]+$"}
CASE_ID = {"type": "string", "pattern": r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*$"}
ENV_NAME = {"type": "string", "pattern": r"^[A-Za-z_][A-Za-z0-9_]*$"}
POSITIVE = {"type": "number", "exclusiveMinimum": 0}
INTEGER = {"type": "integer"}


def array(items, **options):
    return {"type": "array", "items": items, **options}


EXPECT = array(closed(
    ["cmd", "ret"],
    cmd=INTEGER, ret=INTEGER, count={**INTEGER, "minimum": 1},
))
LEDGER = {
    **closed(["path"], path=STRING, equals={}, delta={"type": "number"}, missingAs={}),
    "oneOf": [{"required": ["equals"]}, {"required": ["delta"]}],
}

SNAPSHOT = dict(
    sqlite={**RELATIVE, "allOf": [{"pattern": r"^server-data/[^/]+"}]},
    query=STRING, jsonColumnKey=STRING, rolePath={**STRING, "default": "role"},
)

MANIFEST = manifest(
    CONTRACT, ["runner", "profiles", "cases"],
    runner=closed(
        ["app", "server", "player", "gateway", "snapshot"],
        app=ABSOLUTE,
        server=closed(
            ["command", "readyEnv"],
            command=array(STRING, minItems=1), readyEnv=ENV_NAME, readyPrefix=STRING,
            readyTimeoutSeconds={**POSITIVE, "default": 30},
        ),
        player=closed(
            ["scenarioEnv"],
            scenarioEnv=ENV_NAME, args=array({"type": "string", "pattern": r"^[^\x00]*$"}),
            timeoutSeconds={**POSITIVE, "default": 180},
            failFastPatterns=array(STRING, uniqueItems=True),
            diagnosticPatterns=array(STRING, uniqueItems=True),
        ),
        env={
            "type": "object", "propertyNames": ENV_NAME,
            "additionalProperties": {"type": "string", "pattern": r"^[^\x00]*$"},
        },
        gateway=RELATIVE,
        snapshot=closed(["sqlite", "query", "jsonColumnKey"], **SNAPSHOT),
        workers=closed(
            [],
            max={**INTEGER, "minimum": 1, "default": 6},
            loadFraction={**POSITIVE, "maximum": 4, "default": 0.6},
            minFreeMemoryPercent={"type": "number", "minimum": 0, "maximum": 100, "default": 40},
        ),
        retries={**INTEGER, "minimum": 0, "maximum": 1, "default": 0},
    ),
    profiles={
        "type": "object", "minProperties": 1, "propertyNames": STRING,
        "additionalProperties": {"oneOf": [ABSOLUTE, closed(["template"], template=ABSOLUTE)]},
    },
    cases=array(closed(
        ["id", "profile", "scenario", "seed"],
        id=CASE_ID, profile=STRING, scenario=ABSOLUTE,
        seed={"oneOf": [{"const": "fresh"}, {"type": "string", "pattern": "^case:" + CASE_ID["pattern"][1:]}, ABSOLUTE]},
        role={"const": "bootstrap"}, timeoutSeconds=POSITIVE, seedMaxAgeSeconds=POSITIVE,
        prepare=closed(["command"], command=array(STRING, minItems=1), timeoutSeconds={**POSITIVE, "default": 300}),
        env={
            "type": "object", "propertyNames": ENV_NAME,
            "additionalProperties": {"type": "string", "pattern": r"^[^\x00]*$"},
        },
        snapshot=closed([], **{key: {k: v for k, v in rule.items() if k != "default"} for key, rule in SNAPSHOT.items()}),
        expect=EXPECT, ledger=array(LEDGER), tags=array(STRING, uniqueItems=True),
        cold=closed(["scenario"], scenario=ABSOLUTE, ledgerUnchanged={"type": "boolean"}, expect=EXPECT),
    ), minItems=1),
)


def documents():
    return {SCHEMA_NAME: MANIFEST}
