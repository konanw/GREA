"""Hand the source engine's built-in components over to the Unity components a GREA export placed beside them.

An exported prefab keeps every source component as a binding on its node's RecoveredSourceNode: the source type,
the authored values (a [SerializeReference] entry), the backing Unity component (`native`) and the source enabled
flag. While the source runtime hosts the game it reads those bindings at run time: it registers the click, check
and edit handlers itself, drives enabled states and scales scale-transition buttons. This step writes that
information into the Unity components, so the project behaves the same without the host:

- events: source handlers become persistent calls on Button.m_OnClick, Toggle.onValueChanged, Slider and
  InputField events, targeting the typed component that replaced the source script. A handler without custom data
  is a Void call, one with custom data a String call carrying it.
- enabled: each backing Unity component's m_Enabled follows the source enabled flag.
- arrays: serialized component/node arrays and object snapshots move into compatible native fields, with source
  identities resolved to local Unity references and instance overrides written to the destination array properties.
- press feedback: scale-transition buttons get the framework ButtonPressFeedback with the source zoom scale and
  duration (from the normalized source components when given, else the source engine defaults 1.2 and 0.1 s).
- nested instances: when an outer prefab overrides the bindings of a node inside a nested prefab instance, the
  resulting calls and enabled flags become instance modifications of the nested Unity component; a receiver
  inside a nested instance is referenced through its stripped placeholder, added when missing. Buttons whose
  scale transition the outer prefab switches without the nested feedback matching are reported.

Each handler is checked against the project's C#: the method must exist on the target class or a base class,
return void and take no argument (Void call) or one string (String call). Calls are written either way; the
report lists every handler that does not fit yet, every event that could not be resolved (target outside the
file, deeper nesting, unknown component) and every source event with no Unity counterpart.
Run on a copy first: files change in place unless dry_run is set.
"""
import collections
import hashlib
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import native_arrays

HEADER = re.compile(r'^--- !u!(\d+) &(-?\d+)( stripped)?\s*$')
FILE_ID = re.compile(r'\{fileID: (-?\d+)')
GUID = re.compile(r'guid: ([0-9a-f]{32})')
KEY = re.compile(r'^([^\s:\'"#\-][^\s:]*):(?: (.*))?$')
NODE_CLASS = 'RecoveredSourceNode'
FEEDBACK_CLASS = 'Grea.UI.UGUI.ButtonPressFeedback'
FEEDBACK_IDENTIFIER = 'Grea.UI.UGUI::Grea.UI.UGUI.ButtonPressFeedback'
SCALE_TRANSITION = 3
DEFAULT_ZOOM, DEFAULT_DURATION = 1.2, 0.1
ASSET_SUFFIXES = ('.prefab', '.unity')
SKIP_DIRS = {'Library', 'Temp', 'Logs', 'obj', '.git'}

# Source event list -> Unity event field, by the backing component's class.
EVENT_FIELDS = {
    'v_clickEvents': {'UnityEngine.UI.Button': 'm_OnClick'},
    'v_checkEvents': {'UnityEngine.UI.Toggle': 'onValueChanged'},
    'v_slideEvents': {'UnityEngine.UI.Slider': 'm_OnValueChanged'},
    'v_textChanged': {'UnityEngine.UI.InputField': 'm_OnValueChanged', 'TMPro.TMP_InputField': 'm_OnValueChanged'},
    'v_editingDidEnded': {'UnityEngine.UI.InputField': 'm_OnDidEndEdit', 'TMPro.TMP_InputField': 'm_OnEndEdit'},
    'v_editingReturn': {'UnityEngine.UI.InputField': 'm_OnSubmit', 'TMPro.TMP_InputField': 'm_OnSubmit'},
    'v_editingDidBegan': {},
}
EVENT_AUTHORED = {f'CreatorAuthored/{n}Values' for n in ('Button', 'Toggle', 'Slider', 'EditBox', 'ToggleContainer')}


# ---------------------------------------------------------------- Unity YAML

class Doc:
    __slots__ = ('cls', 'id', 'stripped', 'header', 'lines')

    def __init__(self, cls, file_id, stripped, header, lines):
        self.cls, self.id, self.stripped, self.header, self.lines = cls, file_id, stripped, header, lines

    def field(self, name):
        prefix = f'  {name}:'
        for line in self.lines:
            if line.startswith(prefix) and (len(line) == len(prefix) or line[len(prefix)] == ' '):
                return line[len(prefix):].strip()
        return None

    def set_field(self, name, value):
        prefix = f'  {name}:'
        for index, line in enumerate(self.lines):
            if line.startswith(prefix) and (len(line) == len(prefix) or line[len(prefix)] == ' '):
                self.lines[index] = f'{prefix} {value}'
                return True
        return False

    def identifier(self):
        value = self.field('m_EditorClassIdentifier') or ''
        assembly, _, full = value.partition('::')
        return (assembly, full) if full else ('', value)


def split_documents(text):
    lines = text.split('\n')
    head, docs, current = [], [], None
    for line in lines:
        m = HEADER.match(line)
        if m:
            current = Doc(int(m.group(1)), int(m.group(2)), bool(m.group(3)), line, [])
            docs.append(current)
        elif current is None:
            head.append(line)
        else:
            current.lines.append(line)
    return head, docs


def join_documents(head, docs):
    out = list(head)
    for doc in docs:
        out.append(doc.header)
        out.extend(doc.lines)
    return '\n'.join(out)


def _indent(line):
    return len(line) - len(line.lstrip(' '))


def _scalar(raw):
    raw = raw.strip()
    if raw in ('[]', '{}'):
        return [] if raw == '[]' else {}
    if len(raw) >= 2 and raw[0] == raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        try:
            return json.loads(raw)
        except ValueError:
            return raw[1:-1]
    return raw


def _mapping(lines, i, indent):
    out, last = {}, None
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        ind = _indent(line)
        if ind < indent or (ind == indent and line[ind:].startswith('- ')):
            break
        if ind > indent:  # continuation of a wrapped scalar
            if last is not None and isinstance(out.get(last), str):
                out[last] = out[last] + ' ' + line.strip()
            i += 1
            continue
        m = KEY.match(line[ind:])
        if not m:
            i += 1
            continue
        key, rest = m.group(1), m.group(2)
        i += 1
        last = None
        if rest is not None:
            out[key] = _scalar(rest)
            last = key
            continue
        nxt = next((j for j in range(i, len(lines)) if lines[j].strip()), None)
        if nxt is not None and _indent(lines[nxt]) == indent and lines[nxt][indent:].startswith('- '):
            out[key], i = _sequence(lines, nxt, indent)
        elif nxt is not None and _indent(lines[nxt]) > indent:
            deeper = _indent(lines[nxt])
            if lines[nxt][deeper:].startswith('- '):
                out[key], i = _sequence(lines, nxt, deeper)
            else:
                out[key], i = _mapping(lines, nxt, deeper)
        else:
            out[key] = ''
    return out, i


def _sequence(lines, i, indent):
    out = []
    while i < len(lines) and _indent(lines[i]) == indent and lines[i][indent:].startswith('- '):
        body = lines[i][indent + 2:]
        if KEY.match(body):
            sub = [' ' * (indent + 2) + body]
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or _indent(lines[j]) > indent):
                sub.append(lines[j])
                j += 1
            item, _ = _mapping(sub, 0, indent + 2)
            out.append(item)
            i = j
        else:
            out.append(_scalar(body))
            i += 1
    return out, i


def parse_block(lines, indent):
    """Block YAML subset Unity writes (mappings, sequences, flow values kept as text) starting at `indent`."""
    start = next((j for j in range(len(lines)) if lines[j].strip()), None)
    if start is None:
        return {}
    if lines[start][indent:].startswith('- '):
        return _sequence(lines, start, indent)[0]
    return _mapping(lines, start, indent)[0]


def _file_id(value):
    m = FILE_ID.search(value or '')
    return int(m.group(1)) if m else 0


def _bindings(doc):
    """Read each binding and its optional field records from RecoveredSourceNode.components."""
    out, current, inside, authored = [], None, False, False
    field_lines = None
    for line in doc.lines:
        if line == '  components:' or line == '  components: []':
            inside = True
            continue
        if not inside:
            continue
        if line.startswith('  - id:'):
            current = dict(id=_scalar(line[7:]), type='', rid=None, native=0, enabled=None)
            out.append(current)
            authored = False
            field_lines = None
            continue
        if not line.startswith('    ') and not line.startswith('  - '):
            break
        if current is None:
            continue
        if line == '    fields:':
            field_lines = []
            current['fieldLines'] = field_lines
            continue
        if field_lines is not None:
            if line.startswith(('    - ', '      ')):
                field_lines.append(line)
                continue
            field_lines = None
        if line.startswith('    ') and not line.startswith('     '):
            key, _, value = line[4:].partition(':')
            value = value.strip()
            authored = key == 'authored'
            if key == 'type':
                current['type'] = value
            elif key == 'native':
                current['native'] = _file_id(value)
            elif key == 'enabled':
                current['enabled'] = value == '1'
        elif authored and line.startswith('      rid: '):
            current['rid'] = line[11:].strip()
            authored = False
    for row in out:
        if 'fieldLines' in row:
            fields = parse_block(row.pop('fieldLines'), 4)
            if isinstance(fields, list) and all(isinstance(field, dict) for field in fields):
                row['fields'] = fields
    return out


def _references(doc):
    """RefIds of a MonoBehaviour: rid -> (class, data lines)."""
    out, rid, cls, data, mode = {}, None, None, None, None
    inside = False
    for line in doc.lines:
        if line == '    RefIds:':
            inside = True
            continue
        if not inside:
            continue
        if line.startswith('    - rid: '):
            rid, cls, data, mode = line[11:].strip(), None, [], None
            out[rid] = (cls, data)
            continue
        if rid is None:
            continue
        if not line.startswith('      ') and line.strip():
            break
        if line.startswith('      type: '):
            m = re.search(r'class: ([^,}]+)', line)
            cls = m.group(1).strip() if m else ''
            out[rid] = (cls, data)
        elif line == '      data:':
            mode = 'data'
        elif mode == 'data':
            data.append(line)
    return out


def _event_block(doc, field):
    """Index range [start, end) of the m_Calls value lines of a UnityEvent field, or None."""
    lines = doc.lines
    for index, line in enumerate(lines):
        if line == f'  {field}:':
            calls = index + 2
            if (calls < len(lines) and lines[index + 1] == '    m_PersistentCalls:'
                    and lines[calls].startswith('      m_Calls:')):
                end = calls + 1
                while end < len(lines) and lines[end].startswith('      ') and (lines[end].startswith('      - ')
                                                                              or lines[end].startswith('        ')):
                    end += 1
                return calls, end
            return None
    return None


def _call_lines(target, type_name, method, argument):
    mode = 1 if argument is None else 5
    text = '' if argument is None else _yaml_string(argument)
    return [f'      - m_Target: {{fileID: {target}}}',
            f'        m_TargetAssemblyTypeName: {type_name}',
            f'        m_MethodName: {method}',
            f'        m_Mode: {mode}',
            '        m_Arguments:',
            '          m_ObjectArgument: {fileID: 0}',
            '          m_ObjectArgumentAssemblyTypeName: UnityEngine.Object, UnityEngine',
            '          m_IntArgument: 0',
            '          m_FloatArgument: 0',
            f'          m_StringArgument: {text}',
            '          m_BoolArgument: 0',
            '        m_CallState: 2']


def _yaml_string(value):
    if value == '':
        return ''
    plain = re.fullmatch(r'[A-Za-z0-9_.\-/][A-Za-z0-9_.\-/ ]*', value) and not value.endswith(' ')
    if plain and value.lower() not in ('true', 'false', 'null', 'yes', 'no', 'on', 'off', '~'):
        return value
    return json.dumps(value, ensure_ascii=False)


def _number(value):
    text = repr(float(value))
    return text[:-2] if text.endswith('.0') else text


# ---------------------------------------------------------------- C# index

DECLARATION = re.compile(r'\b(?:class|struct)\s+([A-Za-z_]\w*)(?:\s*<[^>{]*>)?\s*(?::\s*([^{\n]+))?')
NAMESPACE = re.compile(r'^\s*namespace\s+([\w.]+)', re.M)
METHOD = re.compile(r'^\s*(?:\[[^\]]*\]\s*)*((?:(?:public|private|protected|internal|static|virtual|override|async|new|'
                    r'sealed|unsafe|extern|abstract|partial)\s+)*)([\w.<>\[\],?]+(?:\s*<[^>]*>)?)\s+([A-Za-z_]\w*)\s*'
                    r'\(([^)]*)\)\s*(?:\{|=>|where\b|$)')
NOT_TYPES = {'return', 'new', 'else', 'if', 'while', 'for', 'foreach', 'switch', 'using', 'lock', 'await', 'throw', 'case'}


def code_index(roots, serialized_types=None):
    """(namespace, class) -> {'bases': [names], 'methods': {name: [(return, [param types])]}} from C# sources."""
    index = collections.defaultdict(lambda: dict(bases=set(), methods=collections.defaultdict(list)))
    for root in roots:
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                if name.endswith('.cs'):
                    _index_file(Path(folder, name), index, serialized_types)
    return index


def _index_file(path, index, serialized_types):
    try:
        text = path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError):
        return
    if serialized_types is not None:
        native_arrays.index_script(text, serialized_types)
        meta = path.with_suffix('.cs.meta')
        try:
            match = re.search(r'^guid: ([0-9a-f]{32})$', meta.read_text(encoding='utf-8-sig'), re.M)
        except (OSError, UnicodeDecodeError):
            match = None
        namespace = NAMESPACE.search(text)
        owner = f'{namespace[1]}.{path.stem}' if namespace else path.stem
        if match and owner in serialized_types:
            serialized_types[owner].setdefault('guids', set()).add(match[1])
    namespaces = [(m.start(), m.group(1)) for m in NAMESPACE.finditer(text)]
    classes = [(m.start(), m.group(1), m.group(2)) for m in DECLARATION.finditer(text)]
    for _, name, bases in classes:
        ns = _last_before(namespaces, _, '')
        entry = index[(ns, name)]
        for base in (bases or '').split(','):
            base = base.strip().split('<')[0].split('.')[-1].strip()
            if base:
                entry['bases'].add(base)
    offset = 0
    for line in text.split('\n'):
        m = METHOD.match(line)
        if m and m.group(2) not in NOT_TYPES and m.group(3) not in NOT_TYPES:
            owner = _last_before([(p, n) for p, n, _ in classes], offset, None)
            if owner:
                ns = _last_before(namespaces, offset, '')
                params = [p.strip() for p in _split_params(m.group(4))]
                types = [_param_type(p) for p in params if p]
                index[(ns, owner)]['methods'][m.group(3)].append((m.group(2).strip(), types))
        offset += len(line) + 1


def _last_before(items, offset, default):
    found = default
    for position, value in items:
        if position <= offset:
            found = value
        else:
            break
    return found


def _split_params(text):
    depth, part, out = 0, '', []
    for ch in text:
        if ch in '<([':
            depth += 1
        elif ch in '>)]':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(part)
            part = ''
        else:
            part += ch
    if part.strip():
        out.append(part)
    return out


def _param_type(param):
    param = param.split('=')[0].strip()
    words = [w for w in param.split() if w not in ('this', 'ref', 'out', 'in', 'params')]
    return words[0] if len(words) >= 2 else (words[0] if words else '')


def check_method(index, namespace, name, method, argument):
    """(status, method, signature, argument) for a handler on (namespace, name) or a base class.

    status is 'ok' (a void method taking nothing or one string), 'signature' (found, not callable as a persistent
    call yet) or 'missing'. The source engine passes custom data as an extra argument that handlers may ignore, so a
    handler with data but no parameter is called without it, and one with a string parameter but no data gets ''.
    """
    seen, queue, candidates = set(), [(namespace, name)], []
    while queue:
        key = queue.pop(0)
        if key in seen:
            continue
        seen.add(key)
        entry = index.get(key)
        if entry is None:
            matches = [k for k in index if k[1] == key[1]]
            if len(matches) != 1:
                continue
            entry = index[matches[0]]
        for found, overloads in entry['methods'].items():
            if found == method or found.lower() == method.lower():
                candidates += [(found, r, p) for r, p in overloads]
        queue += [(key[0], b) for b in sorted(entry['bases'])]
    if not candidates:
        return 'missing', method, None, argument
    ordered = sorted(candidates, key=lambda c: c[0] != method)
    for found, ret, params in ordered:
        params = [p.replace('System.String', 'string') for p in params]
        if ret == 'void' and params == []:
            return 'ok', found, f'void {found}()', None
        if ret == 'void' and params == ['string']:
            return 'ok', found, f'void {found}(string)', argument if argument is not None else ''
    found, ret, params = ordered[0]
    return 'signature', found, f'{ret} {found}({", ".join(params)})', argument


# ---------------------------------------------------------------- per file

def _feedback_id(file_key, binding_id, taken):
    digest = int.from_bytes(hashlib.sha256(f'{file_key}|{binding_id}|press-feedback'.encode()).digest()[:8], 'big')
    value = digest & 0x3FFFFFFFFFFFFFFF or 1
    while value in taken:
        value += 1
    return value


def _source_nodes(docs):
    return {_file_id(doc.field('m_GameObject')): (doc, _bindings(doc))
            for doc in docs if doc.cls == 114 and not doc.stripped and doc.identifier()[1].endswith(NODE_CLASS)}


def migrate_file(path, rel, index, buttons, feedback_guid, sync_enabled=True, dry_run=False, serialized_types=None):
    text = Path(path).read_text(encoding='utf-8')
    if NODE_CLASS not in text and '--- !u!1001 &' not in text:
        return dict(path=rel, changed=False)
    head, docs = split_documents(text)
    by_id = {d.id: d for d in docs}
    report = collections.defaultdict(list)
    counts = collections.Counter()
    nodes = _source_nodes(docs)
    instances = [d for d in docs if d.cls == 1001 and not d.stripped]
    if not nodes and not instances:
        return dict(path=rel, changed=False)
    changed = False
    arrays = _NativeArrays(rel, serialized_types or {}, nodes, instances, docs, by_id, counts, report)
    for go, (node, bindings) in nodes.items():
        refs = _references(node)
        for binding in bindings:
            native = by_id.get(binding['native'])
            if native is not None and not native.stripped:
                changed |= arrays.apply(binding, native)
            # enabled
            if sync_enabled and native is not None and not native.stripped and binding['enabled'] is not None:
                current = native.field('m_Enabled')
                wanted = '1' if binding['enabled'] else '0'
                if current is not None and current != wanted:
                    counts['enabledChanged'] += 1
                    report['enabled'].append((native.identifier()[1] or str(native.cls), current, wanted))
                    native.set_field('m_Enabled', wanted)
                    changed = True
            if binding['rid'] not in refs:
                continue
            cls, data = refs[binding['rid']]
            if cls not in EVENT_AUTHORED:
                continue
            values = parse_block(data, 8)
            if cls == 'CreatorAuthored/ButtonValues' and native is not None:
                changed |= _feedback(rel, go, binding, values, native, by_id, docs, buttons, feedback_guid, counts, report)
            for source_field, by_class in EVENT_FIELDS.items():
                events = values.get(source_field)
                if not isinstance(events, list) or not events:
                    continue
                counts['sourceEvents'] += len(events)
                if native is None or native.stripped:
                    counts['unresolvedEvents'] += len(events)
                    report['unresolved'].append(dict(path=rel, binding=binding['id'], field=source_field,
                                                     reason='no-backing-component', count=len(events)))
                    continue
                target_field = by_class.get(native.identifier()[1])
                block = _event_block(native, target_field) if target_field else None
                if block is None:
                    counts['unmappedEvents'] += len(events)
                    report['unmapped'].append(dict(path=rel, binding=binding['id'], field=source_field,
                                                   native=native.identifier()[1], count=len(events)))
                    continue
                calls = []
                for event in events:
                    call = _resolve(event, nodes, by_id, index, rel, binding, source_field, counts, report)
                    if call:
                        calls += _call_lines(*call)
                start, end = block
                new = ['      m_Calls:'] + calls if calls else ['      m_Calls: []']
                if native.lines[start:end] != new:
                    native.lines[start:end] = new
                    changed = True
    for instance in instances:
        changed |= _instance_overrides(rel, instance, docs, by_id, nodes, index, sync_enabled, counts, report, arrays)
    if changed and not dry_run:
        Path(path).write_text(join_documents(head, docs), encoding='utf-8', newline="\n")
    return dict(path=rel, changed=changed, counts=dict(counts), report={k: v for k, v in report.items()})


def _resolve(event, nodes, by_id, index, rel, binding, source_field, counts, report):
    if not isinstance(event, dict):
        return None
    handler = (event.get('handler') or '').strip()
    component = (event.get('component') or '').strip()
    data = event.get('data')
    data = data if isinstance(data, str) else ''
    target = event.get('target') if isinstance(event.get('target'), dict) else {}
    go = _file_id(target.get('native'))
    where = dict(path=rel, binding=binding['id'], field=source_field, handler=handler, component=component)
    if not handler:
        counts['emptyHandlers'] += 1
        return None
    target_go = by_id.get(go)
    if go == 0 or target_go is None or target_go.stripped or go not in nodes:
        counts['unresolvedEvents'] += 1
        report['unresolved'].append(dict(where, reason='target-node-outside-file' if go == 0 or target_go is None
                                         or target_go.stripped else 'target-node-without-bindings',
                                         objectId=target.get('objectId', '')))
        return None
    _, bindings = nodes[go]
    match = [b for b in bindings if b['type'] == component]
    if not match:
        match = [b for b in bindings if by_id.get(b['native']) is not None
                 and by_id[b['native']].identifier()[1].split('.')[-1] == component]
    if len(match) != 1:
        counts['unresolvedEvents'] += 1
        report['unresolved'].append(dict(where, reason='component-not-on-target' if not match else 'component-ambiguous'))
        return None
    receiver = by_id.get(match[0]['native'])
    if receiver is None or receiver.stripped:
        counts['unresolvedEvents'] += 1
        report['unresolved'].append(dict(where, reason='component-without-unity-script'))
        return None
    return _call(receiver, receiver.id, handler, data, index, counts, report, where)


def _call(receiver, reference, handler, data, index, counts, report, where):
    """Persistent call to `handler` on the component `receiver` (referenced as `reference` from the edited file)."""
    assembly, full = receiver.identifier()
    if not assembly or not full:
        counts['unresolvedEvents'] += 1
        report['unresolved'].append(dict(where, reason='component-identity-unknown'))
        return None
    namespace, _, name = full.rpartition('.')
    argument = data if data != '' else None
    status, method, signature, argument = check_method(index, namespace, name, handler, argument) \
        if index is not None else ('unchecked', handler, None, argument)
    counts['calls'] += 1
    counts[f'calls:{status}'] += 1
    if method != handler:
        counts['renamedHandlers'] += 1
    report['handlers'].append(dict(type=full, handler=handler, method=method, status=status, signature=signature,
                                   source='data' if data != '' else 'none',
                                   argument='string' if argument is not None else 'none'))
    return reference, f'{full}, {assembly}', method, argument


def _feedback(rel, go, binding, values, native, by_id, docs, buttons, feedback_guid, counts, report):
    if native.identifier()[1] != 'UnityEngine.UI.Button' or native.stripped:
        return False
    try:
        transition = int(str(values.get('v_transition', '0')).strip() or 0) if values.get('has_transition') == '1' else None
    except ValueError:
        transition = None
    source = buttons.get(binding['id'], {})
    if transition is None:
        transition = source.get('transition')
    if transition != SCALE_TRANSITION:
        return False
    counts['scaleButtons'] += 1
    if not feedback_guid:
        report['unresolved'].append(dict(path=rel, binding=binding['id'], reason='press-feedback-script-not-in-project'))
        return False
    target = values.get('v_target') if values.get('has_target') == '1' else None
    visual_go = _file_id(target.get('native')) if isinstance(target, dict) else 0
    visual_go = visual_go or go
    visual_doc = by_id.get(visual_go)
    if visual_doc is None or visual_doc.stripped:
        counts['feedbackUnresolved'] += 1
        report['unresolved'].append(dict(path=rel, binding=binding['id'], reason='press-target-outside-file'))
        return False
    components = [_file_id(l) for l in visual_doc.lines if l.startswith('  - component:')]
    if not components:
        counts['feedbackUnresolved'] += 1
        report['unresolved'].append(dict(path=rel, binding=binding['id'], reason='press-target-without-transform'))
        return False
    zoom = float(source.get('zoomScale', DEFAULT_ZOOM))
    duration = float(source.get('duration', DEFAULT_DURATION))
    if zoom <= 0:
        counts['feedbackUnresolved'] += 1
        report['unresolved'].append(dict(path=rel, binding=binding['id'], reason='non-positive-zoom-scale'))
        return False
    button_go = by_id.get(go)
    fields = dict(button=f'{{fileID: {native.id}}}', visual=f'{{fileID: {components[0]}}}',
                  pressedScale=_number(zoom), duration=_number(duration))
    existing = [by_id.get(_file_id(l)) for l in button_go.lines if l.startswith('  - component:')]
    existing = [d for d in existing if d is not None and d.cls == 114 and (GUID.search(d.field('m_Script') or '') or [None, None])[1] == feedback_guid]
    if existing:
        doc = existing[0]
        before = list(doc.lines)
        for key, value in fields.items():
            if not doc.set_field(key, value):
                doc.lines.append(f'  {key}: {value}')
        counts['feedbackKept'] += 1
        return doc.lines != before
    file_id = _feedback_id(rel, binding['id'], set(by_id))
    doc = Doc(114, file_id, False, f'--- !u!114 &{file_id}', [
        'MonoBehaviour:', '  m_ObjectHideFlags: 0', '  m_CorrespondingSourceObject: {fileID: 0}',
        '  m_PrefabInstance: {fileID: 0}', '  m_PrefabAsset: {fileID: 0}', f'  m_GameObject: {{fileID: {go}}}',
        '  m_Enabled: 1', '  m_EditorHideFlags: 0', f'  m_Script: {{fileID: 11500000, guid: {feedback_guid}, type: 3}}',
        '  m_Name: ', f'  m_EditorClassIdentifier: {FEEDBACK_IDENTIFIER}'] + [f'  {k}: {v}' for k, v in fields.items()])
    position = docs.index(button_go) + 1
    if position == len(docs) and button_go.lines and button_go.lines[-1] == '':
        button_go.lines.pop()
        doc.lines.append('')
    docs.insert(position, doc)
    by_id[file_id] = doc
    last = max(i for i, l in enumerate(button_go.lines) if l.startswith('  - component:'))
    button_go.lines.insert(last + 1, f'  - component: {{fileID: {file_id}}}')
    counts['feedbackAdded'] += 1
    return True


# ---------------------------------------------------------------- nested prefab instances
# An outer prefab can override the bindings of a node inside a nested prefab instance (its own components and their
# authored values, events included). The backing Unity components then live in the nested prefab, so the outer file
# carries the result as instance modifications: persistent calls on the nested Button, m_Enabled on the nested
# component. A receiver inside a nested instance is referenced through its stripped placeholder, whose fileID Unity
# derives as (instance fileID XOR source fileID) & 0x7FFFFFFFFFFFFFFF.

_ASSETS = {}            # guid -> absolute asset path, set per process
_PARSED = {}            # path -> {fileID: Doc}
STRIP_MASK = 0x7FFFFFFFFFFFFFFF
MOD_TARGET = re.compile(r'^    - target: \{fileID: (-?\d+), guid: (\w+), type: \d+\}$')


def _asset_docs(guid):
    path = _ASSETS.get(guid)
    if path is None:
        return None
    if path not in _PARSED:
        try:
            _PARSED[path] = {d.id: d for d in split_documents(Path(path).read_text(encoding='utf-8'))[1]}
        except (OSError, UnicodeDecodeError):
            _PARSED[path] = None
    return _PARSED[path]


def _modifications(instance):
    """(start, end, entry) of each m_Modifications entry; entry has target, guid, path, value, ref."""
    lines, out = instance.lines, []
    try:
        start = lines.index('    m_Modifications:')
    except ValueError:
        return out
    i = start + 1
    while i < len(lines):
        m = MOD_TARGET.match(lines[i])
        if not m:
            break
        j, entry = i + 1, dict(target=int(m.group(1)), guid=m.group(2), path='', value='', ref='')
        key = None
        while j < len(lines) and lines[j].startswith('      '):
            line = lines[j]
            if line.startswith('      propertyPath: '):
                path = _scalar(line[20:])
                key, entry['path'] = 'path', path if isinstance(path, str) else ''
            elif line.startswith('      value:'):
                key, entry['value'] = 'value', line[12:].lstrip(' ')
            elif line.startswith('      objectReference: '):
                key, entry['ref'] = 'ref', line[23:]
            elif key == 'value':
                entry['value'] += ' ' + line.strip()
            j += 1
        out.append((i, j, entry))
        i = j
    return out


def _mod_lines(target, guid, path, value='', ref='{fileID: 0}'):
    return [f'    - target: {{fileID: {target}, guid: {guid}, type: 3}}', f'      propertyPath: {path}',
            f'      value: {value}', f'      objectReference: {ref}']


class _NativeArrays:
    def __init__(self, rel, schema, nodes, instances, docs, by_id, counts, report):
        self.rel, self.schema = rel, schema
        self.docs, self.by_id, self.instances = docs, by_id, instances
        self.counts, self.report = counts, report
        self.objects = native_arrays.source_objects(nodes)
        self.nested = {}
        self.owners = collections.defaultdict(list)
        for name, row in schema.items():
            for guid in row.get('guids', ()):
                self.owners[guid].append(name)

    def _owner(self, doc):
        name = doc.identifier()[1].replace('+', '.')
        if name in self.schema:
            return name
        guid = GUID.search(doc.field('m_Script') or '')
        if guid:
            matches = self.owners.get(guid[1], ())
            if len(matches) == 1:
                return matches[0]
        return name

    def _nested(self, instance):
        if instance.id not in self.nested:
            match = GUID.search(instance.field('m_SourcePrefab') or '')
            guid = match[1] if match else None
            docs = _asset_docs(guid) or {}
            self.nested[instance.id] = (guid, docs, native_arrays.source_objects(_source_nodes(docs.values())))
        return self.nested[instance.id]

    def _resolve(self, kind, source_id, field_type, staged, instance=None, prefer_nested=True):
        if source_id in ('', None):
            return '{fileID: 0}'
        if not isinstance(source_id, str):
            raise ValueError('invalid-source-reference')
        key = kind, source_id
        options = [(None, self.by_id, file_id) for file_id in self.objects.get(key, ())]
        if instance is not None and (prefer_nested or not options):
            _, docs, objects = self._nested(instance)
            candidates = [(instance, docs, file_id) for file_id in objects.get(key, ())]
            options = candidates or options
        if not options:
            for child in self.instances:
                if child is instance:
                    continue
                _, docs, objects = self._nested(child)
                options.extend((child, docs, file_id) for file_id in objects.get(key, ()))
        if len(options) != 1:
            raise ValueError(('ambiguous' if options else 'unresolved') + '-source-reference:' + source_id)
        child, docs, file_id = options[0]
        target = docs.get(file_id)
        element = field_type.rsplit('.', 1)[-1]
        if kind == 'node_ref' and target is not None and target.cls == 1:
            if element in ('Transform', 'RectTransform'):
                transforms = [docs.get(_file_id(line)) for line in target.lines if line.startswith('  - component:')]
                transforms = [doc for doc in transforms if doc and
                              (doc.cls == 224 or element == 'Transform' and doc.cls == 4)]
                target = transforms[0] if len(transforms) == 1 else None
            elif element not in ('GameObject', 'Object') or field_type == 'System.Object':
                target = None
        elif kind != 'component_ref' or (target and (target.cls == 1 or element == 'GameObject')):
            target = None
        elif target is not None:
            actual = self._owner(target) or target.lines[0].removesuffix(':')
            if not native_arrays.component_matches(self.schema, actual, field_type,
                                                  'MonoBehaviour' if target.cls == 114 else 'Component'):
                target = None
        if target is None:
            raise ValueError('missing-or-incompatible-native-reference:' + source_id)
        file_id = target.id if child is None else self._stripped(child, target, staged)
        return f'{{fileID: {file_id}}}'

    def _stripped(self, instance, target, staged):
        guid, _, _ = self._nested(instance)
        if target.stripped:
            raise ValueError('reference-in-deeper-nesting')
        reference = f'{{fileID: {target.id}, guid: {guid}, type: 3}}'
        for doc in (*self.by_id.values(), *staged.values()):
            if (doc.stripped and doc.cls == target.cls and doc.field('m_CorrespondingSourceObject') == reference
                    and _file_id(doc.field('m_PrefabInstance')) == instance.id):
                return doc.id
        file_id = (instance.id ^ target.id) & STRIP_MASK
        if not file_id or file_id in self.by_id or file_id in staged:
            raise ValueError('stripped-reference-id-collision')
        lines = [target.lines[0], f'  m_CorrespondingSourceObject: {reference}',
                 f'  m_PrefabInstance: {{fileID: {instance.id}}}', '  m_PrefabAsset: {fileID: 0}']
        if target.cls == 114:
            lines += ['  m_GameObject: {fileID: 0}', f"  m_Enabled: {target.field('m_Enabled') or '1'}",
                      '  m_EditorHideFlags: 0', f"  m_Script: {target.field('m_Script')}", '  m_Name: ',
                      f"  m_EditorClassIdentifier: {target.field('m_EditorClassIdentifier') or ''}"]
        staged[file_id] = Doc(target.cls, file_id, True, f'--- !u!{target.cls} &{file_id} stripped', lines)
        return file_id

    def _commit(self, staged):
        if not staged:
            return
        last = self.docs[-1]
        newline = last.lines and last.lines[-1] == ''
        if newline:
            last.lines.pop()
        self.docs.extend(staged.values())
        self.by_id.update(staged)
        if newline:
            self.docs[-1].lines.append('')
        self.counts['strippedArrayReferencesAdded'] += len(staged)

    def _issue(self, binding, field, reason, instance=None):
        details = dict(path=self.rel, binding=binding['id'], field=field.get('name'), reason=str(reason))
        if instance is not None:
            details['instance'] = instance.id
        self.report['arrayIssues'].append(details)

    def _fields(self, binding, native):
        if not binding.get('fields'):
            return
        owner = self._owner(native)
        for index, field in enumerate(binding.get('fields') or []):
            name, storage = field.get('name'), field.get('storage')
            if field.get('kind') != 'array' or not name or not storage:
                continue
            is_snapshot = field.get('mode') == 'snapshot-json'
            if not is_snapshot and field.get('elementKind') not in ('component_ref', 'node_ref'):
                continue
            target = native_arrays.target_array(self.schema, owner, name, storage)
            if target:
                yield index, field, owner, target

    def _snapshot_slots(self, field, owner):
        storage, name = field['storage'], field['name']
        fields = native_arrays.fields_for(self.schema, owner)
        aliases = [f.name for f in fields.values() if f.type in ('string', 'System.String')
                   and (storage in f.aliases or name in f.aliases)]
        return tuple(dict.fromkeys([storage, *aliases, name]))

    def _snapshot_slot(self, field, owner, native):
        for key in self._snapshot_slots(field, owner):
            block = native_arrays.field_block(native.lines, key)
            if not block:
                continue
            start, end = block
            raw = native.lines[start].partition(':')[2].strip()
            if raw and raw != '[]':
                raw = ' '.join([raw, *(line.strip() for line in native.lines[start + 1:end])])
                return key, raw
        return None, None

    def apply(self, binding, native):
        changed = False
        for _, field, owner, target in self._fields(binding, native):
            candidates = [name for name in (target.name, *target.aliases)
                          if native_arrays.field_block(native.lines, name)]
            # Include the source storage name only when the array declaration owns it.
            if len(candidates) > 1:
                self._issue(binding, field, 'multiple-native-array-slots')
                continue
            name = candidates[0] if candidates else target.name
            block = native_arrays.field_block(native.lines, name)
            key, raw = self._snapshot_slot(field, owner, native) if field.get('mode') == 'snapshot-json' else (None, None)
            if field.get('mode') == 'snapshot-json' and raw is None and block:
                continue  # either already materialized or no authored snapshot to consume
            staged = {}
            try:
                values = native_arrays.array_values(self.schema, owner, target, field, _scalar(raw) if raw else None,
                                                    lambda k, v, t: self._resolve(k, v, t, staged))
            except (ValueError, KeyError, TypeError) as error:
                self._issue(binding, field, error)
                continue
            replacement = native_arrays.yaml_array(name, values)
            if block:
                start, end = block
                current = native.lines[start:end]
                if parse_block(current, 2) == parse_block(replacement, 2):
                    continue
                if current != [f'  {name}: []'] and key != name:
                    self._issue(binding, field, 'native-array-already-populated')
                    continue
            else:
                start = end = len(native.lines) - int(native.lines[-1] == '')
            native.lines[start:end] = replacement
            self._commit(staged)
            self.counts['nativeArraysWritten'] += 1
            changed = True
        return changed

    def overrides(self, instance, binding, native, binding_index, rows, native_rows):
        result = {}
        for field_index, field, owner, target in self._fields(binding, native):
            prefix = f'components.Array.data[{binding_index}].fields.Array.data[{field_index}]'
            field_rows = [e for _, _, e in rows if e['path'].startswith(prefix + '.')]
            is_snapshot = field.get('mode') == 'snapshot-json'
            slots = self._snapshot_slots(field, owner) if is_snapshot else ()
            snapshots = [e for _, _, e in native_rows if e['path'] in slots and _snapshot_modification(e)]
            if not field_rows and not snapshots:
                continue
            staged = {}
            try:
                values = dict(field)
                if is_snapshot:
                    if field_rows or len(snapshots) != 1:
                        raise ValueError('unsupported-snapshot-override')
                    raw = snapshots[0]['value']
                else:
                    values['references'] = _overridden_references(field, field_rows, prefix)
                    raw = None
                array = native_arrays.array_values(self.schema, owner, target, values, _scalar(raw) if raw else None,
                                                   lambda k, v, t: self._resolve(k, v, t, staged, instance,
                                                                               prefer_nested=is_snapshot or v in (field.get('references') or ())))
                changes = _array_modifications(target.name, array)
                paths = {path: (value, ref) for path, value, ref in changes}
                for _, _, entry in native_rows:
                    path = entry['path']
                    base = path.split('.', 1)[0]
                    if base not in (target.name, *target.aliases) or entry in snapshots:
                        continue
                    expected = paths.get(target.name + path[len(base):])
                    if expected is None or (_scalar(expected[0]), expected[1]) != (_scalar(entry['value']), entry['ref']):
                        raise ValueError('native-array-override-already-present')
            except (ValueError, KeyError, TypeError) as error:
                self._issue(binding, field, error, instance)
                continue
            self._commit(staged)
            result[target.name] = changes
            for alias in target.aliases:
                result.setdefault(alias, [])
            self.counts['instanceArrays'] += 1
        return result


def _overridden_references(field, rows, prefix):
    base = prefix + '.references.Array.'
    references = list(field.get('references') or [])
    for entry in rows:
        if entry['path'] == base + 'size' and entry['value'].isdigit():
            size = int(entry['value'])
            if size > len(references) + len(rows):
                raise ValueError('incomplete-reference-array-override')
            references = references[:size] + [None] * (size - len(references))
    for entry in rows:
        if entry['path'] == base + 'size' and entry['value'].isdigit():
            continue
        match = re.fullmatch(re.escape(base) + r'data\[(\d+)\]', entry['path'])
        if not match or int(match[1]) >= len(references):
            raise ValueError('unsupported-reference-array-override')
        references[int(match[1])] = _scalar(entry['value'])
    if None in references:
        raise ValueError('incomplete-reference-array-override')
    return references


def _snapshot_modification(entry):
    value = _scalar(entry['value'])
    return isinstance(value, str) and value.startswith('[') or value == []


def _array_modifications(name, values):
    result = [(f'{name}.Array.size', str(len(values)), '{fileID: 0}')]
    for index, value in enumerate(values):
        path = f'{name}.Array.data[{index}]'
        leaves = ((path + '.' + key, item) for key, item in value.items()) if isinstance(value, dict) else [(path, value)]
        for leaf, scalar in leaves:
            if FILE_ID.match(scalar):
                result.append((leaf, '', scalar))
            else:
                result.append((leaf, scalar, '{fileID: 0}'))
    return result


def _effective_bindings(mods, base):
    """Bindings of a nested node after the outer overrides (components.Array.*)."""
    rows = [dict(b) for b in base]
    size = next((int(e['value']) for _, _, e in mods if e['path'] == 'components.Array.size' and e['value'].isdigit()), None)
    if size is not None:
        rows = rows[:size] + [dict(id='', type='', rid=None, native=0, enabled=None) for _ in range(size - len(rows))]
    for _, _, e in mods:
        m = re.fullmatch(r'components\.Array\.data\[(\d+)\]\.(id|type|authored|native|enabled)', e['path'])
        if not m or int(m.group(1)) >= len(rows):
            continue
        row, key = rows[int(m.group(1))], m.group(2)
        if key == 'authored':
            row['rid'] = e['value'].strip()
        elif key == 'native':
            row['native'] = _file_id(e['ref'])
            row['nativeOverride'] = True
        elif key == 'enabled':
            row['enabled'] = e['value'].strip() == '1'
            row['enabledOverride'] = True
        else:
            row[key] = e['value'].strip()
    return rows


def _effective_events(mods, rid, field, base_values):
    """Source events of one authored list after the outer overrides of managedReferences[rid].<field>."""
    prefix = f'managedReferences[{rid}].{field}.Array.'
    replaced = any(e['path'] == f'managedReferences[{rid}]' for _, _, e in mods)
    events = [] if replaced else [dict(e) if isinstance(e, dict) else {} for e in (base_values.get(field) or [])]
    events = [dict(ev, target=dict(ev.get('target') or {}), local=True) for ev in events]
    touched = False
    for _, _, e in mods:
        if not e['path'].startswith(prefix):
            continue
        touched = True
        rest = e['path'][len(prefix):]
        if rest == 'size' and e['value'].strip().isdigit():
            n = int(e['value'])
            events = events[:n] + [dict(target={}, local=False) for _ in range(n - len(events))]
            continue
        m = re.fullmatch(r'data\[(\d+)\]\.(component|handler|data|target\.native)', rest)
        if not m:
            continue
        k = int(m.group(1))
        while len(events) <= k:
            events.append(dict(target={}, local=False))
        if m.group(2) == 'target.native':
            events[k]['target']['native'] = e['ref']
            events[k]['local'] = False
        else:
            events[k][m.group(2)] = e['value'].strip()
    return events, touched


def _stripped_receiver(rel, instance_doc, docs, by_id, go_doc, component, counts, report, where):
    """Receiver behind a stripped GameObject of this file (an object of a nested instance)."""
    source = _file_id(go_doc.field('m_CorrespondingSourceObject'))
    guid = (GUID.search(go_doc.field('m_CorrespondingSourceObject') or '') or [None, None])[1]
    owner = _file_id(go_doc.field('m_PrefabInstance'))
    return _nested_receiver(rel, instance_doc, docs, by_id, guid, source, owner, component, counts, report, where)


def _nested_receiver(rel, instance_doc, docs, by_id, guid, source, owner, component, counts, report, where):
    """Receiver on GameObject `source` of nested prefab `guid` placed by instance `owner`: (source doc, reference
    fileID in this file), adding the stripped placeholder the reference needs."""
    nested = _asset_docs(guid) if guid else None
    source_go = nested.get(source) if nested else None
    if source_go is None or source_go.stripped:
        counts['unresolvedEvents'] += 1
        report['unresolved'].append(dict(where, reason='target-in-deeper-nesting'))
        return None
    node = next((d for d in nested.values() if d.cls == 114 and not d.stripped
                 and d.identifier()[1].endswith(NODE_CLASS) and _file_id(d.field('m_GameObject')) == source), None)
    bindings = _bindings(node) if node else []
    match = [b for b in bindings if b['type'] == component] or \
        [b for b in bindings if nested.get(b['native']) is not None and nested[b['native']].identifier()[1].split('.')[-1] == component]
    if len(match) != 1 or nested.get(match[0]['native']) is None:
        counts['unresolvedEvents'] += 1
        report['unresolved'].append(dict(where, reason='component-not-on-target' if not match else 'component-ambiguous'))
        return None
    receiver = nested[match[0]['native']]
    reference = (owner ^ receiver.id) & STRIP_MASK
    if reference not in by_id:
        doc = Doc(114, reference, True, f'--- !u!114 &{reference} stripped', [
            'MonoBehaviour:', f'  m_CorrespondingSourceObject: {{fileID: {receiver.id}, guid: {guid}, type: 3}}',
            f'  m_PrefabInstance: {{fileID: {owner}}}', '  m_PrefabAsset: {fileID: 0}', '  m_GameObject: {fileID: 0}',
            f"  m_Enabled: {receiver.field('m_Enabled') or '1'}", '  m_EditorHideFlags: 0',
            f"  m_Script: {receiver.field('m_Script')}", '  m_Name: ',
            f"  m_EditorClassIdentifier: {receiver.field('m_EditorClassIdentifier') or ''}"])
        position = docs.index(instance_doc) + 1
        if position == len(docs) and instance_doc.lines and instance_doc.lines[-1] == '':
            instance_doc.lines.pop()
            doc.lines.append('')
        docs.insert(position, doc)
        by_id[reference] = doc
        counts['strippedReceiversAdded'] += 1
    return receiver, reference


def _instance_transition(rel, rows, binding, native, docs_g, counts, report):
    """A nested button whose scale transition the outer prefab switches on or off needs its press feedback added or
    removed through the instance; report those (the nested prefab's own feedback already covers the rest)."""
    path = f"managedReferences[{binding['rid']}].v_transition"
    value = next((r[2]['value'].strip() for r in rows if r[2]['path'] == path), None)
    if value is None:
        return
    go = docs_g.get(_file_id(native.field('m_GameObject')))
    ids = [_file_id(line) for line in (go.lines if go else []) if line.startswith('  - component:')]
    has = any(docs_g.get(i) is not None and docs_g[i].identifier()[1].endswith('.ButtonPressFeedback') for i in ids)
    wants = value == str(SCALE_TRANSITION)
    if wants != has:
        kind = 'instanceFeedbackMissing' if wants else 'instanceFeedbackExtra'
        counts[kind] += 1
        report['instanceTransitions'].append(dict(path=rel, binding=binding['id'], kind=kind))


def _instance_overrides(rel, instance, docs, by_id, nodes, index, sync_enabled, counts, report, arrays):
    mods = _modifications(instance)
    if not mods:
        return False
    source_guid = (GUID.search(instance.field('m_SourcePrefab') or '') or [None, None])[1]
    nested = _asset_docs(source_guid) if source_guid else None
    by_target = collections.defaultdict(list)
    for row in mods:
        by_target[(row[2]['target'], row[2]['guid'])].append(row)
    # Snapshot strings are serialized on the backing component, so an instance
    # can override one without carrying any modification on its source marker.
    snapshot_targets = {e['target'] for _, _, e in mods if e['guid'] == source_guid and
                        '.' not in e['path'] and _snapshot_modification(e)}
    snapshot_nodes = set()
    if snapshot_targets:
        for marker, bindings in _source_nodes((nested or {}).values()).values():
            if any(b['native'] in snapshot_targets for b in bindings):
                key = marker.id, source_guid
                by_target.setdefault(key, [])
                snapshot_nodes.add(key)
    wanted = {}                                   # (target, guid) -> {path prefix: [(path, value, ref)]}
    for (target, guid), rows in by_target.items():
        if (target, guid) not in snapshot_nodes and not any(
                r[2]['path'].startswith(('components.', 'managedReferences[')) for r in rows):
            continue
        docs_g = nested if guid == source_guid else _asset_docs(guid)
        node = docs_g.get(target) if docs_g else None
        if (guid != source_guid or node is None or node.stripped) and any(
                re.match(r'components\.Array\.data\[\d+\]\.fields\.', e['path']) for _, _, e in rows):
            report['arrayIssues'].append(dict(path=rel, instance=instance.id, target=target,
                                              reason='array-override-target-outside-direct-template'))
        handlers = sum(1 for r in rows if re.search(r'\.Array\.data\[\d+\]\.handler$', r[2]['path']))
        if node is None or node.stripped or not node.identifier()[1].endswith(NODE_CLASS):
            if handlers:
                counts['unresolvedEvents'] += handlers
                report['unresolved'].append(dict(path=rel, reason='override-on-deeper-nesting', count=handlers))
            continue
        refs = _references(node)
        for binding_index, binding in enumerate(_effective_bindings(rows, _bindings(node))):
            native = None if binding.get('nativeOverride') else docs_g.get(binding['native'])
            if native is None or native.stripped:
                touched = sum(1 for r in rows if r[2]['path'].startswith(f"managedReferences[{binding.get('rid')}]."))
                if touched:
                    counts['unresolvedEvents'] += 1
                    report['unresolved'].append(dict(path=rel, binding=binding['id'], reason='override-without-native'))
                continue
            if guid == source_guid:
                native_rows = by_target.get((native.id, guid), ())
                array_groups = arrays.overrides(instance, binding, native, binding_index, rows, native_rows)
                if array_groups:
                    wanted.setdefault((native.id, guid), {}).update(array_groups)
            if binding.get('rid') is not None and native.identifier()[1].endswith('.Button'):
                _instance_transition(rel, rows, binding, native, docs_g, counts, report)
            if sync_enabled and binding.get('enabledOverride') and native.field('m_Enabled') is not None:
                value = '1' if binding['enabled'] else '0'
                wanted.setdefault((native.id, guid), {})['m_Enabled'] = [('m_Enabled', value, '{fileID: 0}')]
                counts['instanceEnabledOverrides'] += 1
            rid = binding.get('rid')
            if rid is None:
                continue
            base_cls, base_data = refs.get(rid, (None, []))
            base_values = parse_block(base_data, 8) if base_cls in EVENT_AUTHORED else {}
            for source_field, by_class in EVENT_FIELDS.items():
                events, touched = _effective_events(rows, rid, source_field, base_values)
                if not touched:
                    continue                       # the nested prefab's own calls already cover it
                counts['sourceEvents'] += len(events)
                counts['instanceEvents'] += len(events)
                target_field = by_class.get(native.identifier()[1])
                if not target_field or _event_block(native, target_field) is None:
                    counts['unmappedEvents'] += len(events)
                    report['unmapped'].append(dict(path=rel, binding=binding['id'], field=source_field,
                                                   native=native.identifier()[1], count=len(events)))
                    continue
                calls = []
                for event in events:
                    handler = (event.get('handler') or '').strip()
                    component = (event.get('component') or '').strip()
                    data = event.get('data') if isinstance(event.get('data'), str) else ''
                    where = dict(path=rel, binding=binding['id'], field=source_field, handler=handler, component=component)
                    if not handler:
                        counts['emptyHandlers'] += 1
                        continue
                    go = _file_id(event['target'].get('native'))
                    if event.get('local'):
                        # untouched entry of the nested list: its target lives in the nested prefab
                        if guid != source_guid:
                            counts['unresolvedEvents'] += 1
                            report['unresolved'].append(dict(where, reason='target-in-deeper-nesting'))
                            continue
                        found = _nested_receiver(rel, instance, docs, by_id, guid, go, instance.id, component,
                                                 counts, report, where)
                        if found:
                            call = _call(found[0], found[1], handler, data, index, counts, report, where)
                            if call:
                                calls.append(call)
                        continue
                    go_doc = by_id.get(go)
                    if go_doc is None:
                        counts['unresolvedEvents'] += 1
                        report['unresolved'].append(dict(where, reason='target-node-outside-file'))
                        continue
                    if go_doc.stripped:
                        found = _stripped_receiver(rel, instance, docs, by_id, go_doc, component, counts, report, where)
                        if not found:
                            continue
                        receiver, reference = found
                        call = _call(receiver, reference, handler, data, index, counts, report, where)
                    else:
                        call = _resolve(event, nodes, by_id, index, rel, binding, source_field, counts, report)
                    if call:
                        calls.append(call)
                base = f'{target_field}.m_PersistentCalls.m_Calls'
                rows_out = [(f'{base}.Array.size', str(len(calls)), '{fileID: 0}')]
                for k, (reference, type_name, method, argument) in enumerate(calls):
                    item = f'{base}.Array.data[{k}]'
                    rows_out += [(f'{item}.m_Target', '', f'{{fileID: {reference}}}'),
                                 (f'{item}.m_TargetAssemblyTypeName', type_name, '{fileID: 0}'),
                                 (f'{item}.m_MethodName', method, '{fileID: 0}'),
                                 (f'{item}.m_Mode', '1' if argument is None else '5', '{fileID: 0}'),
                                 (f'{item}.m_Arguments.m_ObjectArgumentAssemblyTypeName', 'UnityEngine.Object, UnityEngine', '{fileID: 0}'),
                                 (f'{item}.m_Arguments.m_StringArgument', '' if argument is None else _yaml_string(argument), '{fileID: 0}'),
                                 (f'{item}.m_CallState', '2', '{fileID: 0}')]
                wanted.setdefault((native.id, guid), {})[base] = rows_out
    if not wanted:
        return False
    # Replace the modifications this step owns, keep every other entry.
    owned = {(t, g): tuple(prefixes) for (t, g), prefixes in wanted.items()}
    keep = []
    lines = instance.lines
    start = lines.index('    m_Modifications:') + 1
    end = mods[-1][1]
    for s_, e_, entry in mods:
        prefixes = owned.get((entry['target'], entry['guid']))
        if prefixes and any(entry['path'] == p or entry['path'].startswith(p + '.') for p in prefixes):
            continue
        keep.extend(lines[s_:e_])
    added = []
    for (target, guid), groups in sorted(wanted.items()):
        for prefix in sorted(groups):
            for path, value, ref in groups[prefix]:
                added += _mod_lines(target, guid, path, value, ref)
    new = keep + added
    if lines[start:end] == new:
        return False
    instance.lines[start:end] = new
    counts['instanceModificationsWritten'] += len(added) // 4
    return True


# ---------------------------------------------------------------- project

def button_settings(normalized_ir):
    """sourceId -> zoomScale/duration/transition of source buttons from a normalized ir.json."""
    if not normalized_ir:
        return {}
    data = json.loads(Path(normalized_ir).read_text(encoding='utf-8'))
    out = {}
    for row in data.get('components', []):
        if isinstance(row, dict) and row.get('type') == 'cc.Button' and row.get('sourceId'):
            out[row['sourceId']] = {k: row[k] for k in ('zoomScale', 'duration', 'transition') if k in row}
    return out


def asset_guids(project, roots):
    """guid -> path of every prefab and scene under the roots (nested instances name their source by guid)."""
    out = {}
    for root in roots:
        for folder, dirs, names in os.walk(Path(project) / root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in names:
                if name.endswith(tuple(s + '.meta' for s in ASSET_SUFFIXES)):
                    try:
                        m = re.search(r'^guid: ([0-9a-f]{32})', Path(folder, name).read_text(encoding='utf-8'), re.M)
                    except (OSError, UnicodeDecodeError):
                        continue
                    if m:
                        out[m.group(1)] = str(Path(folder, name[:-5]))
    return out


def feedback_script(project):
    for root in (Path(project, 'Packages'), Path(project, 'Assets'), Path(project, 'Library', 'PackageCache')):
        if root.is_dir():
            for meta in root.rglob('ButtonPressFeedback.cs.meta'):
                m = re.search(r'^guid: ([0-9a-f]{32})', meta.read_text(encoding='utf-8'), re.M)
                if m:
                    return m.group(1)
    return None


_SHARED = {}


def _init(index, buttons, assets=None, serialized_types=None):
    _SHARED['index'], _SHARED['buttons'] = index, buttons
    _SHARED['serializedTypes'] = serialized_types
    _ASSETS.clear()
    _ASSETS.update(assets or {})
    _PARSED.clear()


def _pooled(args):
    path, rel, guid, sync_enabled, dry_run = args
    return migrate_file(path, rel, _SHARED['index'], _SHARED['buttons'], guid, sync_enabled, dry_run,
                        _SHARED['serializedTypes'])


def migrate(project, roots=('Assets',), code=None, normalized_ir=None, sync_enabled=True, dry_run=False, jobs=None,
            report_path=None):
    project = Path(project)
    serialized_types = {}
    index = code_index([Path(c) for c in (code or [project / 'Assets', project / 'Packages'])], serialized_types)
    index = {k: dict(bases=sorted(v['bases']), methods={m: list(o) for m, o in v['methods'].items()}) for k, v in index.items()}
    buttons = button_settings(normalized_ir)
    guid = feedback_script(project)
    files = []
    for root in roots:
        for folder, dirs, names in os.walk(project / root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            files += [Path(folder, n) for n in sorted(names) if n.endswith(ASSET_SUFFIXES)]
    assets = asset_guids(project, roots)
    tasks = [(str(f), str(f.relative_to(project)), guid, sync_enabled, dry_run) for f in files]
    if jobs == 1 or len(tasks) < 8:
        _init(index, buttons, assets, serialized_types)
        results = [_pooled(t) for t in tasks]
    else:
        with ProcessPoolExecutor(max_workers=jobs or os.cpu_count(), initializer=_init,
                                 initargs=(index, buttons, assets, serialized_types)) as pool:
            results = list(pool.map(_pooled, tasks, chunksize=4))
    return summarize(results, dict(project=str(project), dryRun=dry_run, files=len(files), pressFeedbackGuid=guid,
                                   buttonSettings=len(buttons)), report_path)


def summarize(results, header, report_path=None):
    counts = collections.Counter()
    handlers = collections.Counter()
    handler_info = {}
    enabled = collections.Counter()
    unresolved = collections.Counter()
    unmapped = collections.Counter()
    details = dict(unresolved=[], unmapped=[], instanceTransitions=[], arrayIssues=[])
    changed = 0
    for r in results:
        changed += bool(r.get('changed'))
        counts.update(r.get('counts', {}))
        rep = r.get('report', {})
        for h in rep.get('handlers', []):
            key = (h['type'], h['handler'], h['argument'])
            handlers[key] += 1
            handler_info[key] = h
        for cls, before, after in rep.get('enabled', []):
            enabled[f'{cls} {before}->{after}'] += 1
        for u in rep.get('unresolved', []):
            unresolved[u['reason']] += u.get('count', 1)
            details['unresolved'].append(u)
        details['instanceTransitions'] += rep.get('instanceTransitions', [])
        details['arrayIssues'] += rep.get('arrayIssues', [])
        for u in rep.get('unmapped', []):
            unmapped[f"{u['field']} on {u['native']}"] += u['count']
            details['unmapped'].append(u)
    by_status = collections.Counter()
    for key, n in handlers.items():
        by_status[handler_info[key]['status']] += n
    summary = dict(header, status='ok', changedFiles=changed, counts=dict(sorted(counts.items())),
                   handlerStatus=dict(by_status), unresolved=dict(unresolved), unmapped=dict(unmapped),
                   enabledChanges=dict(enabled.most_common()), arrayIssues=len(details['arrayIssues']))
    if report_path:
        full = dict(summary, handlers=[dict(handler_info[k], uses=n) for k, n in sorted(handlers.items())], **details)
        Path(report_path).write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
        summary['report'] = str(report_path)
    return summary
