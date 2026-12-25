"""Export everything in a set of Unity bundles to common formats, and account for every file and every object.

It runs in steps, and each finished bundle is noted in the inventory (``unity_inventory``), so a run that is cut off is resumed:

1. every bundle is surveyed: what it holds and where that will be written;
2. every bundle is exported on its own, in worker processes. A decoder that ends its process costs that one bundle, and one large source
   never has more than a few bundles in memory;
3. clips get their movement: ``unity_animation`` writes them with their skeletons and meshes;
4. the report adds everything up.

Every object of a bundle gets one result: ``exported`` to a file of its own, ``inside`` a prefab or scene, ``read`` for its facts only,
``skipped`` with a short reason, or ``failed`` with what went wrong.
"""
import json
import re
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from pathlib import Path

from grea.recovery.unity.unity_asset_survey import scene_name, survey
from grea.recovery.unity.unity_asset_writers import WRITERS, Skip, write_document
from grea.recovery.unity.unity_bundle_set import cab_name, load_members, new_environment, quiet
from grea.recovery.unity.unity_inventory import SCENE_MARKS, Inventory, pointer_key
from grea.recovery.unity.unity_node_document import NO_FIELDS, Nodes, script_head
from grea.recovery.unity.unity_object_tree import Tree

STATE = "export-state.sqlite"
EXPORTED, INSIDE, READ, SKIPPED, FAILED = "exported", "inside", "read", "skipped", "failed"
# Read for what they say about other objects, not worth a file of their own.
FACTS = {"AssetBundle": "assetPaths", "MonoScript": "className", "PreloadData": "loadOrder", "Avatar": "skeleton", "AssetBundleManifest": "assetPaths"}
# UnityPy keeps memory it once used; a worker is replaced now and then, so that it stays bounded.
BUNDLES_PER_WORKER = 200


def reason(error):
    return f"{type(error).__name__}: {str(error)[:200]}"


def kind_of_reason(text):
    """A reason without its numbers, so that the same trouble in many objects adds up to one line of the report."""
    return re.sub(r"-?\d+(\.\d+)?", "#", text)


class Job:
    """One bundle being exported: what its writers need, and what they report."""

    def __init__(self, inventory, bundle, folder, path, output, root):
        self.inventory, self.bundle, self.folder, self.path, self.output, self._root = inventory, bundle, folder, path, output, root
        self.environment = new_environment()
        self.rows, self.ledger, self.missing, self.problems = [], Counter(), Counter(), []
        self._loaded, self._files, self._nodes, self._asset_paths = {bundle}, {}, {}, {}

    def key(self, reader):
        return cab_name(reader.assets_file.name), reader.path_id

    def tree(self, file):
        return Tree(self.inventory, self.bundle, file, self._nodes.get(file.name))

    def found(self, tree, *more):
        """The index fields of what a finished tree referred to; also adds up what it could not follow."""
        self.missing.update(tree.missing)
        if tree.cut:
            self.problems.append(dict(type="list", name="", reason=f"{tree.cut} lists were cut to their first entries"))
        return dict(uses=sorted(tree.uses | set(more)), **({"missing": sum(tree.missing.values())} if tree.missing else {}))

    def script(self, file, pointer):
        """The class name of a script, or None when it is not known."""
        key = pointer and pointer_key(file, pointer)
        fact = key and self.inventory.fact(key, self.bundle)
        return fact["name"] if fact else None

    def open(self, file, pointer):
        """The object a pointer in ``file`` leads to, or None. Its bundle is loaded into the same environment, where UnityPy finds it too."""
        key = pointer and pointer_key(file, pointer)
        if not key:
            return None
        if key[0] not in self._files:
            holder = self.inventory.holder(key[0], self.bundle)
            if holder is None or holder in self._loaded:
                return None
            self._loaded.add(holder)
            self._add(load_members(self.environment, self._root / holder))
        found = self._files.get(key[0])
        return found and found.objects.get(key[1])

    def _add(self, files):
        for file in files:
            self._files.setdefault(cab_name(file.name), file)

    def problem(self, kind, what, name, text):
        self.problems.append(dict(type=kind, name=name, reason=text, part=what))

    def row(self, key, kind, name, path, **facts):
        asset = self._asset_paths.get(key)
        row = dict(type=kind, path=path, name=name, source=self.bundle, **({"asset": asset} if asset else {}))
        self.rows.append(dict(row, **{field: value for field, value in facts.items() if value not in (None, [], "")}))

    # --- running ---

    def run(self):
        files = load_members(self.environment, self.path)
        self._add(files)
        for file in files:
            self._read_asset_paths(file)
        for file in files:
            self._file(file)

    def _read_asset_paths(self, file):
        """Where each asset was in the project it was built from, if the bundle says so."""
        for reader in file.objects.values():
            if reader.type.name == "AssetBundle":
                try:
                    entries = reader.read_typetree()["m_Container"]
                except Exception:  # noqa: BLE001 - the ledger has it as failed below
                    continue
                for path, entry in entries:
                    key = pointer_key(file, entry["asset"])
                    if key:
                        self._asset_paths.setdefault(key, path)

    def _file(self, file):
        cab, results = cab_name(file.name), {}

        def done(number, kind, why):
            results[number] = (kind, FAILED, why) if why else (kind, INSIDE, "")

        nodes = None
        if any(reader.type.name == "GameObject" for reader in file.objects.values()):
            try:
                nodes = Nodes(file)
                self._nodes[file.name] = nodes.references()
                for number, why in nodes.bad.items():
                    done(number, file.objects[number].type.name, why)
            except Exception as error:  # noqa: BLE001 - the assets of the file are still exported
                nodes = None
                for number, reader in file.objects.items():
                    if reader.type.name in ("GameObject", "Transform", "RectTransform"):
                        done(number, reader.type.name, "node tree: " + reason(error))
        scene = any(reader.type.name in SCENE_MARKS for reader in file.objects.values())
        if nodes and scene:
            self._scene(file, cab, nodes, done)
        elif nodes:
            for top in nodes.tops:
                self._prefab(file, cab, nodes, top, done)
        elif scene:
            self._scene(file, cab, None, done)
        for number, reader in file.objects.items():
            if number not in results:
                results[number] = self._object(cab, number, reader)
        for kind, result, why in results.values():
            self.ledger[kind, result, kind_of_reason(why) if result == FAILED else why] += 1

    def _document(self, key, kind, name, path, build, done):
        """Write one prefab or scene. Its objects count as inside only when the file was really written."""
        seen = []
        try:
            facts = build(lambda *row: seen.append(row))
        except Exception as error:  # noqa: BLE001 - one prefab that cannot be written; the others follow
            why = f"{kind.lower()}: {reason(error)}"
            self.problems.append(dict(type=kind, name=name, reason=reason(error)))
            seen = [(number, class_name, own or why) for number, class_name, own in seen]
        else:
            self.row(key, kind, name, path, **facts)
        for row in seen:
            done(*row)

    def _prefab(self, file, cab, nodes, top, done):
        found = self.inventory.object((cab, top), self.bundle)
        name = nodes.objects.get(top, {}).get("m_Name", "")
        path = found[2] if found and found[0] == "Prefab" else f"prefabs/{self.folder}/unlisted {top}.json"

        def build(note):
            tree, count = self.tree(file), Counter()
            node = nodes.document(top, tree, lambda pointer: self.script(file, pointer), lambda *row: (note(*row), count.update([row[1]])))
            write_document(self, path, dict(kind="prefab", name=name, source=self.bundle, root=node))
            return dict(nodes=count["GameObject"], **self.found(tree))

        self._document((cab, top), "Prefab", name, path, build, done)

    def _scene(self, file, cab, nodes, done):
        found = self.inventory.object((cab, 0), self.bundle)
        name = scene_name(file.name)
        path = found[2] if found else f"scenes/{self.folder}/unlisted.json"

        def build(note):
            tree, count = self.tree(file), Counter()

            def tell(*row):
                note(*row)
                count.update([row[1]])

            settings = {}
            for number, reader in file.objects.items():
                if reader.type.name in SCENE_MARKS:
                    settings[reader.type.name] = tree.fields(reader.read_typetree())
                    note(number, reader.type.name, None)
            roots = [nodes.document(top, tree, lambda pointer: self.script(file, pointer), tell) for top in nodes.tops] if nodes else []
            write_document(self, path, dict(kind="scene", name=name, source=self.bundle, settings=settings, roots=roots))
            return dict(nodes=count["GameObject"], **self.found(tree))

        self._document((cab, 0), "Scene", name, path, build, done)

    def _object(self, cab, number, reader):
        kind = reader.type.name
        if kind in FACTS:
            try:
                reader.read_typetree()
            except Exception as error:  # noqa: BLE001
                return kind, FAILED, reason(error)
            return kind, READ, FACTS[kind]
        writer = WRITERS.get(kind)
        if writer is None:
            return kind, SKIPPED, "notExported"
        found = self.inventory.object((cab, number), self.bundle)
        if kind == "MonoBehaviour":
            head = script_head(reader)
            if head is None:
                return kind, FAILED, "it cannot be read"
            if head["m_GameObject"]["m_PathID"]:
                return kind, FAILED, "its object is not in the file"
            try:
                reader.read_typetree()
            except ValueError:
                return kind, FAILED, NO_FIELDS
        if found is None or not found[2]:
            return kind, FAILED, "it was not seen when the bundle was surveyed"
        try:
            facts = writer(self, reader, found[2])
        except Skip as skip:
            return kind, SKIPPED, str(skip)
        except Exception as error:  # noqa: BLE001 - one damaged object; everything else is still exported
            self.problems.append(dict(type=kind, name=found[1], reason=reason(error)))
            return kind, FAILED, reason(error)
        self.row((cab, number), kind, found[1], found[2], **facts)
        return kind, EXPORTED, ""


# --- worker processes ---

_worker = {}


def _start(state, output, root):
    _worker.update(state=Path(state), output=Path(output), root=Path(root), inventory=None)


def _survey(task):
    name, folder = task
    try:
        with quiet():
            return name, survey(_worker["root"] / name, folder), None
    except Exception as error:  # noqa: BLE001 - the file is listed with the reason
        return name, None, reason(error)


def _export(task):
    name, folder = task
    if _worker["inventory"] is None:
        _worker["inventory"] = Inventory(_worker["state"])
    job = Job(_worker["inventory"], name, folder, _worker["root"] / name, _worker["output"], _worker["root"])
    try:
        with quiet():
            job.run()
    except Exception as error:  # noqa: BLE001
        return name, None, reason(error)
    return name, dict(rows=job.rows, ledger=dict(job.ledger), missing=dict(job.missing), problems=job.problems), None


def each(function, tasks, workers, arguments):
    """``function(task)`` for every task in worker processes, in any order, a few at a time.

    A native decoder can end its process, and the pool with it. The tasks that were running then are repeated one by one, each in a process of
    its own, so the one that did it is found: it gives ``(name, None, reason)``."""
    context, waiting = get_context("spawn"), deque(tasks)

    def pool(count):
        return ProcessPoolExecutor(count, mp_context=context, initializer=_start, initargs=arguments, max_tasks_per_child=BUNDLES_PER_WORKER)

    while waiting:
        running, suspects = {}, []
        try:
            with pool(workers) as executor:
                while waiting or running:
                    while waiting and len(running) < workers * 2:
                        running[executor.submit(function, waiting[0])] = waiting[0]
                        waiting.popleft()
                    for future in wait(running, return_when=FIRST_COMPLETED).done:
                        result = future.result()
                        del running[future]
                        yield result
        except BrokenProcessPool:
            suspects = list(running.values())
        for task in suspects:
            try:
                with pool(1) as executor:
                    yield executor.submit(function, task).result()
            except BrokenProcessPool:
                yield task[0], None, "the decoder ended the process while reading this bundle"


def run(inventory, state, output, root, workers, progress=lambda *_: None):
    """Steps 1 and 2 for every bundle that is not finished."""
    arguments = str(state), str(output), str(root)
    tasks = [(name, folder) for name, folder, *_ in inventory.bundles("new")]
    for i, (name, found, why) in enumerate(each(_survey, tasks, workers, arguments), 1):
        if found is None:
            inventory.finish(name, [], {}, "unreadable", why)
        else:
            inventory.add_survey(name, found)
        if i % 50 == 0:
            inventory.commit()
        progress("survey", i, len(tasks))
    inventory.commit()
    tasks = [(name, folder) for name, folder, *_ in inventory.bundles("surveyed")]
    for i, (name, found, why) in enumerate(each(_export, tasks, workers, arguments), 1):
        if found is None:
            inventory.finish(name, [], {}, "failed", why)
        else:
            inventory.finish(name, found["rows"], found["ledger"], "done", json.dumps(dict(missing=found["missing"], problems=found["problems"]), ensure_ascii=False))
        inventory.commit()
        progress("export", i, len(tasks))
