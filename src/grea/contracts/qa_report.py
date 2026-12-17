"""One report over any mix of QA results, with coverage against an optional project inventory."""

from .qa_smoke import closed

CONTRACT = "grea-qa-report/1"
INVENTORY_CONTRACT = "grea-qa-inventory/1"
INVENTORY_FILENAME = "qa-inventory.schema.json"

# Coverage groups the report can measure itself; tags come from the suite manifest.
GROUPS = ("windows", "commands", "tags")

_NAME = {"type": "string", "minLength": 1, "maxLength": 400}
_ITEM = {"oneOf": [_NAME, closed(
    ["id"], id=_NAME, label=_NAME,
    # Other names the same window goes by in scenarios, for example an old prefab path.
    aliases={"type": "array", "items": _NAME, "uniqueItems": True, "maxItems": 50},
    # Why an item is outside this project's acceptance; excluded items are listed but not counted as missing.
    excluded=_NAME,
)]}

INVENTORY = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": INVENTORY_CONTRACT,
    **closed(["contract", "groups"], contract={"const": INVENTORY_CONTRACT}, note={"type": "string", "maxLength": 4000},
             groups=closed([], **{name: {"type": "array", "items": _ITEM, "maxItems": 20000} for name in GROUPS})),
}


def documents():
    return {INVENTORY_FILENAME: INVENTORY}
