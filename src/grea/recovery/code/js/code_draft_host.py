"""Host surface of a source: what the generated code expects from outside itself.

Undeclared source identifiers resolve on the source global object at run time.
The language library provides some of them; every other name is something a
host must register before the code can run (an engine namespace, a platform
API, an SDK). This module only counts references, grouped by the member path
they are used through. It resolves nothing and proves nothing about behaviour.
"""
from bisect import bisect_right

# Names installed by the generated support file (code_draft_globals and code_draft_library).
LANGUAGE_GLOBALS = frozenset('''
globalThis window self global undefined NaN Infinity Object Function Symbol Array String Number Boolean Math JSON Date RegExp
Promise Map Set WeakMap WeakSet ArrayBuffer DataView Int8Array Uint8Array Uint8ClampedArray Int16Array Uint16Array Int32Array
Uint32Array Float32Array Float64Array Error TypeError RangeError ReferenceError SyntaxError EvalError URIError Reflect console
parseInt parseFloat isNaN isFinite encodeURIComponent encodeURI decodeURIComponent decodeURI setTimeout setInterval clearTimeout
clearInterval queueMicrotask arguments
'''.split())
GLOBAL_OBJECT_ALIASES = frozenset(('globalThis', 'window', 'self', 'global'))
KINDS = ('read', 'call', 'new', 'write', 'typeof')
MEMBER_LIMIT = 2000


def surface(references, excluded_ranges=()):
    """Aggregate ``[byteOffset, path, kind]`` rows outside the excluded byte ranges."""
    starts = [r['sourceBytes']['start'] for r in excluded_ranges]
    ends = [r['sourceBytes']['end'] for r in excluded_ranges]
    names, skipped = {}, 0
    for row in references or []:
        if (not isinstance(row, list) or len(row) != 3 or type(row[0]) is not int
                or not isinstance(row[1], str) or row[2] not in KINDS):
            raise ValueError('Invalid host reference row')
        offset, path, kind = row
        index = bisect_right(starts, offset) - 1
        if index >= 0 and offset < ends[index]:
            skipped += 1
            continue
        root = path.split('.', 1)[0]
        if root in GLOBAL_OBJECT_ALIASES and '.' in path:
            # A member of the global object is the global of that name.
            path = path.split('.', 1)[1]
            root = path.split('.', 1)[0]
        entry = names.setdefault(root, dict(name=root, references=0, kinds={}, members={}))
        entry['references'] += 1
        entry['kinds'][kind] = entry['kinds'].get(kind, 0) + 1
        member = entry['members'].setdefault(path, dict(path=path, references=0, kinds={}))
        member['references'] += 1
        member['kinds'][kind] = member['kinds'].get(kind, 0) + 1
    rows = []
    for entry in names.values():
        members = sorted(entry['members'].values(), key=lambda m: (-m['references'], m['path']))
        rows.append(dict(name=entry['name'], languageLibrary=entry['name'] in LANGUAGE_GLOBALS, references=entry['references'],
                         kinds=dict(sorted(entry['kinds'].items())), distinctPaths=len(members),
                         members=[dict(m, kinds=dict(sorted(m['kinds'].items()))) for m in members[:MEMBER_LIMIT]]))
    rows.sort(key=lambda r: (r['languageLibrary'], -r['references'], r['name']))
    required = [r for r in rows if not r['languageLibrary']]
    return dict(
        schemaVersion=1,
        totals=dict(references=sum(r['references'] for r in rows), names=len(rows), excludedReferences=skipped,
                    hostNames=len(required), hostReferences=sum(r['references'] for r in required),
                    hostPaths=sum(r['distinctPaths'] for r in required),
                    languageLibraryNames=len(rows) - len(required),
                    languageLibraryReferences=sum(r['references'] for r in rows if r['languageLibrary'])),
        globals=rows,
        boundary='Static reference counts by member path (up to four segments). A host name is anything the support file does not '
                 'install; computed members, aliases stored in variables and calls through returned values are not followed.')


def summary(full, limit=40):
    """The part of the surface that belongs in the draft report; the full table has its own file."""
    return dict(schemaVersion=full['schemaVersion'], totals=full['totals'], boundary=full['boundary'],
                hostGlobals=[dict(name=r['name'], references=r['references'], kinds=r['kinds'], distinctPaths=r['distinctPaths'],
                                  topMembers=[dict(path=m['path'], references=m['references']) for m in r['members'][:8]])
                             for r in full['globals'] if not r['languageLibrary']][:limit])
