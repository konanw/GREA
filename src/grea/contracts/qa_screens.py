"""One page on several screens: the screens, the limits a page is judged by, and what to leave out.

The same object stands in a suite's runner.screens and in the file given to `qa screens-report --config`."""

from .qa_smoke import closed

CONTRACT = "grea-screens/1"
RESULT_CONTRACT = "grea-screens-report/1"
FILENAME = "qa-screens.schema.json"
KINDS = ("under-notch", "text-over-text", "text-off-screen", "text-out-of-frame", "text-cut", "edge-gap", "edge-seam",
         "button-covered", "button-small", "button-off-screen")

# Widths are equal, so that the three pictures of a page stand side by side at one scale. Insets are left, top, right, bottom.
DEFAULT_SHAPES = (
    dict(id="normal", width=750, height=1334),
    dict(id="notch", width=750, height=1624, safe=[0, 88, 0, 68], corner=78),
    dict(id="tablet", width=750, height=1000, limits=dict(buttonPixels=20)),    # the same picture is twice as large in the hand
)
# Examples to start from; every project sets its own. Pixels are those of a screen 750 wide and grow with the width.
DEFAULT_LIMITS = dict(
    notchShare=0.1,         # share of a text or button the notch, a round corner or the bar at the bottom may cover
    notchShareAtEdge=0.5,   # the same for a button that reaches the edge of the screen on purpose
    textOverlap=0.35,       # share of the lower text two texts may overlap
    textOverlapPixels=4,    # and the width from which an overlap counts
    textPixels=3,           # how far letters may reach beyond the screen or their frame
    buttonHit=0.5,          # share of a button a tap has to reach
    buttonPixels=40,        # shortest side of a button
    buttonOffScreen=0.25,   # share of a button that may lie beyond the screen
    edgePixels=2,           # widest strip a background may leave free at an edge
    seamColor=12,           # colour difference (0-255) that shows as a seam
)

_TEXT = {"type": "string", "minLength": 1, "maxLength": 1024}
_SIDE = {"type": "integer", "minimum": 64, "maximum": 8192}
_INSETS = {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 8192}, "minItems": 4, "maxItems": 4}
_SHARES = ("notchShare", "notchShareAtEdge", "textOverlap", "buttonHit", "buttonOffScreen")


def _limits(defaults):
    return closed([], **{key: {"type": "number", "minimum": 0, "maximum": 1 if key in _SHARES else 8192, **({"default": value} if defaults else {})}
                         for key, value in DEFAULT_LIMITS.items()})


SHAPE = closed(
    ["id", "width", "height"],
    id={"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$"}, title=_TEXT, width=_SIDE, height=_SIDE,
    safe=_INSETS,       # what the game reads as Screen.safeArea, as insets
    corner={"type": "number", "minimum": 0, "maximum": 1000},
    # Left, top, right, bottom of what covers the picture. Without it everything outside the safe area counts as covered.
    cutouts={"type": "array", "maxItems": 20, "items": _INSETS},
    limits=_limits(False),      # what differs on this screen, such as the size of a button on a large device
)
SETTINGS = closed(
    [],
    always={"type": "boolean", "default": False},
    shapes={"type": "array", "items": SHAPE, "minItems": 1, "maxItems": 8, "default": [dict(row) for row in DEFAULT_SHAPES]},
    settleSeconds={"type": "number", "minimum": 0, "maximum": 30, "default": 0.5},
    # Windows that have to be in the pictures; one that is not is reported as missing.
    pages={"type": "array", "items": _TEXT, "uniqueItems": True, "maxItems": 5000},
    limits=_limits(True),
    # Findings that are meant to be so. Names may hold * and ?; what is left out matches everything.
    ignore={"type": "array", "maxItems": 1000, "items": closed(
        ["reason"], reason=_TEXT, kind={"enum": list(KINDS)}, page=_TEXT, screen=_TEXT, node=_TEXT)},
)
SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": CONTRACT, **SETTINGS}


def documents():
    return {FILENAME: SCHEMA}
