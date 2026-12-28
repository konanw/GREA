"""Compare what the original and the new client did with the same scenario from the same save.

Messages the player's actions sent, the texts of the observed windows and the state at the end decide. Pictures never
decide: two engines draw differently, so they are ranked for a person to look at.
"""

import difflib
import html
import json
import re
import shutil
from fnmatch import fnmatchcase
from pathlib import Path

from PIL import Image

from grea.contracts.port import COMPARISON, RUN_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.image_similarity import colour_change
from grea.kernel.io import load, new_output, read, safe, write_json
from .plan import MEGABYTE, Plan, document, matches

TAG = re.compile(r"</?[a-zA-Z]+(?:=[^>]*)?>")
SAMPLE, PIXEL = (188, 334), 24
SHOWN = 200


def without(value, ways, at=""):
    """The value without the fields the ways name; "*" stands for one name or place in a list."""
    if isinstance(value, dict):
        return {key: without(one, ways, f"{at}/{key}") for key, one in value.items() if not _ignored(f"{at}/{key}", ways)}
    if isinstance(value, list):
        return [without(one, ways, f"{at}/{index}") for index, one in enumerate(value) if not _ignored(f"{at}/{index}", ways)]
    # 1 and 1.0 are the same number in JavaScript.
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _ignored(way, ways):
    names = way.strip("/").split("/")
    return any(len(wanted) == len(names) and all(fnmatchcase(name, one) for name, one in zip(names, wanted)) for wanted in ways)


def differences(old, new, at="", found=None):
    """[(way, original value, new value)]"""
    found = [] if found is None else found
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            differences(old.get(key, "(missing)"), new.get(key, "(missing)"), f"{at}/{key}", found)
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for index, (one, two) in enumerate(zip(old, new)):
            differences(one, two, f"{at}/{index}", found)
    elif old != new or isinstance(old, bool) != isinstance(new, bool):
        found.append((at or "/", _short(old), _short(new)))
    return found


def _short(value):
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 300 else text[:300] + "…"


def _sent(run, rules):
    ways = [way.strip("/").split("/") for way in rules.get("ignoreFields", [])]
    for row in run["messages"]:
        if row["direction"] == "send" and not matches(row["id"], rules.get("ignoreMessages", [])):
            own = [way[1:] for way in ways if fnmatchcase(row["id"], way[0])]
            yield dict(step=row["step"], id=row["id"], body=without(row["body"], own))


def _messages(old, new, rules):
    before, after, found = list(_sent(old, rules)), list(_sent(new, rules)), []
    # Pair by kind first, so one wrong field is reported as that field and not as two unrelated messages.
    matcher = difflib.SequenceMatcher(None, [row["id"] for row in before], [row["id"] for row in after], autojunk=False)
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag == "equal":
            for one, two in zip(before[a:b], after[c:d]):
                for way, left, right in differences(one["body"], two["body"]):
                    found.append(dict(kind="message", step=two["step"], message=one["id"], field=way, original=left, new=right))
            continue
        found += [dict(kind="message", step=row["step"], message=row["id"], original=_short(row["body"]), new="(not sent)") for row in before[a:b]]
        found += [dict(kind="message", step=row["step"], message=row["id"], original="(not sent)", new=_short(row["body"])) for row in after[c:d]]
    return found, len(before)


def _texts(row, patterns, key="texts"):
    words = {" ".join(TAG.sub("", text).split()) for text in row.get(key, [])}
    return {word for word in words if word and not any(pattern.search(word) for pattern in patterns)}


def _page(out, rows):
    style = ("body{font:14px sans-serif;margin:20px;background:#f4f4f4}figure{display:inline-block;margin:0 16px 16px 0;padding:8px;background:#fff}"
             "img{height:480px;margin-right:4px}")
    body = [f'<!doctype html><meta charset="utf-8"><title>Original and new</title><style>{style}</style><h1>Original left, new right</h1>']
    for row in rows:
        body.append(f'<figure><img src="{row["images"][0]}"><img src="{row["images"][1]}"><figcaption>step {row["step"]} '
                    f'{html.escape(row["label"])} · {row["changed"]:.0%}</figcaption></figure>')
    (out / "index.html").write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")


def compare(original_path, new_path, output, *, plan_path=None, states=(None, None)):
    paths = [safe(path) for path in (original_path, new_path)]
    paths = [path / "run.json" if path.is_dir() else path for path in paths]
    old, new = (document(path, RUN_DOCUMENT, "PORT_RUN", 256 * MEGABYTE) for path in paths)
    if (old["client"], new["client"]) != ("original", "new"):
        fail("PORT_RUN", str(paths[1]), "Give the run of the original first and the run of the new client second")
    if (states[0] is None) != (states[1] is None):
        fail("PORT_STATE", "state", "Give the state after both runs or after neither")
    for run, path in zip((old, new), states):
        if path:
            run["state"] = load(read(path, 256 * MEGABYTE))
    rules = Plan(plan_path).compare if plan_path else {}
    patterns = [re.compile(text) for text in rules.get("ignoreTexts", [])]
    out = new_output(output, [path.parent for path in paths] + ([plan_path] if plan_path else []))

    reasons = [f"{name}: {old[key]} and {new[key]}" for key, name in (
        ("scenarioSha256", "another scenario file"), ("start", "another starting save"), ("viewport", "another screen")) if old[key] != new[key]]
    findings, pictures, sent = [], [], 0
    if not reasons:
        for client, run in (("original", old), ("new", new)):
            findings += [dict(kind="step", step=row["index"], label=row["label"], client=client, failure=row["failure"])
                         for row in run["steps"] if "failure" in row]
        messages, sent = _messages(old, new, rules)
        findings += messages
        for one, two in zip(old["steps"], new["steps"]):
            if "failure" in one or "failure" in two:
                break  # everything after it is a consequence
            before, after = _texts(one, patterns), _texts(two, patterns)
            lost, added = before - after - _texts(one, patterns, "hidden"), after - before - _texts(two, patterns, "hidden")
            if lost or added:
                findings.append(dict(kind="text", step=one["index"], label=one["label"], original=sorted(lost), new=sorted(added)))
        ways = [way.strip("/").split("/") for way in rules.get("ignoreState", [])]
        if (old.get("state") is None) != (new.get("state") is None):
            findings.append(dict(kind="state", field="/", original=_short(old.get("state")), new=_short(new.get("state"))))
        elif old.get("state") is not None:
            findings += [dict(kind="state", field=way, original=left, new=right)
                         for way, left, right in differences(without(old["state"], ways), without(new["state"], ways))]
        for one, two in zip(old["steps"], new["steps"]):
            if "picture" not in one or "picture" not in two:
                continue
            files = [path.parent / row["picture"] for path, row in zip(paths, (one, two))]
            with Image.open(files[0]) as left, Image.open(files[1]) as right:
                sample = SAMPLE if left.height >= left.width else SAMPLE[::-1]
                changed = colour_change(left.convert("RGB"), right.convert("RGB"), sample, PIXEL)[0]
            images = [f"images/{one['index']:02d}-{side}.png" for side in ("original", "new")]
            (out / "images").mkdir(exist_ok=True)
            for file, image in zip(files, images):
                shutil.copyfile(file, out / image)
            pictures.append(dict(step=one["index"], label=one["label"], changed=round(changed, 4), images=images))
        pictures.sort(key=lambda row: -row["changed"])
        if pictures:
            _page(out, pictures)
    clicks = sum(row["kind"] == "click" for row in new["steps"])
    requests = sum(row["kind"] == "request" for row in new["steps"])
    status = "not_comparable" if reasons else "failed" if findings else "passed"
    limit = rules.get("pictureChange", 0.1)
    # What was not there to compare is said, so an empty comparison is not taken for a good one.
    gaps = [] if reasons else [text for missing, text in (
        (not sent, "the original sent no message, or none was recorded"), (old.get("state") is None, "no state was recorded"),
        (not pictures, "no step has a picture of both"), (not clicks, "no step clicks"),
        (requests, f"{requests} steps send requests directly and do not show the player's way")) if missing]
    result = dict(contract=COMPARISON, status=status, system=new.get("system"), codeSha256=new.get("codeSha256"), scenario=new["scenario"],
                  scenarioSha256=new["scenarioSha256"], start=new["start"], builds=dict(original=old["build"], new=new["build"]),
                  reasons=reasons, steps=len(new["steps"]), clicks=clicks, requests=requests, messagesCompared=sent,
                  findings=findings, gaps=gaps, pictures=pictures, picturesToLookAt=sum(row["changed"] > limit for row in pictures))
    write_json(out / "comparison.json", result)
    summary = dict(result, report=str(out / "comparison.json"), findings=findings[:SHOWN], findingCount=len(findings), pictures=pictures[:10])
    if status == "not_comparable":
        fail("PORT_NOT_COMPARABLE", str(paths[1]), "; ".join(reasons))
    if pictures:
        summary["page"] = str(Path(out) / "index.html")
    return summary
