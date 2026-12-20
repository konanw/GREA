"""Seed copies, SQLite snapshots and progression assertions."""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3
import stat

from grea.kernel.io import write_json


MISSING = object()
FILTER = r'\[([^\[\]=]+)=("(?:[^"\\]|\\.)*"|[^\[\]"]+)\]'
PATH_PART = re.compile(rf"(?:^|\.)([^.\[\]]+)|{FILTER}")


def parse_path(path):
    parts = []
    end = 0
    for match in PATH_PART.finditer(path):
        if match.start() != end:
            break
        field, key, literal = match.groups()
        if field is not None:
            parts.append(field)
        else:
            try:
                value = decode_json(literal)
            except json.JSONDecodeError:
                if literal.startswith('"'):
                    raise ValueError(f"Invalid quoted filter in ledger path {path!r}") from None
                value = literal
            parts.append((key, value))
        end = match.end()
    if end != len(path) or not parts:
        raise ValueError(f"Invalid ledger path {path!r}")
    return parts


def _constant(value):
    raise ValueError(f"Invalid JSON constant {value!r}")


def decode_json(raw):
    return json.loads(raw, parse_constant=_constant)


def same(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(value, right[key]) for key, value in left.items())
    return left == right


def _value(value, parts):
    for part in parts:
        if isinstance(part, tuple) and isinstance(value, list):
            key, expected = part
            matches = [item for item in value if isinstance(item, dict) and same(item.get(key, MISSING), expected)]
            if len(matches) > 1:
                raise ValueError(f"Multiple items match [{key}={expected!r}]")
            value = matches[0] if matches else MISSING
        elif isinstance(part, str) and isinstance(value, dict):
            value = value.get(part, MISSING)
        elif isinstance(part, str) and isinstance(value, list) and part.isascii() and part.isdecimal():
            index = int(part)
            value = value[index] if index < len(value) else MISSING
        else:
            return MISSING
    return value


def _account_value(accounts, parts):
    if isinstance(parts[0], tuple):
        return _value(accounts, parts)
    if len(accounts) > 1:
        raise ValueError("Multiple snapshot rows require a leading [Key=Value] selector")
    return _value(accounts[0], parts) if accounts else MISSING


def has_role(accounts, path):
    parts = parse_path(path)
    return any(value is not MISSING and bool(value) for value in (_value(row, parts) for row in accounts))


def copy_seed(seed, data, gateway):
    if seed is None:
        data.mkdir()
        return
    if not seed.is_dir() or seed.is_symlink() or data.is_relative_to(seed):
        raise ValueError(f"Expected a separate saved data directory: {seed}")
    gateway_in_seed = gateway.relative_to("server-data") if gateway.is_relative_to("server-data") else None

    def ignore(directory, names):
        ignored = []
        for name in names:
            path = Path(directory) / name
            if (name.endswith(".lock") or name in {"gateway.jsonl", "requests.jsonl"}
                    or path.relative_to(seed) == gateway_in_seed):
                ignored.append(name)
                continue
            mode = path.lstat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise ValueError(f"Seed contains a non-regular entry: {path}")
        return ignored

    shutil.copytree(seed, data, ignore=ignore)


def saved(run, name, config):
    """The save a game without a server keeps in the Player's home, which is the case's data folder."""
    path = run / "server-data" / config["file"]
    accounts = []
    if path.exists():
        if not path.resolve().is_relative_to(run) or not path.is_file():
            raise ValueError("Expected a save file inside the run directory")
        text = path.read_text(encoding="utf-8")
        if config.get("format") == "grea-save":  # FileSaveStore of com.grea.framework: version, checksum, text.
            head, _, text = text.partition("\n")
            if head != "grea-save:1":
                raise ValueError(f"Not a grea-save:1 file: {config['file']}")
            text = text.partition("\n")[2]
        accounts.append(decode_json(text))
    write_json(run / f"{name}.json", accounts)
    return accounts


def snapshot(run, name, config):
    database = run / config["sqlite"]
    accounts = []
    if database.exists():
        if not database.resolve().is_relative_to(run) or not database.is_file():
            raise ValueError("Expected SQLite file inside the run directory")
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)) as connection:
            for row in connection.execute(config["query"]):
                for value in row:
                    if not isinstance(value, (str, bytes)):
                        continue
                    try:
                        document = decode_json(value)
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(document, dict) and config["jsonColumnKey"] in document:
                        accounts.append(document[config["jsonColumnKey"]])
                        break
    write_json(run / f"{name}.json", accounts)
    return accounts


def responses(gateway, expectations):
    results, sends = Counter(), Counter()
    expected_pairs = {(row["cmd"], row["ret"]) for row in expectations}
    expected_commands = {cmd for cmd, _ in expected_pairs}
    if expectations and gateway.is_file():
        with gateway.open(encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    event = decode_json(line)
                except ValueError as error:
                    raise ValueError(f"Invalid gateway JSON at line {number}: {error}") from error
                if not isinstance(event, dict):
                    raise ValueError(f"Expected a gateway event object at line {number}")
                cmd, ret = event.get("cmd"), event.get("ret")
                if type(cmd) is not int or cmd not in expected_commands:
                    continue
                if event.get("event") == "result" and type(ret) is int and (cmd, ret) in expected_pairs:
                    results[cmd, ret] += 1
                if event.get("event") == "send":
                    sends[cmd] += 1
    matched = Counter()
    for (cmd, _), count in results.items():
        matched[cmd] += count
    checks = []
    for expected in expectations:
        cmd, ret = expected["cmd"], expected["ret"]
        count = results[cmd, ret]
        checks.append({
            **expected, "resultCount": count, "sendCount": sends[cmd],
            "passed": count >= 1 and count == expected.get("count", count) and sends[cmd] >= matched[cmd],
        })
    return checks


def ledger(before, after, assertions, *, unchanged=False):
    if unchanged and not assertions:
        return [{"path": "$", "check": "unchanged", "passed": same(before, after)}]
    checks = []
    for assertion in assertions:
        path = assertion["path"]
        check = "unchanged" if unchanged else ("delta" if "delta" in assertion else "equals")
        row = {"path": path, "check": check, "passed": False}
        if not unchanged:
            row["expected"] = assertion[check]
        try:
            parts = parse_path(path)
            previous, current = (_account_value(accounts, parts) for accounts in (before, after))
            for name, value in (("before", previous), ("after", current)):
                if value is MISSING:
                    row[f"{name}Missing"] = True
                    if "missingAs" in assertion:
                        row[name] = assertion["missingAs"]
                else:
                    row[name] = value
            if check == "equals":
                row["passed"] = same(row.get("after", MISSING), row["expected"])
            elif check == "unchanged":
                row["passed"] = "before" in row and "after" in row and same(row["before"], row["after"])
            elif all(type(row.get(name)) in (int, float) for name in ("before", "after")):
                row["delta"] = row["after"] - row["before"]
                row["passed"] = same(row["delta"], row["expected"])
            else:
                row["diagnostic"] = "Delta requires numeric values in both snapshots"
        except ValueError as error:
            row["diagnostic"] = str(error)
        checks.append(row)
    return checks
