"""WeChat mini-game packages: what a check found, what one transfer did, and the list before a version is submitted for review.

No document has a field for an AppID, a key or an address of the game: those stay in local files and the environment.
"""

from .qa_smoke import SCHEMA, SHA256, closed

CHECK = "grea-weixin-check/1"
SEND = "grea-weixin-send/1"
REVIEW = "grea-weixin-review/1"
ANSWERS = "grea-weixin-review-answers/1"
CHECK_FILE = "weixin-check.schema.json"
SEND_FILE = "weixin-send.schema.json"
REVIEW_FILE = "weixin-review.schema.json"
ANSWERS_FILE = "weixin-review-answers.schema.json"

_TEXT = {"type": "string", "minLength": 1}
_TEXTS = {"type": "array", "items": _TEXT}
_COUNT = {"type": "integer", "minimum": 0}
_DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}

# failed: do not deliver. warning: look at it. not_run: the package does not tell; it is not a pass. not_applicable: the
# package has no such part, e.g. no Unity program.
STATES = ("passed", "failed", "warning", "not_run", "not_applicable")
CHECKS = ("package.files", "size.main", "size.package", "size.subpackages", "code.size", "code.entry", "script.syntax",
          "render.exposure", "release.testCode", "release.development", "release.addresses",
          "release.addressesInCode", "app.id")

CHECK_DOCUMENT = {
    "$schema": SCHEMA,
    "title": CHECK,
    **closed(
        ["contract", "verdict", "contentSha256", "sizes", "checks", "notes"],
        contract={"const": CHECK},
        # not_checked: nothing failed, but at least one check could not run.
        verdict={"enum": ["passed", "failed", "not_checked"]},
        contentSha256=SHA256,
        sizes=closed(["main", "package", "subpackages"], main=_COUNT, package=_COUNT,
                     subpackages={"type": "array", "items": closed(["name", "bytes"], name=_TEXT, bytes=_COUNT)}),
        checks={"type": "array", "items": closed(
            ["id", "state", "message", "details"], id={"enum": list(CHECKS)}, state={"enum": list(STATES)}, message=_TEXT, details=_TEXTS)},
        notes=_TEXTS,
    ),
}

# same / different: compared with the local bytes. missing: only here, extra: only on the platform.
# not_compared: the platform rewrites this part, so its size proves nothing.
PARTS = ("same", "different", "missing", "extra", "not_compared")

SEND_DOCUMENT = {
    "$schema": SCHEMA,
    "title": SEND,
    **closed(
        ["contract", "status", "action", "contentSha256", "check", "parts", "notes"],
        contract={"const": SEND},
        # planned: nothing was sent. mismatch: the platform got something else. unverified: sent, but no part could be compared.
        status={"enum": ["planned", "sent", "mismatch", "unverified"]}, action={"enum": ["preview", "upload"]},
        version=_TEXT, description=_TEXT, contentSha256=SHA256, check={"enum": ["passed", "failed", "not_checked"]},
        parts={"type": "array", "items": closed(
            ["name", "localBytes", "platformBytes", "state"], name=_TEXT, localBytes={"type": ["integer", "null"], "minimum": 0},
            platformBytes={"type": ["integer", "null"], "minimum": 0}, state={"enum": list(PARTS)})},
        sentUtc=_TEXT, qr=_TEXT, notes=_TEXTS,
    ),
}

_SOURCE = closed(["url", "edited", "read"], url=_TEXT, edited={"oneOf": [{"type": "null"}, _DATE]}, read=_DATE)

REVIEW_DOCUMENT = {
    "$schema": SCHEMA,
    "title": REVIEW,
    **closed(
        ["contract", "verdict", "version", "createdUtc", "contentSha256", "items", "notes"],
        contract={"const": REVIEW},
        # incomplete: nothing is wrong so far, but an item is still not_run.
        verdict={"enum": ["ready", "problem", "incomplete"]}, version=_TEXT, createdUtc=_TEXT, contentSha256=SHA256,
        items={"type": "array", "items": closed(
            ["id", "title", "state", "rule", "sources", "found", "todo"], id=_TEXT, title=_TEXT,
            # passed only comes from a check; confirmed only from a named person.
            state={"enum": ["passed", "confirmed", "not_applicable", "problem", "not_run"]},
            # What the platform asks for, in our words. Empty sources: no official page was found, and the rule says so.
            rule=_TEXT, sources={"type": "array", "items": _SOURCE}, found=_TEXTS, todo=_TEXT,
            by=_TEXT, date=_DATE, note=_TEXT)},
        notes=_TEXTS,
    ),
}

# Written by a person. An item without an answer stays not_run.
ANSWERS_DOCUMENT = {
    "$schema": SCHEMA,
    "title": ANSWERS,
    **closed(
        ["contract", "version", "items"], contract={"const": ANSWERS},
        # The version the answers were given for. Items that change with every version do not count for another one.
        version=_TEXT,
        items={"type": "array", "items": {
            **closed(["id", "state"], id=_TEXT, state={"enum": ["confirmed", "not_applicable", "problem", "not_run"]}, by=_TEXT, date=_DATE, note=_TEXT,
                     # What was entered in the platform's console, compared with what the package uses.
                     declared=_TEXTS),
            "if": {"properties": {"state": {"enum": ["confirmed", "not_applicable", "problem"]}}},
            "then": {"required": ["id", "state", "by", "date"]}}},
    ),
}


def documents():
    return {CHECK_FILE: CHECK_DOCUMENT, SEND_FILE: SEND_DOCUMENT, REVIEW_FILE: REVIEW_DOCUMENT, ANSWERS_FILE: ANSWERS_DOCUMENT}
