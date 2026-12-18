"""Choose one main window per first-level feature, with the core screens fixed and the recording first.

Inputs are the interface Prefabs of ``ui_candidates`` (text facts and a text score) and, when available, what their
rendered pictures show and whether the recording showed them. Everything is computed; nothing is guessed from names
for the core screens:

- login: an interface the start scene (the first enabled scene of the build settings) references directly;
- main city or lobby: the full-screen interface the recording showed longest (needs a recording);
  a picture counts as seen when it is the first candidate of a recorded screen with at least the confident score;
- main menu bar: a full-screen root whose drawn content lies in a band along the top or bottom edge, with at least four
  buttons.

A picture is almost empty when less than 5% of it is opaque, or when edges make up less than 2% of its opaque part and
fewer than 15% of the cells of a grid over it hold any edge (a plain panel or only a window frame, the content filled in
at run time); a picture the recording matched confidently is never empty. An empty main window
is replaced by the next best one of its feature; a feature with nothing better gets none.

Features are ranked by their game classes: the distinct project scripts (not packages, Editor folders or conversion
helpers) on the feature's interface Prefabs. For a converted Cocos game these are the classes the package analysis
reads from the game code (a converted script's name carries the class's script UUID). The core screens come first;
the limit then leaves out the features with the fewest classes.
"""

from pathlib import Path

from .ui_candidates import words as _words

SEEN_BONUS = 3
EMPTY_OPAQUE = 0.05
EMPTY_DETAIL = 0.02
BAR_BUTTONS = 4
ROLES = ("login", "mainCity", "navBar")


EMPTY_SPREAD = 0.15


def is_empty(fact):
    if not fact or fact.get("seen"):
        return False
    return fact.get("opaqueShare", 1) < EMPTY_OPAQUE or \
        (fact.get("detail", 1) < EMPTY_DETAIL and fact.get("spread", 1) < EMPTY_SPREAD)


def _screen_like(row):
    size = row.get("size") or [0, 0]
    return row.get("stretch") or size == [0.0, 0.0] or any("fullScreen" in r["reason"] or "largePanel" in r["reason"]
                                                           for r in row["reasons"])


def _full(row):
    size = row.get("size") or [0, 0]
    return row.get("stretch") or size == [0.0, 0.0] or any(r["reason"] in ("fullScreen", "screenContainer")
                                                           for r in row["reasons"])


def core_windows(rows, facts):
    """{role: (path, why)} for the core screens that can be told from structure, pictures and recording."""
    found = {}
    usable = [r for r in rows if not r["common"] and not is_empty(facts.get(r["path"]))]
    login = [r for r in usable if r.get("startup") and _full(r)]
    if login:
        best = max(login, key=lambda r: (r["score"], r["nodes"], r["path"]))
        found["login"] = (best["path"], "startupScene")
    seen = [(facts[r["path"]]["seen"]["seconds"], r) for r in usable
            if facts.get(r["path"], {}).get("seen") and _full(r) and not facts[r["path"]].get("band")]
    if seen:
        seconds, best = max(seen, key=lambda item: (item[0], item[1]["path"]))
        found["mainCity"] = (best["path"], f"longestOnScreen:{round(seconds)}s")
    bars = [r for r in rows if facts.get(r["path"], {}).get("band") and _full(r) and r["buttons"] >= BAR_BUTTONS]
    if bars:
        best = max(bars, key=lambda r: (r["buttons"], facts[r["path"]]["band"] == "bottom", r["path"]))
        found["navBar"] = (best["path"], f"{facts[best['path']]['band']}Bar:{best['buttons']}buttons")
    return found


def select(rows, limit, facts=None, system_of=None):
    """(feature table, selected paths). ``facts`` maps a Prefab path to {opaqueShare, detail, band, seen}."""
    facts = facts or {}
    for row in rows:
        fact = facts.get(row["path"], {})
        row["final"] = row["score"] + (SEEN_BONUS if fact.get("seen") else 0)
        row["empty"] = is_empty(fact)
        named = any(r["reason"].split(":")[0] in ("windowWord", "featureName", "namedInCode") for r in row["reasons"])
        not_part = not any(r["reason"].startswith(("partWord", "nestedIn")) and r["points"] <= -2 for r in row["reasons"])
        # The recording counts like a name: a window it showed is credible if it looks like a screen.
        row["eligible"] = not row["empty"] and not_part and _screen_like(row) and row["final"] >= 6 and \
            (named or bool(fact.get("seen")) or row.get("startup", False))
    core = core_windows(rows, facts)
    roles = {path: (role, why) for role, (path, why) in core.items()}
    features = {}
    for row in rows:
        if not row["common"] or row["path"] in roles:
            features.setdefault(row["feature"], []).append(row)
    table = []
    for name, members in features.items():
        fixed = [r for r in members if r["path"] in roles]
        # At the same score the first-level folder's own windows come before those of its sub-features, and a shorter
        # name (ShopView before ShopRecordView) before a longer one.
        seen = lambda r: facts.get(r["path"], {}).get("seen", {}).get("screens", 0)
        ranked = sorted(members, key=lambda r: (-r["final"], -seen(r), r.get("depth", 0), len(Path(r["path"]).stem), r["path"]))
        best_text = next((r for r in ranked), None)
        pick = fixed[0] if fixed else next((r for r in ranked if r["eligible"]), None)
        classes = len({c for r in members for c in r.get("classes", [])})
        row = dict(feature=name, system=(system_of(name) if system_of else None) or name, prefabs=len(members), classes=classes,
                   main=pick["path"] if pick else None, score=pick["final"] if pick else best_text["final"],
                   best=(pick or best_text)["path"])
        if pick and pick["path"] in roles:
            row["role"], row["why"] = roles[pick["path"]]
        if pick and facts.get(pick["path"], {}).get("seen"):
            row["seen"] = facts[pick["path"]]["seen"]["screens"]
        if best_text and best_text["empty"] and best_text is not pick and best_text["score"] >= 6:
            row["replaced"] = best_text["path"]
        if not pick:
            row["reason"] = "emptyOnly" if any(r["empty"] and r["score"] >= 6 for r in members) else "noCredibleMain"
        elif "role" not in row:
            # Signs that the pick may not be the feature's main window, for a person to check on the comparison page.
            doubts = []
            if row.get("replaced"):
                doubts.append("replacedEmpty")
            if pick.get("depth", 0):
                doubts.append("subFolder")
            feature_words = {w.lower() for w in _words(name)}
            if any(r["reason"].startswith("secondaryWord") and set(r["reason"].split(":", 1)[1].split(",")) - feature_words
                   for r in pick["reasons"]):
                doubts.append("subWindowName")
            if doubts:
                row["doubts"] = doubts
        table.append(row)
    # Core screens first; then the features with the most game classes, so the limit leaves out small features. The
    # recording only decides inside a feature.
    ranked = sorted((f for f in table if f["main"]),
                    key=lambda f: ("role" not in f, -f["classes"], -f["prefabs"], -f["score"], f["feature"]))
    selected = {f["main"] for f in ranked[:limit]}
    for row in table:
        row["selected"] = row["main"] in selected
        if row["main"] and not row["selected"]:
            row["reason"] = "limit"
    missing = [role for role in ROLES if role not in core]
    return sorted(table, key=lambda f: (not f["selected"], "role" not in f, f["feature"])), selected, missing


def picture_facts(shots_document, base):
    """{prefab path: {opaqueShare, detail, band}} of rendered pictures."""
    facts = {}
    for shot in shots_document["shots"]:
        if shot["status"] == "ok" and shot.get("prefab"):
            facts[shot["prefab"]] = {k: shot[k] for k in ("opaqueShare", "detail", "spread", "band") if k in shot}
    return facts


def recording_facts(pairs_document, keyframes_document, facts, by_shot):
    """Add {seen: {screens, seconds}} for pictures that are the first candidate of a recorded screen with a confident
    score. Among all interfaces near-copies (variants of one window) keep the margin small, so the margin is not asked."""
    seconds = {s["id"]: s["seconds"] for s in keyframes_document["screens"]}
    threshold = pairs_document["parameters"]["confident"]
    for row in pairs_document["screens"]:
        if not row["candidates"] or row["candidates"][0]["score"] < threshold:
            continue
        prefab = by_shot.get(row["candidates"][0]["shot"])
        if not prefab:
            continue
        seen = facts.setdefault(prefab, {}).setdefault("seen", dict(screens=0, seconds=0.0))
        seen["screens"] += 1
        seen["seconds"] = round(seen["seconds"] + seconds.get(row["screen"], 0.0), 1)
    return facts


def apply(candidates, table, selected, missing, limit):
    """Write a selection into the candidates document."""
    candidates["features"] = table
    rows = candidates["prefabs"]
    rows.sort(key=lambda r: (r["path"] not in selected, -r.get("final", r["score"]), r["path"]))
    for rank, row in enumerate(rows):
        row["rank"] = rank + 1
        row["key"] = row["path"] in selected
        for key in ("final", "eligible"):
            row.pop(key, None)
    candidates["parameters"]["key"] = limit
    candidates["core"] = {role: next((f["main"] for f in table if f.get("role") == role), None) for role in ROLES}
    candidates["coreMissing"] = missing
    return candidates


def name(path):
    return Path(path).stem
