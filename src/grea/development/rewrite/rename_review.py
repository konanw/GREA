"""Classify unresolved rows whose original state can be retained during apply."""
from collections import Counter
import re


def classify(category, row):
    reason = row.get("reason", "")
    if category == "node" and reason in {
        "node semantics require review", "node name requires review", "node role has no semantic name",
    }:
        return "node naming retained"
    if category == "selector":
        if re.fullmatch(r"(?:selector|root) matches \d+ (?:nodes|objects)", reason):
            return "selector target missing or ambiguous"
        if reason in {"selector root or anchor is unresolved", "runtime item context requires review",
                      "runtime resource instance name requires review"}:
            return "selector requires runtime context"
    if category == "code" and row["kind"] != "unclassifiedNameLiteral":
        if re.fullmatch(r"(?:root|window ID|resource key) matches \d+ (?:objects|registered assets|window Prefabs)", reason):
            return "lookup target missing or ambiguous"
        if reason in {
            "computed Resources key has no statically proven window target",
            "computed lookup requires runtime binding evidence",
            "lookup receiver or inherited hierarchy needs binding evidence",
            "name assignment or comparison requires a bound runtime object",
        }:
            return "lookup requires runtime context"
        if reason in {"constant has other uses outside the proven lookup sites",
                      "source span is shared with an unresolved lookup"}:
            return "shared lookup value retained"
        if reason in {"reflection or component lookup requires explicit type identity",
                      "resource key literal matches multiple window assets"}:
            return "lookup identity unresolved"
    return None


def review_gate(inventory):
    counts, blockers = Counter(), []
    for category, rows in (("window", inventory.windows.values()), ("node", inventory.nodes),
                           ("code", inventory.references), ("selector", inventory.selectors)):
        for row in rows:
            if not row["needsReview"]:
                continue
            classification = classify(category, row)
            if classification:
                row["reviewClassification"] = classification
                counts[classification] += 1
            else:
                blockers.append(dict(code="UNCLASSIFIED_RENAME_REVIEW", category=category, **{
                    key: row[key] for key in ("sourceFile", "line", "assetPath", "gameObjectFileId", "scenarioPath",
                                               "pointer", "old", "span", "reason") if key in row}))
    return dict(counts), blockers
