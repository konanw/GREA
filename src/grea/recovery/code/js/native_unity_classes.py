"""Index Creator 3.x compiled script classes for a native Unity export.

``sources/creator3-classes.cjs`` reads each System.register module as syntax and lists its imports, exports
and Babel class shapes. This module joins them across the package: a class's base resolves through the
module imports to an engine class (``cc.<Name>``) or to another module's exported class, so every class gets
its root engine base. The Unity plan uses two results in native mode:

- ``classNames``: source script identity (the compressed UUID serialized in prefabs) -> C# type name, the
  receiver of persistent calls;
- ``builtinBases``: script identity -> the built-in component its class extends, whose serialized base fields
  the plan projects onto the native component.

Nothing here executes source code.
"""
import collections
import json
import re
import subprocess
from pathlib import Path

from grea.host.provider_tools import node_executable

SCANNER = Path(__file__).parents[2] / 'sources/creator3-classes.cjs'
ENGINE_MARKERS = {'cclegacy', '_decorator'}
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')


def scan(paths, *, chunk=400):
    """Run the syntax scanner over module files; one row per module, in the order given."""
    rows = []
    paths = [str(Path(p)) for p in paths]
    for start in range(0, len(paths), chunk):
        run = subprocess.run([node_executable(), '--stack-size=60000', str(SCANNER)],
                             input=json.dumps(dict(modules=paths[start:start + chunk])),
                             capture_output=True, text=True, timeout=600)
        if run.returncode != 0:
            raise ValueError('Creator 3.x class scan failed: ' + run.stderr[-2000:])
        rows += [json.loads(line) for line in run.stdout.splitlines() if line.strip()]
    return rows


def engine_setters(module):
    groups = collections.defaultdict(set)
    for item in module['imports'].values():
        groups[item['setter']].add(item['name'])
    return {index for index, names in groups.items() if names & ENGINE_MARKERS}


class ClassIndex:
    """All classes of a package with their resolved bases."""

    def __init__(self, modules):
        self.modules = [m for m in modules if 'error' not in m]
        self.errors = [m for m in modules if 'error' in m]
        self.exports = collections.defaultdict(list)
        names = collections.defaultdict(list)
        for module in self.modules:
            for name, members in (module.get('namespaces') or {}).items():
                names[name].append(members)
        # Exported enums and literal namespaces; a name two modules export stays unresolved.
        self.namespaces = {name: found[0] for name, found in names.items() if len(found) == 1}
        for module in self.modules:
            for cls in module['classes']:
                if cls.get('exportName'):
                    self.exports[cls['exportName']].append((module, cls))

    def imported(self, module, local):
        """Local name -> ('engine', Name) | ('module', (module, class)) | ('module-ambiguous', Name) | None."""
        item = module['imports'].get(local)
        if not item:
            return None
        if item['setter'] in engine_setters(module):
            return 'engine', item['name']
        found = self.exports.get(item['name'], [])
        return ('module', found[0]) if len(found) == 1 else ('module-ambiguous', item['name'])

    def base(self, module, cls):
        if not cls.get('base') or '.' in cls['base']:
            return None
        return self.imported(module, cls['base'])

    def root_base(self, module, cls, depth=0):
        """'cc.<Name>' for an engine root, 'none' for no base, 'unresolved:<name>' otherwise."""
        base = self.base(module, cls)
        if base is None:
            return 'none' if not cls.get('base') else 'unresolved:' + cls['base']
        kind, value = base
        if kind == 'engine':
            return 'cc.' + value
        if kind == 'module' and depth < 32:
            return self.root_base(*value, depth + 1)
        return 'unresolved:' + str(value)

    def script_classes(self):
        """Script identity -> (module, class) for modules that register exactly one class."""
        result = {}
        for module in self.modules:
            if module.get('uuid') and len(module['classes']) == 1:
                result[module['uuid']] = (module, module['classes'][0])
        return result

    def type_name(self, cls):
        name = cls.get('ccclass') or cls.get('exportName')
        if not name or not IDENTIFIER.fullmatch(name):
            return None
        return name[0].upper() + name[1:]

    def dependencies(self, module):
        """Modules whose exports this module imports (engine imports and ambiguous names left out)."""
        if not hasattr(self, '_exporters'):
            self._exporters = collections.defaultdict(list)
            for other in self.modules:
                # A TS namespace registers its export twice (declaration, then value): one exporter.
                for name in dict.fromkeys(export['name'] for export in other['exports']):
                    self._exporters[name].append(other)
        engine = engine_setters(module)
        found = []
        for item in module['imports'].values():
            owners = self._exporters.get(item['name'], []) if item['setter'] not in engine else []
            if len(owners) == 1 and owners[0] is not module and owners[0] not in found:
                found.append(owners[0])
        return found

    def closure(self, roots):
        """Every module reachable from ``roots`` through imports, roots included."""
        seen, pending = [], list(roots)
        while pending:
            module = pending.pop()
            if any(module is m for m in seen):
                continue
            seen.append(module)
            pending.extend(self.dependencies(module))
        return seen

    def plan_options(self):
        """The ``native_controls`` argument of the Unity plan for this package."""
        names, bases = {}, {}
        for script, (module, cls) in sorted(self.script_classes().items()):
            name = self.type_name(cls)
            if name:
                names[script] = name
            root = self.root_base(module, cls)
            if root.startswith('cc.') and root not in ('cc.Component', 'cc.Node'):
                bases[script] = root
        return dict(classNames=names, builtinBases=bases)
