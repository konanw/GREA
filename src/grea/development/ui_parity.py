"""Check a running Player's UI tree against the source components recorded at conversion.

The input is the node list the play probe returns for `inspect-tree`: every node under a window root with its
components and, for nodes converted from the source engine, each source component (`type`) with the Unity
component made for it (`native`). Conversion gives every source component a native component, so a native that
is gone at runtime, a lost script, a component still played by a static-field carrier, or a script of another
class than the source one is a component error. Enabled-state differences and Images without a sprite are only
reported as warnings: runtime code may change both on purpose.
"""

from collections import Counter

CARRIER_PREFIX = 'StaticFields_'


def audit_tree(nodes, expected=None):
    """`expected` maps a source component type (e.g. a script id) to the Unity class name that must play it."""
    expected = expected or {}
    findings = []

    def add(severity, rule, node, **extra):
        findings.append(dict(severity=severity, rule=rule, path=node.get('p'), **extra))

    sources = 0
    for node in nodes or ():
        components = node.get('c') or []
        if '(missing script)' in components:
            add('error', 'missing-script', node, count=components.count('(missing script)'))
        source = node.get('src') or {}
        bindings = source.get('b') or []
        sources += bool(source)
        carried = {b.get('type') for b in bindings if (b.get('native') or '').startswith(CARRIER_PREFIX)}
        for b in bindings:
            kind, native = b.get('type'), b.get('native')
            if native is None:
                add('error', 'component-lost', node, sourceType=kind)
            elif kind in carried:
                add('error', 'carrier', node, sourceType=kind, native=native)
            elif kind in expected and native != expected[kind]:
                add('error', 'wrong-component', node, sourceType=kind, native=native, expected=expected[kind])
            elif 'nativeEnabled' in b and b['nativeEnabled'] != b.get('enabled'):
                add('warning', 'enabled-differs', node, sourceType=kind, native=native, source=b.get('enabled'))
        stray = [c for c in components if c.split('(')[0].startswith(CARRIER_PREFIX)]
        if stray and not carried:
            add('error', 'carrier', node, native=stray[0])
        if node.get('active') and 's' in node and node['s'] is None and any(b.get('type') == 'cc.Sprite' for b in bindings):
            add('warning', 'empty-sprite', node)
    counts = Counter(f['rule'] for f in findings)
    errors = sum(1 for f in findings if f['severity'] == 'error')
    # A tree without source components has nothing this check compares.
    return dict(status='failed' if errors else 'passed' if sources else 'not_checked', nodes=len(nodes or ()), sourceNodes=sources,
                errors=errors, warnings=len(findings) - errors, rules=dict(sorted(counts.items())), findings=findings)


def run(tree, out, expected=None):
    from grea.kernel.io import load, new_output, read, write_json

    data = load(read(tree))
    nodes = data.get('nodes') if isinstance(data, dict) else data
    if not isinstance(nodes, list):
        raise ValueError('The tree file must be the probe inspect-tree node list or an object with "nodes"')
    mapping = load(read(expected)) if expected else {}
    report = audit_tree(nodes, mapping)
    stage = new_output(out, [tree] + ([expected] if expected else []))
    write_json(stage / 'ui-source-parity.json', report)
    return dict({k: v for k, v in report.items() if k != 'findings'}, report=str(stage / 'ui-source-parity.json'))
