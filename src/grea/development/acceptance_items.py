"""What the single tests of a command said: NUnit and JUnit files, or lines of its own output.

A result is a dict of lists, passed, failed, notRun and busy, with one {id, text} per test. A test that did not run is
never among the passed ones. "busy" is filled by the chain: failed on a machine that was too busy to say why.
"""

from pathlib import Path
import re
import xml.etree.ElementTree as xml

from grea.kernel.errors import fail

TEXT = 400


def empty():
    return dict(passed=[], failed=[], notRun=[], busy=[])


def _row(ident, text=""):
    return dict(id=ident, text=" ".join((text or "").split())[:TEXT])


def _root(path):
    data = path.read_bytes()
    if b"<!DOCTYPE" in data[:4096]:  # No test runner writes one; it could make the parser expand entities without end.
        raise ValueError("a test result has no document type declaration")
    return xml.fromstring(data)


def _nunit(root, found):
    for case in root.iter("test-case"):
        name = case.get("fullname") or case.get("name") or "?"
        if case.get("result") == "Passed":
            found["passed"].append(_row(name))
        elif case.get("result") == "Failed":
            found["failed"].append(_row(name, case.findtext("failure/message")))
        else:  # Skipped and Inconclusive
            found["notRun"].append(_row(name, case.findtext("reason/message") or case.get("result")))


def _junit(root, found):
    for case in root.iter("testcase"):
        name = ".".join(filter(None, (case.get("classname"), case.get("name")))) or "?"
        problem = next((part for part in case if part.tag in ("failure", "error")), None)
        if problem is not None:
            found["failed"].append(_row(name, problem.get("message") or problem.text))
        elif (skipped := case.find("skipped")) is not None:
            found["notRun"].append(_row(name, skipped.get("message") or "skipped"))
        else:
            found["passed"].append(_row(name))


def pattern(text, where):
    try:
        compiled = re.compile(text, re.M)
    except re.error as error:
        fail("ACCEPTANCE_CONFIG", where, f"{text}: {error}")
    if "id" not in compiled.groupindex:
        fail("ACCEPTANCE_CONFIG", where, f"{text}: name the test with a group, for example ^PASS (?P<id>\\S+)")
    return compiled


def lines(settings, said):
    """One failure of a test outweighs any number of passes, whichever came first."""
    found, seen = empty(), {}
    for key in ("failed", "passed"):
        for hit in pattern(settings[key], f"results.{key}").finditer(said):
            if hit["id"] not in seen:
                seen[hit["id"]] = True
                found[key].append(_row(hit["id"], hit.groupdict().get("text")))
    return found


def read(settings, tree, said, since):
    """The result, and why it proves nothing (None when it does). ``since``: a file from before that time is an old one."""
    if "passed" in settings:
        found = lines(settings, said)
    else:
        (kind, place), = settings.items()
        path, found = Path(tree) / place, empty()
        if not path.is_file():
            return found, f"wrote no test result: {place}"
        if path.stat().st_mtime < since:
            return found, f"the test result is from an earlier run: {place}"
        try:
            (_nunit if kind == "nunit" else _junit)(_root(path), found)
        except (xml.ParseError, ValueError) as error:
            return found, f"unreadable test result {place}: {error}"
    return found, None if found["passed"] or found["failed"] else "not a single test ran"
