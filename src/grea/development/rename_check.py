"""Find names that were replaced but are still in a place a player can see: tables, Prefabs, and strings in the code."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from grea.contracts.rename_check import CONFIG, CONTRACT
from grea.development.source_text import LANGUAGES, Source
from grea.development.style_check import fits, project_files
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

SHOWN = 200
AROUND = 24
UNITY = {".prefab", ".unity", ".asset"}
UNITY_FIELDS = ("m_text", "m_Text")
QUOTED = re.compile(r'"(?:\\.|[^"\\])*"' + "|" + r"'(?:''|[^'])*'", re.S)
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a", "b": "\b", "e": "\x1b", "f": "\f", "v": "\v", "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029"}


def _configuration(path):
    path = safe(path)
    document = load(read(path))
    if error := next(Draft202012Validator(CONFIG).iter_errors(document), None):
        fail("RENAME_CHECK_CONFIG", ".".join(map(str, error.absolute_path)) or "$", error.message)
    if same := [old for old, new in document.get("renamed", {}).items() if old == new]:
        fail("RENAME_CHECK_CONFIG", "renamed", f"The new name is the old one: {', '.join(same[:5])}")
    root = safe(path.parent / document.get("root", "."))
    if not root.is_dir():
        fail("RENAME_CHECK_CONFIG", "root", f"There is no folder {root}")
    return document, root


class Names:
    def __init__(self, renamed, banned):
        self.renamed = renamed
        # A longer name first: it says more precisely what was found.
        self.old = re.compile("|".join(map(self._whole, sorted({*renamed, *banned}, key=lambda name: (-len(name), name)))))
        fresh = sorted(set(renamed.values()), key=lambda name: (-len(name), name))
        self.new = re.compile("|".join(map(re.escape, fresh))) if fresh else None

    @staticmethod
    def _whole(name):
        """Names in Latin letters only fit whole words; other scripts write no spaces between words."""
        before = r"(?<![A-Za-z0-9])" if re.match(r"[A-Za-z0-9]", name) else ""
        after = r"(?![A-Za-z0-9])" if re.search(r"[A-Za-z0-9]$", name) else ""
        return before + re.escape(name) + after

    def find(self, text):
        fresh = [hit.span() for hit in self.new.finditer(text)] if self.new else []
        for hit in self.old.finditer(text):
            if not any(start <= hit.start() and hit.end() <= end for start, end in fresh):
                yield hit[0], hit.start()


def _json(value, fields, path="", field=""):
    if isinstance(value, dict):
        for key, one in value.items():
            yield from _json(one, fields, f"{path}.{key}" if path else key, key)
    elif isinstance(value, list):
        for index, one in enumerate(value):
            yield from _json(one, fields, f"{path}[{index}]", field)
    elif isinstance(value, str) and (not fields or field in fields):
        yield field, path, None, value


def _scalar(raw):
    """The text of a YAML scalar the way Unity writes it: long ones are folded over several lines."""
    if raw.startswith('"'):
        text = re.sub(r"\\\n[ \t]*", "", re.sub(r"(?<!\\)\n[ \t]*", " ", raw[1:-1]))
        return re.sub(r"\\(x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|.)", lambda code: chr(int(code[1][1:], 16)) if len(code[1]) > 1 else ESCAPES.get(code[1], code[1]), text)
    text = re.sub(r"\n[ \t]*", " ", raw)
    return text[1:-1].replace("''", "'") if text.startswith("'") else text


def _unity(text, fields):
    """Texts of the components themselves, and those an instance of a Prefab changed (propertyPath and value)."""
    names = "|".join(map(re.escape, fields))
    pattern = re.compile(rf"^([ \t]*(?:- )?)(?:({names}): ?|propertyPath: ({names})\n[ \t]*value: ?)", re.M)
    line, last = 1, 0
    for hit in pattern.finditer(text):
        line += text.count("\n", last, hit.start())
        last = hit.start()
        raw = QUOTED.match(text, hit.end())
        if raw is None:  # a plain text goes on in the lines that are indented further than its key
            raw = re.compile(rf"[^\n]*(?:\n(?:[ \t]{{{len(hit[1]) + 1},}}[^\n]*|(?=\n)))*").match(text, hit.end())
        name = hit[2] or hit[3]
        yield name, name, line + (hit[3] is not None), _scalar(raw[0])


def texts(raw, name, place):
    """``(field, where, line, text)`` of everything in a file that can be shown."""
    suffix = Path(name).suffix.lower()
    kind = place.get("kind") or ("json" if suffix == ".json" else "unity" if suffix in UNITY else "code" if suffix in LANGUAGES else "text")
    if kind == "json":
        yield from _json(json.loads(raw.decode("utf-8-sig")), place.get("fields"))
        return
    text = raw.decode("utf-8-sig", "replace").replace("\r\n", "\n")
    if kind == "unity":
        yield from _unity(text, place.get("fields", UNITY_FIELDS))
    elif kind == "code":
        for line, piece in Source(text, suffix).strings:
            yield None, None, line, re.sub(r"\\u([0-9A-Fa-f]{4})", lambda code: chr(int(code[1], 16)), piece)
    else:
        for line, piece in enumerate(text.split("\n"), 1):
            yield None, None, line, piece


def _inspect(root, name, place, names):
    raw = (root / name).read_bytes()
    if b"\0" in raw[:4096]:
        return 0, [], "It is stored in binary form"
    count, found = 0, []
    try:
        for field, where, line, text in texts(raw, name, place):
            count += 1
            for old, start in names.find(text):
                shown = text[max(0, start - AROUND):start + len(old) + AROUND]
                found.append(dict(old=old, new=names.renamed.get(old), place=place["id"], file=name, line=line, where=where, field=field, text=" ".join(shown.split())))
    except (ValueError, RecursionError) as error:
        return count, found, f"{type(error).__name__}: {str(error)[:200]}"
    return count, found, None


def check(config, *, output=None):
    document, root = _configuration(config)
    names = Names(document.get("renamed", {}), document.get("banned", ()))
    out = new_output(output, [root]) if output else None
    files, problems, places, unread, accepted = project_files(root), [], [], [], 0
    with ThreadPoolExecutor(4) as pool:
        for place in document["places"]:
            mine = [name for name in files if fits(name, place["files"]) and not fits(name, place.get("exclude", ()))]
            if not mine:
                fail("RENAME_CHECK_CONFIG", place["id"], "No file fits this place; a check that looks at nothing must not pass")
            total = 0
            for name, (count, found, reason) in zip(mine, pool.map(lambda name: _inspect(root, name, place, names), mine)):
                total += count
                if reason:
                    unread.append(dict(file=name, reason=reason))
                for row in found:
                    if any(row["old"] in rule["names"] and fits(name, rule["files"]) and (not rule.get("fields") or row["field"] in rule["fields"]) for rule in document.get("accepted", ())):
                        accepted += 1
                    else:
                        problems.append(row)
            places.append(dict(id=place["id"], files=len(mine), texts=total))
    result = dict(status="partial" if problems or unread else "ok", outcome="issues" if problems else "incomplete" if unread else "clean", root=str(root), names=len(names.renamed) + len(document.get("banned", ())),
                  places=places, problemCount=len(problems), byName=dict(Counter(row["old"] for row in problems).most_common(50)), accepted=accepted, notRead=unread, problems=problems[:SHOWN])
    if len(problems) > SHOWN:
        result["more"] = len(problems) - SHOWN
    if out:
        write_json(out / "rename-check.json", dict(result, contract=CONTRACT, problems=problems))
        result["report"] = str(out / "rename-check.json")
    return result
