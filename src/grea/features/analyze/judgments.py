"""Read the gameplay evidence and the analyst's judgments for the report, and check the judgments against the rules.

The checks keep a report honest: every evidence id a judgment names must exist in the evidence it was made on, a
competitor needs a source with an address and the date it was read, a market figure needs the source it comes from,
the two loop diagrams must hold together, and an image prompt must not name the original game, its makers or a competitor.
"""

from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from grea.contracts.analysis_gameplay import (ANIMATIONS_CONTRACT, ANIMATIONS_DOCUMENT, EVIDENCE_CONTRACT, EVIDENCE_DOCUMENT, JUDGMENTS_CONTRACT,
                                              JUDGMENTS_DOCUMENT)
from grea.kernel.errors import fail
from grea.kernel.io import load, read, sha

from .loops import problem

FIGURES = ("downloads", "revenue", "rank", "rating")


def _validate(schema, document, code, location):
    try:
        Draft202012Validator(schema).validate(document)
    except ValidationError as error:
        where = "/".join(map(str, error.absolute_path)) or "$"
        fail(code, f"{location}#{where}", f"{error.validator}: {error.message[:300]}")


def _ids(value):
    """Every evidence id named anywhere in a judgments document."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "evidence" and isinstance(item, list):
                yield from item
            else:
                yield from _ids(item)
    elif isinstance(value, list):
        for item in value:
            yield from _ids(item)


def _names(judgments, analysis):
    names = list(judgments.get("names") or [])
    if (judgments.get("overview") or {}).get("name"):
        names.append(judgments["overview"]["name"])
    for field in ("label", "packageName"):
        row = ((analysis or {}).get("platform") or {}).get(field)
        if row and row.get("basis") != "unknown" and isinstance(row.get("value"), str):
            names.append(row["value"])
    names += [item["name"] for item in (judgments.get("competitors") or {}).get("items", [])]
    return [name for name in dict.fromkeys(names) if len(name.strip()) >= 2]


def check(judgments, evidence=None, analysis=None, location="judgments.json"):
    """Raise on the first rule a judgments document breaks."""
    _validate(JUDGMENTS_DOCUMENT, judgments, "JUDGMENTS_INVALID", location)
    if evidence is not None:
        known = {row["id"] for row in evidence["evidence"]}
        unknown = sorted(set(_ids(judgments)) - known)
        if unknown:
            fail("JUDGMENT_EVIDENCE_UNKNOWN", location, "Evidence ids not in gameplay-evidence.json: " + ", ".join(unknown[:10]))
        pinned = judgments.get("gameplayEvidence") or {}
        if pinned.get("sha256") and pinned["sha256"] != evidence["_sha256"]:
            fail("JUDGMENT_EVIDENCE_STALE", location, "The judgments were made on another gameplay-evidence.json")
        if pinned.get("source") and pinned["source"] != evidence["source"]["sha256"]:
            fail("JUDGMENT_EVIDENCE_STALE", location, "The judgments were made on the evidence of another package")
    for index, item in enumerate((judgments.get("competitors") or {}).get("items", [])):
        for figure in FIGURES:
            value = (item.get("market") or {}).get(figure)
            if value and value["source"] >= len(item["sources"]):
                fail("MARKET_FIGURE_SOURCE", f"{location}#competitors.items[{index}].market.{figure}",
                     "A market figure must name one of the competitor's sources")
    for loop in ("playLoop", "resourceLoop"):
        if judgments.get(loop) and (wrong := problem(loop, judgments[loop])):
            fail("LOOP_INVALID", f"{location}#{loop}", wrong)
    names = _names(judgments, analysis)
    for index, part in enumerate((judgments.get("art") or {}).get("parts", [])):
        text = (part["prompt"] + " " + part.get("negative", "")).lower()
        hit = next((name for name in names if name.lower() in text), None)
        if hit:
            fail("PROMPT_NAMES_WORK", f"{location}#art.parts[{index}].prompt",
                 "An image prompt describes the style only; it must not name the game, its makers or a competitor")
    return judgments


def load_gameplay(gameplay=None, judgments=None, analysis=None, animations=None):
    """dict(evidence, judgments, animations, inputs) for the report; every part may be None."""
    result = dict(evidence=None, judgments=None, animations=None, inputs=[])
    if gameplay:
        path = Path(gameplay).expanduser().resolve()
        raw = read(path, max_bytes=256 * 1024 * 1024)
        document = load(raw, max_nodes=20_000_000)
        if document.get("contract") != EVIDENCE_CONTRACT:
            fail("GAMEPLAY_CONTRACT", str(path), f"Expected {EVIDENCE_CONTRACT}")
        _validate(EVIDENCE_DOCUMENT, document, "GAMEPLAY_INVALID", str(path))
        if analysis and document["source"]["sha256"] != analysis["source"]["sha256"]:
            fail("GAMEPLAY_SOURCE_MISMATCH", str(path), "gameplay-evidence.json and analysis.json describe different packages")
        document["_sha256"] = sha(raw)
        document["_folder"], document["_path"] = str(path.parent), str(path)
        result["evidence"] = document
        result["inputs"].append(path)
    if judgments:
        path = Path(judgments).expanduser().resolve()
        document = load(read(path, max_bytes=8 * 1024 * 1024))
        if document.get("contract") != JUDGMENTS_CONTRACT:
            fail("JUDGMENTS_CONTRACT", str(path), f"Expected {JUDGMENTS_CONTRACT}")
        result["judgments"] = check(document, result["evidence"], analysis, str(path))
        result["inputs"].append(path)
    if animations:
        path = Path(animations).expanduser().resolve()
        document = load(read(path, max_bytes=8 * 1024 * 1024))
        if document.get("contract") != ANIMATIONS_CONTRACT:
            fail("ANIMATIONS_CONTRACT", str(path), f"Expected {ANIMATIONS_CONTRACT}")
        _validate(ANIMATIONS_DOCUMENT, document, "ANIMATIONS_INVALID", str(path))
        for row in document["items"]:
            for key in ("gif", "still"):
                if Path(row[key]).name != row[key].removeprefix("gifs/") or not (path.parent / row[key]).is_file():
                    fail("ANIMATION_FILE_MISSING", str(path), f"{row['path']}: {row[key]}")
        document["_folder"] = str(path.parent)
        result["animations"] = document
        result["inputs"].append(path)
    return result
