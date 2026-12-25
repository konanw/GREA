"""What a set of Unity bundles holds, on disk: every asset with the path it will be exported to.

References between bundles can only be written once the path of every asset is known, and there may be millions of them. So all
bundles are surveyed first, and the result is a SQLite file next to the export. One process writes it; the workers that
export read it. It also records which bundles are finished, so an interrupted export goes on where it stopped.

Two bundles may hold a serialized file of the same name, for example an old and a new version. A reference is then followed as
``unity_bundle_set.BundleSet`` does: into the bundle itself, then the same directory, then the first by name.
"""
import json
import sqlite3

from grea.recovery.unity.unity_bundle_set import cab_name

SCHEMA = 1
# What Unity calls a class, and the directory and extension of its export; no extension means that it depends on the content.
# Pictures of several layers are a .json that lists them. The other classes are written as part of something else.
LAYERED = ("Cubemap", "CubemapArray", "Texture2DArray", "Texture3D")
ASSETS = {
    "Texture2D": ("images", ".png"), **{kind: ("images", ".json") for kind in LAYERED}, "Sprite": ("sprites", ".json"), "SpriteAtlas": ("sprites", ".json"),
    "Mesh": ("models", ".glb"), "TerrainData": ("terrains", ".glb"), "AudioClip": ("audio", ""), "VideoClip": ("videos", ""),
    "TextAsset": ("texts", ""), "Font": ("fonts", ""), "Material": ("materials", ".json"), "Shader": ("shaders", ".json"),
    "AnimationClip": ("clips", ".json"), "AnimatorController": ("controllers", ".json"),
    "AnimatorOverrideController": ("controllers", ".json"),
}
SCENE_MARKS = {"RenderSettings", "LightmapSettings", "NavMeshSettings", "OcclusionCullingSettings"}
TABLES = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE bundles(name TEXT PRIMARY KEY, folder TEXT, bytes INT, modified INT, state TEXT, reason TEXT);
CREATE TABLE files(cab TEXT, bundle TEXT, PRIMARY KEY(cab, bundle)) WITHOUT ROWID;
CREATE TABLE objects(cab TEXT, id INT, bundle TEXT, type TEXT, name TEXT, path TEXT, PRIMARY KEY(cab, id, bundle)) WITHOUT ROWID;
CREATE TABLE facts(cab TEXT, id INT, bundle TEXT, value TEXT, PRIMARY KEY(cab, id, bundle)) WITHOUT ROWID;
CREATE TABLE uses(cab TEXT, id INT, bundle TEXT, renderer INT, materials TEXT, bone TEXT, PRIMARY KEY(cab, id, bundle, renderer)) WITHOUT ROWID;
CREATE TABLE rows(bundle TEXT, value TEXT);
CREATE TABLE ledger(bundle TEXT, type TEXT, result TEXT, reason TEXT, count INT);
CREATE TABLE movement(bundle TEXT PRIMARY KEY, value TEXT);
CREATE INDEX rows_of ON rows(bundle);
CREATE INDEX ledger_of ON ledger(bundle);
"""


def pointer_key(file, pointer):
    """``(serialized file, path id)`` a type-tree pointer in ``file`` names, None for an empty one, or ``("", id)`` when the
    file it counts on is not listed."""
    number, path_id = pointer["m_FileID"], pointer["m_PathID"]
    if not path_id:
        return None
    if not 0 <= number <= len(file.externals):
        return "", path_id
    return cab_name(file.externals[number - 1].path if number else file.name), path_id


class Inventory:
    """The survey of one export. Opened for writing by the command, read-only by its workers."""

    def __init__(self, path, *, create=False, write=False):
        if create:
            self._db = sqlite3.connect(path)
            self._db.executescript(TABLES)
            self.set("schema", SCHEMA)
        elif write:
            self._db = sqlite3.connect(path)
        else:
            self._db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        if write or create:
            self._db.execute("PRAGMA synchronous=NORMAL")
        self._near = {}

    def close(self):
        self._db.close()

    def commit(self):
        self._db.commit()

    def set(self, key, value):
        self._db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, json.dumps(value)))
        self._db.commit()

    def get(self, key):
        row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    # --- the survey ---

    def add_bundles(self, rows):
        self._db.executemany("INSERT INTO bundles VALUES(?,?,?,?,'new',NULL)", rows)
        self._db.commit()

    def add_survey(self, bundle, survey):
        """Store one bundle's survey, see ``unity_asset_survey.survey``; replaces an earlier one that was cut short."""
        for table in ("files", "objects", "facts", "uses"):
            self._db.execute(f"DELETE FROM {table} WHERE bundle=?", (bundle,))
        self._db.executemany("INSERT INTO files VALUES(?,?)", [(cab, bundle) for cab in survey["files"]])
        self._db.executemany("INSERT INTO objects VALUES(?,?,?,?,?,?)",
                             [(cab, number, bundle, kind, name, path) for cab, number, kind, name, path in survey["objects"]])
        self._db.executemany("INSERT INTO facts VALUES(?,?,?,?)",
                             [(cab, number, bundle, json.dumps(value)) for cab, number, value in survey["facts"]])
        self._db.executemany("INSERT INTO uses VALUES(?,?,?,?,?,?)",
                             [(cab, number, bundle, renderer, json.dumps(keys), json.dumps(bone)) for cab, number, renderer, keys, bone in survey["uses"]])
        self.state(bundle, "surveyed")

    def state(self, bundle, state, reason=None):
        self._db.execute("UPDATE bundles SET state=?, reason=? WHERE name=?", (state, reason, bundle))

    def bundles(self, *states):
        marks = ",".join("?" * len(states))
        return self._db.execute(f"SELECT name, folder, bytes, modified, state, reason FROM bundles WHERE state IN ({marks}) ORDER BY name", states).fetchall()

    def all_bundles(self):
        return self._db.execute("SELECT name, folder, bytes, modified, state, reason FROM bundles ORDER BY name").fetchall()

    def holders(self):
        """``{serialized file: [bundle, ...]}``, as ``BundleSet`` keeps it."""
        found = {}
        for cab, bundle in self._db.execute("SELECT cab, bundle FROM files ORDER BY cab, bundle"):
            found.setdefault(cab, []).append(bundle)
        return found

    def bundles_with(self, *types):
        marks = ",".join("?" * len(types))
        return {row[0] for row in self._db.execute(f"SELECT DISTINCT bundle FROM objects WHERE type IN ({marks})", types)}

    # --- results ---

    def finish(self, bundle, rows, ledger, state="done", reason=None):
        self._db.execute("DELETE FROM rows WHERE bundle=?", (bundle,))
        self._db.execute("DELETE FROM ledger WHERE bundle=?", (bundle,))
        self._db.executemany("INSERT INTO rows VALUES(?,?)", [(bundle, json.dumps(row, ensure_ascii=False)) for row in rows])
        self._db.executemany("INSERT INTO ledger VALUES(?,?,?,?,?)", [(bundle, *key, count) for key, count in ledger.items()])
        self.state(bundle, state, reason)

    def rows(self):
        for bundle, value in self._db.execute("SELECT bundle, value FROM rows ORDER BY bundle, rowid"):
            yield bundle, json.loads(value)

    def ledger(self, bundle=None):
        if bundle is None:
            return self._db.execute("SELECT type, result, reason, SUM(count) FROM ledger GROUP BY 1,2,3 ORDER BY 1,2,3").fetchall()
        return self._db.execute("SELECT type, result, reason, count FROM ledger WHERE bundle=? ORDER BY 1,2,3", (bundle,)).fetchall()

    def add_movement(self, bundle, value):
        self._db.execute("INSERT OR REPLACE INTO movement VALUES(?,?)", (bundle, json.dumps(value, ensure_ascii=False)))
        self._db.commit()

    def movement(self):
        for bundle, value in self._db.execute("SELECT bundle, value FROM movement ORDER BY bundle"):
            yield bundle, json.loads(value)

    # --- following references ---

    def holder(self, cab, near):
        """The bundle a reference from bundle ``near`` to the serialized file ``cab`` goes to, or None."""
        folder = near.rpartition("/")[0]
        key = cab, near
        if key not in self._near:
            if len(self._near) > 100_000:
                self._near.clear()
            found = [row[0] for row in self._db.execute("SELECT bundle FROM files WHERE cab=?", (cab,))]
            self._near[key] = min(found, key=lambda name: (name != near, name.rpartition("/")[0] != folder, name), default=None)
        return self._near[key]

    def object(self, key, near):
        """``(type, name, path, bundle)`` of an object, or None when it is not in the source or not an asset of its own."""
        bundle = self.holder(key[0], near)
        if bundle is None:
            return None
        row = self._db.execute("SELECT type, name, path FROM objects WHERE cab=? AND id=? AND bundle=?", (*key, bundle)).fetchone()
        return (*row, bundle) if row else None

    def fact(self, key, near):
        bundle = self.holder(key[0], near)
        row = bundle and self._db.execute("SELECT value FROM facts WHERE cab=? AND id=? AND bundle=?", (*key, bundle)).fetchone()
        return json.loads(row[0]) if row else None

    def drawings(self, key):
        """``[(bundle, renderer, [material key or None, ...], bone)]`` of the renderers that draw a mesh; for ``bone`` see ``unity_mesh.stand``."""
        return [(bundle, renderer, [tuple(key) if key else None for key in json.loads(value)], json.loads(bone)) for bundle, renderer, value, bone in
                self._db.execute("SELECT bundle, renderer, materials, bone FROM uses WHERE cab=? AND id=? ORDER BY bundle, renderer", key)]
