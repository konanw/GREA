"""Versioned input for a background Player progression suite."""

from .qa_screens import SETTINGS as SCREENS
from .qa_smoke import closed, manifest

TIME_OF_DAY = r"^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$"
UTC_OFFSET = r"^[+-](0\d|1[0-4]):[0-5]\d$"

CONTRACT = "grea-qa-progression-suite/1"
RESULT_CONTRACT = "grea-qa-progression-results/1"
SCHEMA_NAME = "qa-progression-suite.schema.json"

STRING = {"type": "string", "minLength": 1, "pattern": r"^[^\x00]+$"}
# Files and folders the suite reads: absolute, or relative to the folder of the manifest (see from_folder).
PLACE = STRING
RELATIVE = {**STRING, "pattern": r"^(?!/)(?!.*(?:^|/)\.\.?(/|$))[^\x00]+$"}
CASE_ID = {"type": "string", "pattern": r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*$"}
ENV_NAME = {"type": "string", "pattern": r"^[A-Za-z_][A-Za-z0-9_]*$"}
ENVIRONMENT = {"type": "object", "propertyNames": ENV_NAME, "additionalProperties": {"type": "string", "pattern": r"^[^\x00]*$"}}
PLAYER_ID = {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,31}$", "not": {"enum": ["main", "all", "server"]}}
ANY_PLAYER = {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,31}$"}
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

HOOK = closed(["command"], command=array(STRING, minItems=1), timeoutSeconds={**POSITIVE, "default": 60})
# A host driver runs beside the Player for the whole scene and decides the verdict with its exit code.
DRIVER = closed(
    ["command"], command=array(STRING, minItems=1),
    timeoutSeconds={**POSITIVE, "default": 600}, closeSeconds={**POSITIVE, "default": 30},
)

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# When a case starts, in the server's (and through it the client's) time.
CLOCK = {"oneOf": [
    closed(["timeOfDay"], timeOfDay={"type": "string", "pattern": TIME_OF_DAY},
           utcOffset={"type": "string", "pattern": UTC_OFFSET, "default": "+00:00"},
           weekdays=array({"enum": list(WEEKDAYS)}, minItems=1, uniqueItems=True)),
    closed(["at"], at={"type": "string", "format": "date-time"}),
    closed(["offsetSeconds"], offsetSeconds={"type": "number", "minimum": -31622400, "maximum": 31622400}),
]}

SNAPSHOT = dict(
    sqlite={**RELATIVE, "allOf": [{"pattern": r"^server-data/[^/]+"}]},
    query=STRING, jsonColumnKey=STRING, rolePath={**STRING, "default": "role"},
)

MANIFEST = manifest(
    CONTRACT, ["runner", "profiles", "cases"],
    # A game with a server names the server, its trace and its database; one that keeps its save on the device names the save file.
    runner={**closed(
        ["app", "player"],
        app=PLACE,
        save=closed(["file"], file=RELATIVE, format={"enum": ["json", "grea-save"], "default": "json"}),
        server=closed(
            ["command", "readyEnv"],
            command=array(STRING, minItems=1), readyEnv=ENV_NAME, readyPrefix=STRING,
            readyTimeoutSeconds={**POSITIVE, "default": 30}, clockEnv=ENV_NAME,
            # Where the ready line names the addresses the Player uses; the started server must own their ports.
            addressPaths=array(STRING, minItems=1, uniqueItems=True),
        ),
        player=closed(
            ["scenarioEnv"],
            scenarioEnv=ENV_NAME, args=array({"type": "string", "pattern": r"^[^\x00]*$"}),
            launcher=array(STRING),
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
        beforePlayer=HOOK, driver=DRIVER,
        # Failed cases run again after the first pass, by default one Player at a time so machine load cannot repeat.
        rerun=closed(["max"], max={**INTEGER, "minimum": 0, "maximum": 5},
                     workers={**INTEGER, "minimum": 1, "default": 1}, clockProbe=CLOCK),
        clock=CLOCK,
        # Texts a player should never see, read from the step runner's log. "report" lists them, "fail" fails the case.
        textAudit=closed([], mode={"enum": ["report", "fail"], "default": "report"}, ignore=array(STRING, uniqueItems=True),
                         patterns=array(closed(["id", "pattern"], id=CASE_ID, pattern=STRING))),
        # How --capture-windows photographs every window the selected cases open; "always" does it without the option.
        # "skip" names windows that fade by themselves, such as toasts.
        captureWindows=closed([], always={"type": "boolean", "default": False}, perWindow={**INTEGER, "minimum": 1, "maximum": 10, "default": 2}, window=STRING,
                              skip=array(STRING, uniqueItems=True),
                              settleSeconds={"type": "number", "minimum": 0, "maximum": 30, "default": 2}),
        # How --screens shows every photographed page on several screens; "always" does it without the option.
        screens=SCREENS,
        failureRules=array(closed(
            ["id", "class", "pattern"],
            id=CASE_ID, pattern=STRING, reason=STRING, cases=array(STRING, uniqueItems=True),
            **{"class": {"enum": ["environment", "known", "clock"]}},
        )),
    ), "oneOf": [
        {"required": ["server", "gateway", "snapshot"], "properties": {"save": False}},
        {"required": ["save"], "properties": {"server": False, "gateway": False, "snapshot": False, "clock": False}},
    ]},
    profiles={
        "type": "object", "minProperties": 1, "propertyNames": STRING,
        "additionalProperties": {"oneOf": [PLACE, closed(["template"], template=PLACE)]},
    },
    cases=array(closed(
        ["id", "profile", "scenario", "seed"],
        id=CASE_ID, profile=STRING, scenario=PLACE,
        seed={"oneOf": [{"const": "fresh"}, {"type": "string", "pattern": "^case:" + CASE_ID["pattern"][1:]}, {**STRING, "pattern": r"^(?!case:)[^\x00]*/"}]},
        role={"const": "bootstrap"}, timeoutSeconds=POSITIVE, seedMaxAgeSeconds=POSITIVE,
        clock=CLOCK,
        prepare=closed(["command"], command=array(STRING, minItems=1), timeoutSeconds={**POSITIVE, "default": 300}),
        env={
            "type": "object", "propertyNames": ENV_NAME,
            "additionalProperties": {"type": "string", "pattern": r"^[^\x00]*$"},
        },
        # Other players in the same scene. Each is a program without a picture that speaks the game's protocol.
        players=array(closed(["id", "command"], id=PLAYER_ID, command=array(STRING, minItems=1), env=ENVIRONMENT), minItems=1, maxItems=64),
        seeEachOther={"type": "boolean", "default": True},
        # What they do together: who has to take part, and to whom it must belong by the rules of the game.
        targets=array(closed(["target"], target=STRING, by=array(ANY_PLAYER, minItems=1, uniqueItems=True), owners=array(ANY_PLAYER, uniqueItems=True)), minItems=1),
        # Who loses the connection and comes back: how far each value of its state may differ afterwards, and whether the
        # others still see it meanwhile.
        comeBack=closed(["players"], players=array(ANY_PLAYER, minItems=1, uniqueItems=True), withinSeconds={**POSITIVE, "default": 30},
                        keep={"type": "object", "minProperties": 1, "propertyNames": STRING, "additionalProperties": {"type": "number", "minimum": 0}},
                        stillSeen={"type": "boolean"}, settleSeconds={"type": "number", "minimum": 0, "default": 2}),
        # Runs before the server ends and writes what the server decided to {run}/players/server.jsonl.
        referee=HOOK,
        snapshot=closed([], **{key: {k: v for k, v in rule.items() if k != "default"} for key, rule in SNAPSHOT.items()}),
        expect=EXPECT, ledger=array(LEDGER), tags=array(STRING, uniqueItems=True),
        cold=closed(["scenario"], scenario=PLACE, ledgerUnchanged={"type": "boolean"}, expect=EXPECT),
    ), minItems=1),
)


def from_folder(document, folder):
    """The valid manifest with every relative place taken from ``folder``, the one the manifest lies in."""
    def place(value):
        return str(folder / value)      # An absolute path stays as it is.
    document["runner"]["app"] = place(document["runner"]["app"])
    document["profiles"] = {name: {"template": place(value["template"])} if isinstance(value, dict) else place(value) for name, value in document["profiles"].items()}
    for case in document["cases"]:
        for row in filter(None, (case, case.get("cold"))):
            row["scenario"] = place(row["scenario"])
        if case["seed"] != "fresh" and not case["seed"].startswith("case:"):
            case["seed"] = place(case["seed"])
    return document


def documents():
    return {SCHEMA_NAME: MANIFEST}
