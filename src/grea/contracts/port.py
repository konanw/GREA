"""Documents of a reimplementation: a game written again in C#, system by system, next to its running original.

The plan is written by people, the state only by commands. A run is what one client did with one step scenario; the
original and the new client write the same document, so they can be compared.
"""

from .qa_smoke import closed

SCHEMA = "https://json-schema.org/draft/2020-12/schema"
PLAN = "grea-port-plan/1"
RULES = "grea-port-inventory-rules/1"
INVENTORY = "grea-port-inventory/1"
CHECK = "grea-port-check/1"
RUN = "grea-port-run/1"
COMPARISON = "grea-port-comparison/1"
STATE = "grea-port-state/1"

FACTS = ("messages", "config", "prefabs")
# Of a version, the unit the user accepts.
VERSION_EVENTS = ("delivered", "accepted", "rejected")
EVENTS = ("started", "rework", "compared", "played", "switched", "reverted", "resumed")
# What a specification has to answer before anyone writes code. The template in the grea-develop skill has the same headings.
SECTIONS = ("范围", "入口与界面", "消息", "状态归属", "配置", "规则与公式", "边界情况", "验收步骤")

_NAME = {"type": "string", "minLength": 1, "maxLength": 400}
_ID = {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{0,63}$"}
_NAMES = {"type": "array", "items": _NAME, "uniqueItems": True, "maxItems": 20000}
_IDS = {"type": "array", "items": _ID, "uniqueItems": True, "maxItems": 500}
_COUNT = {"type": "integer", "minimum": 0}
_SHA = {"type": "string", "pattern": "^[0-9a-f]{64}$"}

_SYSTEM = closed(
    ["title", "phase"],
    title=_NAME,
    # 1 is the first phase. "later" is postponed, "out" will not be written again; both need a reason.
    phase={"oneOf": [{"type": "integer", "minimum": 1, "maximum": 99}, {"enum": ["later", "out"]}]},
    reason=_NAME,
    # Modules of the original, to read. Nothing of them may enter the new code.
    original=_NAMES, characters=_COUNT,
    # Folders or files of the new code, relative to the project. Each belongs to one system.
    code=_NAMES,
    # Messages only this system answers to or sends. Others read its state through its code.
    messages=_NAMES, config=_NAMES,
    # Prefab of the project -> node paths the code looks up.
    prefabs={"type": "object", "additionalProperties": _NAMES},
    spec=_NAME, scenarios=_NAMES,
    # Systems whose new code this one calls.
    dependsOn=_IDS,
    # The word in switchFile that selects old or new for this system.
    switch=_NAME,
)

PLAN_DOCUMENT = {
    "$schema": SCHEMA, "title": PLAN,
    **closed(
        ["contract", "project", "pilots", "systems"],
        contract={"const": PLAN}, note={"type": "string", "maxLength": 4000},
        # The Unity project, relative to this file.
        project=_NAME,
        # Written, compared and played before any other system may start. Take one small and one difficult system.
        pilots={**_IDS, "minItems": 2},
        # The one C# file that chooses old or new for each system.
        switchFile=_NAME,
        # Step keys and phases of the project, as for "grea qa steps-check".
        stepsExtension=_NAME,
        rules=closed(
            [],
            # Regular expressions that must not match in new code, besides the built-in ones.
            forbidden=_NAMES,
            allowed={"type": "array", "maxItems": 200, "items": closed(["path", "pattern", "reason"], path=_NAME, pattern=_NAME, reason=_NAME)},
            sections=_NAMES,
            # So many failed comparisons or rejections of one system stop the roll-out until a person has decided.
            reworkLimit={"type": "integer", "minimum": 1, "maximum": 50},
        ),
        compare=closed(
            [],
            ignoreMessages=_NAMES,
            # "message/field/*/time": a message (* for all) and the way to the field in its body.
            ignoreFields=_NAMES,
            ignoreState=_NAMES,
            ignoreTexts=_NAMES,
            # Pictures that differ in a larger share than this are listed to be looked at.
            pictureChange={"type": "number", "minimum": 0, "maximum": 1},
        ),
        systems={"type": "object", "minProperties": 1, "propertyNames": _ID, "additionalProperties": _SYSTEM},
        # What is handed to the user together, in this order. A system belongs to one version at most.
        versions={"type": "array", "maxItems": 100, "items": closed(["id", "title", "systems"], id=_ID, title=_NAME, systems={**_IDS, "minItems": 1})},
    ),
}

RULES_DOCUMENT = {
    "$schema": SCHEMA, "title": RULES,
    **closed(
        ["contract"],
        contract={"const": RULES},
        # Regular expressions with one group: the message, the table or the prefab a module names.
        patterns=closed([], **{name: _NAMES for name in FACTS}),
        systems={"type": "object", "propertyNames": _ID,
                 "additionalProperties": closed(["title", "modules"], title=_NAME, modules=_NAMES)},
        # Engine and library modules to leave out.
        ignore=_NAMES,
    ),
}

_MESSAGE = closed(["direction", "id", "body"], direction={"enum": ["send", "receive"]}, id=_NAME, body={})
RUN_DOCUMENT = {
    "$schema": SCHEMA, "title": RUN,
    **closed(
        ["contract", "client", "build", "scenario", "scenarioSha256", "start", "viewport", "status", "steps", "messages", "problems"],
        contract={"const": RUN}, client={"enum": ["original", "new"]},
        # What was run: a digest of the package or Player, or its version.
        build=_NAME,
        # Digest of the new code when the run was read, to notice a later change.
        system={"oneOf": [_ID, {"type": "null"}]}, codeSha256={"oneOf": [_SHA, {"type": "null"}]},
        scenario=_NAME, scenarioSha256=_SHA,
        # The save or account the run began with. Both runs have to name the same one.
        start=_NAME, viewport={"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 2, "maxItems": 2},
        status={"enum": ["passed", "failed"]},
        steps={"type": "array", "items": closed(
            ["index", "label", "kind", "texts"],
            index=_COUNT, label={"type": "string"},
            # request: sent without the interface, so it proves nothing about the player's way.
            kind={"enum": ["click", "look", "request"]},
            texts={"type": "array", "items": {"type": "string"}},
            # Those of them a player cannot see without scrolling; a client that only makes the visible rows has none.
            hidden={"type": "array", "items": {"type": "string"}}, picture={"type": "string"}, failure={"type": "string"})},
        messages={"type": "array", "items": {**_MESSAGE, "required": [*_MESSAGE["required"], "step"],
                                             "properties": {**_MESSAGE["properties"], "step": _COUNT}}},
        # Save or server state after the last step.
        state={}, problems={"type": "array", "items": {"type": "string"}},
    ),
}


def documents():
    return {"port-plan.schema.json": PLAN_DOCUMENT, "port-inventory-rules.schema.json": RULES_DOCUMENT,
            "port-run.schema.json": RUN_DOCUMENT}
