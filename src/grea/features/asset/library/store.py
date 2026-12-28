"""The index of an asset directory, one SQLite file outside of it. The directory itself is only read."""
import json
import os
import posixpath
import re
import sqlite3
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from grea.features.asset.library import files
from grea.features.asset.library.config import Config, folded
from grea.kernel.errors import fail

NAME = "asset-index.sqlite"
VERSION = "1"
ROWS = "assets.jsonl"  # what an export of GREA says about its files
BATCH = 2000
_SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE folders(path TEXT PRIMARY KEY, modified INT) WITHOUT ROWID;
CREATE TABLE assets(id INTEGER PRIMARY KEY, path TEXT UNIQUE, kind TEXT, category TEXT, name TEXT, package TEXT, original TEXT, class TEXT, bytes INT, modified INT,
  width INT, height INT, vertices INT, triangles INT, bones INT, textures INT, clips INT, seconds REAL, problem TEXT);
CREATE TABLE texts(asset INTEGER PRIMARY KEY, text TEXT);
CREATE TABLE headers(asset INTEGER PRIMARY KEY, facts TEXT);
CREATE TABLE clips(asset INT, name TEXT, seconds REAL);
CREATE TABLE links(asset INT, target TEXT, PRIMARY KEY(asset, target)) WITHOUT ROWID;
CREATE VIRTUAL TABLE words USING fts5(text, tokenize='trigram', content='');
"""
_INDEXES = """
CREATE INDEX by_kind ON assets(kind, category);
CREATE INDEX by_category ON assets(category);
CREATE INDEX by_target ON links(target);
CREATE INDEX by_asset ON clips(asset);
"""


def connect(path, write=False):
    if write:
        return sqlite3.connect(path)
    address = str(path).replace("\\", "/").replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    database = sqlite3.connect(f"file:{'' if address.startswith('/') else '/'}{address}?mode=ro", uri=True)
    database.row_factory = sqlite3.Row
    return database


def walk(root):
    """``(relative folder, modified, [(relative file, size, modified), ...])`` of every folder below ``root``; links are not followed."""
    stack = [""]
    while stack:
        folder = stack.pop()
        found, prefix = [], folder + "/" if folder else ""
        with os.scandir(root / folder) as entries:
            for entry in sorted(entries, key=lambda entry: entry.name):
                if entry.is_symlink() or entry.name in (".git", ".DS_Store", "Thumbs.db"):
                    continue
                if entry.is_dir():
                    stack.append(prefix + entry.name)
                elif entry.is_file():
                    state = entry.stat()
                    found.append((prefix + entry.name, state.st_size, state.st_mtime_ns))
        yield folder, (root / folder).stat().st_mtime_ns, found


def _inside(folder, address):
    """The path a file means by ``address``, or None when it leads out of the directory."""
    address = address.replace("\\", "/")  # no exported name holds one, and Windows writes paths with it
    if address.startswith("/") or re.match(r"[A-Za-z][\w+.-]*:", address):
        return None
    path = posixpath.normpath(f"{folder}/{address}" if folder else address)
    return None if path.startswith("../") or path in ("..", ".") else path


class _Exports:
    """The rows of the ``assets.jsonl`` files in the directory, kept on disk: there may be a million of them."""

    def __init__(self, database):
        self._db = database
        database.execute("CREATE TEMP TABLE exported(path TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID")
        self.problems = []

    def add(self, root, name):
        folder = name.rpartition("/")[0]
        try:
            with (root / name).open(encoding="utf-8") as lines:
                for line in lines:
                    row = json.loads(line)
                    path = isinstance(row, dict) and isinstance(row.get("path"), str) and _inside(folder, row["path"])
                    if path:
                        row["uses"] = [use for use in (_inside(folder, use) for use in _strings(row.get("uses"))) if use]
                        self._db.execute("INSERT OR REPLACE INTO exported VALUES(?,?)", (path, json.dumps(row, ensure_ascii=False)))
        except (OSError, ValueError, TypeError) as error:
            self.problems.append(dict(file=name, reason=f"{type(error).__name__}: {str(error)[:200]}"))

    def get(self, path):
        row = self._db.execute("SELECT value FROM exported WHERE path=?", (path,)).fetchone()
        return json.loads(row[0]) if row else {}


def _strings(value):
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _entry(path, size, modified, facts, row, config):
    """``(columns, clips, text that is searched)`` of one asset, from its own header and from what the export says about it."""
    kind = files.CLASSES.get(row.get("type")) or facts["kind"]
    name = row.get("name") if isinstance(row.get("name"), str) and row["name"] else path.rpartition("/")[2].rsplit(".", 1)[0]
    # An export names the clips of an animation file; of a controller it only gives their number.
    clips = [tuple(clip) for clip in facts.get("clips") or ()] or [(clip, None) for clip in _strings(row.get("clips"))]
    package, original = (row.get(key) if isinstance(row.get(key), str) else None for key in ("source", "asset"))
    known = {key: facts.get(key) if facts.get(key) is not None else _number(row.get(key)) for key in ("width", "height", "vertices", "triangles", "bones", "textures", "seconds")}
    if _number(row.get("bones")):  # the .glb of a mesh may leave its skeleton out
        known["bones"] = max(known["bones"] or 0, row["bones"])
    rules = unicodedata.normalize("NFC", "\n".join(filter(None, (path, name, original, package))))
    return dict(path=path, kind=kind, category=config.category(kind, rules), name=name, package=package, original=original, **{"class": row.get("type")}, bytes=size,
                modified=modified, clips=len(clips), problem=facts.get("problem"), **known), clips, folded("\n".join(filter(None, (rules, *(clip[0] for clip in clips)))))


def build(root, target, config, jobs=8):
    """Write the index of ``root`` to ``target``. Files that did not change since the index that is there are not read again."""
    started, partial = time.monotonic(), target.with_name(target.name + ".new")
    partial.unlink(missing_ok=True)
    database = connect(partial, write=True)
    counts = dict(files=0, read=0, reused=0, damaged=0, missingLinks=0)
    try:
        database.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-200000;" + _SCHEMA)
        exports, old = _Exports(database), _old(target, root)
        folders, listed = [], []
        for folder, modified, found in walk(root):
            folders.append((folder, modified))
            listed += found
            if any(name.rpartition("/")[2] == ROWS for name, _, _ in found):
                exports.add(root, f"{folder}/{ROWS}" if folder else ROWS)
        database.executemany("INSERT INTO folders VALUES(?,?)", folders)

        def facts_of(item):
            return files.facts(root / item[0])

        with ThreadPoolExecutor(jobs) as pool:
            for start in range(0, len(listed), BATCH):
                part = listed[start:start + BATCH]
                known = [old and old.execute("SELECT facts FROM assets JOIN headers ON asset=id WHERE path=? AND bytes=? AND modified=?", item).fetchone() for item in part]
                read = iter(list(pool.map(facts_of, [item for item, row in zip(part, known) if not row])))
                for item, row in zip(part, known):
                    counts["reused" if row else "read"] += 1
                    _insert(database, item, json.loads(row[0]) if row else next(read), exports.get(item[0]), config)
        if old:
            old.close()
        database.executescript(_INDEXES)
        counts["files"] = len(listed)
        counts["damaged"] = database.execute("SELECT count(*) FROM assets WHERE problem IS NOT NULL").fetchone()[0]
        counts["missingLinks"] = database.execute("SELECT count(*) FROM links WHERE target NOT IN (SELECT path FROM assets)").fetchone()[0]
        document = dict(version=VERSION, root=str(root), config=config.document, counts=counts, folders=len(folders), unreadableLists=exports.problems, built=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        database.executemany("INSERT INTO meta VALUES(?,?)", [(key, json.dumps(value, ensure_ascii=False)) for key, value in document.items()])
        database.commit()
        database.execute("ANALYZE")
        database.commit()
        database.execute("VACUUM")  # every table in one piece: the first search after a start is ten times as fast
        database.close()
    except BaseException:
        database.close()
        partial.unlink(missing_ok=True)
        raise
    os.replace(partial, target)
    return dict(counts, seconds=round(time.monotonic() - started, 1), unreadableLists=exports.problems)


def _old(target, root):
    """The index that is replaced, when it is one of the same directory by the same program."""
    if not target.is_file():
        return None
    try:
        old = connect(target)
        found = dict(old.execute("SELECT key, value FROM meta WHERE key IN ('version', 'root')"))
        if (json.loads(found["version"]), json.loads(found["root"])) == (VERSION, str(root)):
            return old
        old.close()
    except (sqlite3.Error, KeyError, ValueError):
        pass
    return None


def _insert(database, item, facts, row, config):
    path, size, modified = item
    entry, clips, text = _entry(path, size, modified, facts, row, config)
    number = database.execute(f"INSERT INTO assets({','.join(entry)}) VALUES({','.join('?' * len(entry))})", list(entry.values())).lastrowid
    database.execute("INSERT INTO words(rowid, text) VALUES(?,?)", (number, text))
    database.execute("INSERT INTO texts VALUES(?,?)", (number, text))
    database.execute("INSERT INTO headers VALUES(?,?)", (number, json.dumps(facts, ensure_ascii=False)))
    database.executemany("INSERT INTO clips VALUES(?,?,?)", [(number, *clip[:2]) for clip in clips])
    folder = path.rpartition("/")[0]
    targets = {target for target in (_inside(folder, use) for use in facts.get("uses") or ()) if target} | set(row.get("uses") or ())
    database.executemany("INSERT INTO links VALUES(?,?)", [(number, target) for target in sorted(targets - {path})])


class Index:
    """An index that was built, opened for reading."""

    def __init__(self, path):
        path = path / NAME if path.is_dir() else path
        if not path.is_file():
            fail("ASSET_INDEX", str(path), "There is no index here; build one with asset index-assets", "blocked")
        self.path = path
        try:
            self.database = connect(path)
            self.meta = {key: json.loads(value) for key, value in self.database.execute("SELECT key, value FROM meta")}
        except (sqlite3.Error, ValueError) as error:
            fail("ASSET_INDEX", str(path), f"This is no index of asset index-assets: {error}", "blocked")
        if self.meta.get("version") != VERSION:
            fail("ASSET_INDEX", str(path), "The index was built by another version; build it again", "blocked")
        self.root, self.config = Path(self.meta["root"]), Config(self.meta["config"])
        if not self.root.is_dir():
            fail("ASSET_ROOT", str(self.root), "The indexed directory is not there; is its drive connected?", "blocked")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.database.close()

    def rows(self, sql, values=()):
        return self.database.execute(sql, values).fetchall()

    def asset(self, name):
        """The row of an asset by its number or its path."""
        name = str(name)
        query = "SELECT * FROM assets JOIN texts ON asset=id WHERE "
        found = self.rows(query + "path=?", (name,)) or (self.rows(query + "id=?", (int(name),)) if name.isdecimal() else [])
        if not found:
            fail("ASSET_UNKNOWN", name, "The index has no asset with this number or path", "blocked")
        return found[0]

    def file(self, path):
        """The file of an asset, which has to lie in the directory."""
        file = self.root / path
        if not file.resolve().is_relative_to(self.root.resolve()) or not file.is_file():
            fail("ASSET_MISSING", path, "The file is no longer there; build the index again", "blocked")
        return file

    def freshness(self, rows=(), seconds=0.25):
        """Whether the directory still is what was indexed, as far as that can be told in ``seconds``.

        A folder gets a new time when a file in it is added, removed or renamed; that a file was changed in place only shows on the file, so
        the files that are handed out are looked at too."""
        changed, limit, seen = [], time.monotonic() + seconds, 0
        for row in rows:
            try:
                state = (self.root / row["path"]).stat()
                same = (state.st_size, state.st_mtime_ns) == (row["bytes"], row["modified"])
            except OSError:
                same = False
            if not same:
                changed.append(row["path"])
        total = self.meta["folders"]
        for folder, modified in self.database.execute("SELECT path, modified FROM folders"):
            if time.monotonic() > limit:
                break
            seen += 1
            try:
                same = (self.root / folder).stat().st_mtime_ns == modified
            except OSError:
                same = False
            if not same:
                changed.append(folder or ".")
        state = "stale" if changed else "current" if seen == total else "partlyChecked"
        return dict(state=state, built=self.meta["built"], checkedFolders=seen, folders=total, changed=changed[:20],
                    **(dict(note="The directory changed after it was indexed; run asset index-assets again.") if changed else {}))

    def compare(self):
        """Every difference between the directory and the index."""
        known = {row["path"]: (row["bytes"], row["modified"]) for row in self.database.execute("SELECT path, bytes, modified FROM assets")}
        added, changed = [], []
        for _, _, found in walk(self.root):
            for path, size, modified in found:
                before = known.pop(path, None)
                if before is None:
                    added.append(path)
                elif before != (size, modified):
                    changed.append(path)
        return dict(added=added, changed=changed, removed=sorted(known))
