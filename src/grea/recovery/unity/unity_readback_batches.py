"""Read a saved Unity readback one owner at a time.

A large project's combined readback does not fit the decoder, and decoding it whole takes many times its size in
memory. Its arrays are written one row per record, so a first pass over the mapped file records where each row lies and
whose node or component it describes; a batch then decodes only the rows of one source Prefab or source scene.
"""
import mmap
import re
from collections import defaultdict

from grea.recovery.io import load

from .unity_aggregate_readback import MAX_ROW, SEPARATOR, fields, parse_field, require

MAX_MAPPED = 8 * 1024**3
# Rows of one node, and rows of one component. Every other field is small and is decoded whole.
NODE_ROWS = ('nodes', 'nativeInitialNodes')
COMPONENT_ROWS = ('components', 'sceneComponents', 'labels', 'viewReferences')
OWNER_ROWS = ('sourcePrefabs', 'sourceScenes')
SOURCE_ID = re.compile(rb'^            "sourceId": ("(?:[^"\\]|\\.)*")', re.M)
ROWS_IN_AN_OWNER = 4096


class Readback:
    """The small fields of a readback and the positions of its rows."""

    def __init__(self, path):
        self._stream = path.open('rb')
        try:
            size = path.stat().st_size
            require(0 < size <= MAX_MAPPED, 'Native readback exceeds 8 GiB')
            self._data = mmap.mmap(self._stream.fileno(), 0, access=mmap.ACCESS_READ)
            self.bytes = size
            bounds = fields(self._data)
            self._rows = {name: self._index(*bounds[name]) for name in (*NODE_ROWS, *COMPONENT_ROWS, *OWNER_ROWS) if name in bounds}
            self.light = {name: parse_field(self._data, *span) for name, span in bounds.items() if name not in self._rows}
            self.light.update((name, []) for name in self._rows)
        except BaseException:
            self.close()
            raise

    def close(self):
        if getattr(self, '_data', None) is not None:
            self._data.close()
            self._data = None
        self._stream.close()

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.close()

    def _index(self, start, end):
        data = self._data
        if data[start:end] == b'[]':
            return {}
        require(data[start:start + 10] == b'[\n        ' and data[end - 6:end] == b'\n    ]', 'Invalid array boundary')
        cursor, found = start + 10, defaultdict(list)
        spans = [separator.span() for separator in SEPARATOR.finditer(data, cursor, end - 6)] + [(end - 6, end)]
        for stop, following in spans:
            match = SOURCE_ID.search(data, cursor, stop)
            require(match is not None, 'A saved row names no source object')
            found[load(match[1])].append((cursor, stop))
            cursor = following
        return dict(found)

    def rows(self, name, ids):
        """The saved rows of these source objects, in the given order; several rows of one object stay several."""
        index, result = self._rows.get(name, {}), []
        for source_id in ids:
            for start, stop in index.get(source_id, ()):
                require(stop - start <= MAX_ROW * 8, 'Saved row exceeds its size budget')
                result.append(load(self._data[start:stop], max_nodes=8_000_000))
        return result

    def ids(self, name):
        return self._rows.get(name, {}).keys()

    def header(self, name, source_id, keys):
        """Selected scalar fields of one owner row, without decoding its nodes and components."""
        spans = self._rows.get(name, {}).get(source_id, ())
        if len(spans) != 1:
            return {}
        start, stop = spans[0]
        found = {}
        for key in keys:
            match = re.compile(rb'^            "' + key.encode() + rb'": ("(?:[^"\\]|\\.)*"|[-0-9.eE+]+|true|false|null)', re.M).search(self._data, start, stop)
            if match:
                found[key] = load(match[1])
        return found


def owners(instruction):
    """Every planned owner of nodes with its kind: the source Prefabs, then the source scenes."""
    return ([('sourcePrefabs', row) for row in instruction.get('sourcePrefabs') or []]
            + [('sourceScenes', row) for row in instruction.get('sourceScenes') or []])


def batches(instruction, readback):
    """One (plan part, readback part) per owner, then one for the nodes that no saved owner holds.

    Several small owners share a batch. Nothing is left out: each planned node and component is in exactly one batch.
    """
    nodes = {row['sourceId']: row for row in instruction['nodes']}
    components, diagnostics, notes = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in instruction['components']:
        components[row['node']].append(row)
    node_of = {row['sourceId']: row['node'] for row in instruction['components']}
    for row in instruction.get('sourceDiagnostics') or []:
        source_id = row.get('sourceId')
        diagnostics[node_of.get(source_id, source_id)].append(row)
    for row in readback.light.get('diagnostics') or []:
        subject = row.partition(': ')[2].split(' ', 1)[0] if isinstance(row, str) else None
        notes[node_of.get(subject, subject)].append(row)
    instances = defaultdict(list)
    for row in instruction.get('prefabInstances') or []:
        instances[row['owner']].append(row)
    presentation = defaultdict(list)
    summary = readback.light.get('staticPresentationValidation') or {}
    for row in summary.get('components') or []:
        presentation[row.get('sourceId')].append(row)
    taken = set()

    def part(group):
        ids = [node for _, spec in group for node in spec['nodes']]
        own = [row for node in ids for row in components[node]]
        own_ids = [row['sourceId'] for row in own]
        plan = dict(instruction, nodes=[nodes[node] for node in ids if node in nodes], components=own, animations=[],
                    sourceDiagnostics=[row for node in ids for row in diagnostics.pop(node, [])],
                    prefabInstances=[row for _, spec in group for row in instances[spec['sourceId']]],
                    **{kind: [spec for name, spec in group if name == kind] for kind in OWNER_ROWS})
        for key, rows, node_key in (('staticMasks', 'masks', 'node'), ('toggleBinding', 'bindings', 'nodeSourceId')):
            if isinstance(instruction.get(key), dict):
                held = set(ids)
                plan[key] = dict(instruction[key], **{rows: [row for row in instruction[key][rows] if row.get(node_key) in held]})
        saved = dict(readback.light, diagnostics=[row for node in ids for row in notes.pop(node, [])],
                     staticPresentationValidation=dict(summary, components=[row for one in own_ids for row in presentation[one]]))
        saved.update((name, readback.rows(name, ids)) for name in NODE_ROWS)
        saved.update((name, readback.rows(name, own_ids)) for name in COMPONENT_ROWS)
        saved.update((kind, readback.rows(kind, [spec['sourceId'] for spec in plan[kind]])) for kind in OWNER_ROWS)
        # The mask check accounts for every pinned probe file; keep the ones this part's masks name.
        probes = {path for owner in saved['sourcePrefabs'] for mask in owner.get('staticMaskFields') or []
                  for path in ((mask.get('clipProbe') or {}).get(key) for key in ('evidencePath', 'imagePath', 'controlImagePath'))}
        saved['staticMaskReadbackFiles'] = [row for row in readback.light.get('staticMaskReadbackFiles') or [] if row.get('path') in probes]
        return plan, saved

    group, size = [], 0
    for kind, spec in owners(instruction):
        repeated = [node for node in spec['nodes'] if node in taken]
        require(not repeated, 'Two saved owners claim one source node')
        taken.update(spec['nodes'])
        if group and size + len(spec['nodes']) > ROWS_IN_AN_OWNER:
            yield part(group)
            group, size = [], 0
        group.append((kind, spec))
        size += len(spec['nodes'])
    if group:
        yield part(group)
    rest = [row['sourceId'] for row in instruction['nodes'] if row['sourceId'] not in taken]
    if rest:
        yield part([('unsaved', dict(sourceId=None, nodes=rest))])
    # What concerns the project as a whole: no node or component of its own.
    yield (dict(instruction, nodes=[], components=[], animations=[], prefabInstances=[], sourcePrefabs=[], sourceScenes=[],
                sourceDiagnostics=[row for rows in diagnostics.values() for row in rows]),
           dict(readback.light, diagnostics=[row for rows in notes.values() for row in rows],
                staticPresentationValidation=dict(summary, components=[])))
