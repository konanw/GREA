"""Spec-driven rewrite round on top of an earlier Unity rewrite run.

A first round converts every component of an export into typed feature code that still reaches the source
runtime through boundary classes. A later round removes that layer in waves the project designs; its items come
from a spec (JSON):

    {"schemaVersion": 1,
     "architecture": "/abs/path/round-design.md",        # copied to GreaRewrite/ARCHITECTURE.md
     "phases": ["foundation", "feature", "shared", "removal"],
     "shared": ["Assets/Game/Scripts/Gameplay/Core/"],    # paths any item may touch
     "items": [{"id": "B1-Lifecycle", "phase": "foundation", "title": "...", "goal": "markdown",
                "scope": ["Assets/Game/Scripts/Bootstrap/"], "read": [...], "residue": false,
                "timeoutMinutes": 240}, ...]}

The run starts from the earlier run's integration commit (its code-only snapshot and compile gate). Each phase
is a wave: run it with `rewrite-run --phase`, accept it in Unity, then run the next one. An item with
`"residue": true` must leave no source-runtime access inside its scope.
"""
import json
import re
import shutil
import time
from pathlib import Path

from grea.common import package_root
from grea.kernel.errors import fail

from . import measure as unity_measure
from . import unity_checks, workspace

PROFILE = 'unity-spec'
PROMPTS = Path('plugin/skills/grea-develop/assets/legacy-rewrite')
DEFAULTS = dict(agent='codex', model='gpt-6.2-sol', effort='high', jobs=4, timeoutMinutes=180, idleMinutes=25,
                reworkLimit=2, tween='keep', compileSlots=None, reworkSession='fresh')
ID = re.compile(r'^[A-Z][0-9]{1,3}-[A-Za-z0-9+-]{2,60}$')
LEGACY = re.compile(r'\b(?:SourceServices|SourceNodes|LegacyValue|SourceApi)\b')
# Values that stand for "anything": a model member of one of these types keeps JS semantics under another name.
VARIANT_TYPES = ('ProtocolValue', 'ProtocolRecord', 'ContentKey', 'object', 'dynamic')
MEMBER = re.compile(r'^\s*(?:\[[^\]]*\]\s*)*(?:(?:public|internal|private|protected|static|readonly|virtual|override|'
                    r'sealed|new|required)\s+)*([A-Za-z_][\w.]*(?:<[^;=(){}]*?>)?(?:\[\])?\??)\s+([A-Za-z_]\w*)\s*'
                    r'(?:\{\s*(?:get|set|init)|;|=(?!=|>))', re.M)
METHOD = re.compile(r'^\s*(?:\[[^\]]*\]\s*)*(?:(?:public|internal|private|protected|static|readonly|virtual|override|'
                    r'sealed|new|async|abstract|extern|unsafe|partial)\s+)*([A-Za-z_][\w.]*(?:<[^;=(){}]*?>)?(?:\[\])?\??)\s+'
                    r'([A-Za-z_]\w*)\s*(?:<[^<>()]*>)?\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)', re.M)
NOT_TYPES = {'return', 'new', 'using', 'namespace', 'class', 'struct', 'interface', 'enum', 'var', 'await', 'throw',
             'else', 'case', 'goto', 'yield', 'const', 'event', 'delegate', 'operator', 'if', 'out', 'ref', 'in'}
JS_COERCION = re.compile(r'\.(?:Loose|Less|LessOrEqual|Greater|GreaterOrEqual|Truthy|StrictEquals?)\(|'
                         r'\b(?:Loose|Truthy|EqualAfterCoercion|StrictEqual)\(|\bJsMap<|\bJsSet<|\bJsArray<')
QUALITY = dict(variantShare=0.10, minMembers=10)
# A type with entries from both a number and a string (constructor, implicit conversion or static factory) is a
# number-or-text union under its own name, however it is called.
NUMERIC = r'(?:double|float|int|long|decimal)'
TYPE_DECL = re.compile(r'\b(?:struct|class|record(?:\s+struct)?)\s+([A-Za-z_]\w*)')
# A helper the file itself declares with concretely typed parameters (`Truthy(double)`) is not JS coercion.
HELPER = r'\bstatic\s+[\w<>\[\]?.]+\s+{name}\s*\(([^)]*)\)'
PROTECTED = ('Packages/', 'Analysis/', 'ProjectSettings/')


def prompt_asset(name):
    path = package_root() / PROMPTS / name
    if not path.is_file():
        fail('REWRITE_ASSET_MISSING', str(path), 'GREA legacy-rewrite asset is missing')
    return path


def read_spec(path):
    spec = json.loads(Path(path).read_text(encoding='utf-8'))
    if spec.get('schemaVersion') != 1 or not isinstance(spec.get('items'), list) or not spec['items']:
        fail('REWRITE_SPEC', str(path), 'Spec needs schemaVersion 1 and a non-empty items list')
    phases = spec.get('phases') or ['foundation', 'feature', 'shared', 'removal']
    check_settings = {k: spec[k] for k in ('liftedResiduePatterns', 'serializedLayoutBaseline') if k in spec}
    if isinstance(check_settings.get('serializedLayoutBaseline'), str) and check_settings['serializedLayoutBaseline']:
        check_settings['serializedLayoutBaseline'] = str(
            (Path(path).resolve().parent / check_settings['serializedLayoutBaseline']).resolve())
    spec.update(check_settings)
    seen = set()
    for item in spec['items']:
        if not ID.match(item.get('id', '')) or item['id'] in seen:
            fail('REWRITE_SPEC', item.get('id', '?'), 'Item ids look like B1-Name or F012-Name and are unique')
        seen.add(item['id'])
        if item.get('phase') not in phases:
            fail('REWRITE_SPEC', item['id'], f'phase must be one of {phases}')
        for key in ('title', 'goal'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                fail('REWRITE_SPEC', item['id'], f'{key} is required')
        scope = item.get('scope')
        if not isinstance(scope, list) or not scope or not all(isinstance(p, str) and p and not p.startswith('/') for p in scope):
            fail('REWRITE_SPEC', item['id'], 'scope lists project-relative paths the item may change')
        if any(p.startswith(PROTECTED) for p in scope):
            fail('REWRITE_SPEC', item['id'], 'Packages, Analysis and ProjectSettings stay outside every scope')
        try:
            unity_checks.validate(item, check_settings)
        except ValueError as error:
            fail('REWRITE_SPEC', item['id'], str(error))
    return spec, phases


def create(source_run, spec_path, output, settings=None, references=()):
    """Plan a new round in `output` from the integration of the earlier run `source_run`."""
    source_run, output = Path(source_run).resolve(), Path(output).resolve()
    if output.exists():
        fail('REWRITE_OUTPUT_EXISTS', str(output), 'Run directory already exists; choose a new one')
    source_plan = json.loads((source_run / 'plan.json').read_text(encoding='utf-8'))
    from .unitysource import PROFILE as UNITY_SOURCE
    if source_plan.get('settings', {}).get('profile') not in (None, PROFILE, UNITY_SOURCE):
        fail('REWRITE_SPEC', str(source_run), 'The earlier run must be a Unity rewrite run')
    integration = source_run / 'integration'
    if not (integration / '.git').is_dir():
        fail('REWRITE_SPEC', str(integration), 'The earlier run has no integration repository')
    if workspace.git(integration, 'status', '--porcelain', '--untracked-files=no').stdout.strip():
        fail('REWRITE_SPEC', str(integration), 'Commit or discard the changes of the earlier integration first')
    spec, phases = read_spec(spec_path)
    config = dict(DEFAULTS, **{k: v for k, v in source_plan.get('settings', {}).items() if k in DEFAULTS})
    config.update({k: spec[k] for k in ('liftedResiduePatterns', 'serializedLayoutBaseline') if k in spec})
    config.update({k: v for k, v in (settings or {}).items() if v is not None})
    config['profile'] = PROFILE
    config['architecture'] = 'GreaRewrite/ARCHITECTURE.md' if spec.get('architecture') else None
    output.mkdir(parents=True)
    base = output / 'base'
    workspace.clone(integration, base)
    source_commit = workspace.head(base)
    # The compile gate: the earlier run's references and defines, with slots of this run.
    refs = output / 'refs'
    shutil.copytree(source_run / 'refs', refs)
    for dll in map(Path, references):
        if not dll.is_file():
            fail('REWRITE_REFERENCE_MISSING', str(dll), 'Reference assembly does not exist')
        shutil.copy2(dll, refs / dll.name)
    slots = output / 'compile-slots'
    slots.mkdir()
    count = config.get('compileSlots') or source_plan['compile']['slots']['count']
    config['compileSlots'] = count
    for index in range(count):
        (slots / f'slot-{index}').write_text('', encoding='utf-8', newline="\n")
    compile_config = dict(source_plan['compile'], references=sorted(str(p) for p in refs.glob('*.dll')),
                          slots=dict(dir=str(slots), count=count))
    workspace.install_tools(base, compile_config)
    shutil.copy2(prompt_asset('RULES.md'), base / 'GreaRewrite' / 'RULES.md')
    if spec.get('architecture'):
        shutil.copy2(spec['architecture'], base / 'GreaRewrite' / 'ARCHITECTURE.md')
    workspace.git(base, 'add', '-A')
    workspace.git(base, 'commit', '--quiet', '--allow-empty', '-m', f'GREA rewrite round baseline (from {source_commit[:12]})')
    commit = workspace.head(base)
    workspace.clone(base, output / 'integration')
    items = [dict(item, kind=item['phase'], shared=spec.get('shared', []),
                  residue=bool(item.get('residue', item['phase'] in ('feature', 'shared')))) for item in spec['items']]
    items.sort(key=lambda i: phases.index(i['phase']))
    plan = dict(schemaVersion=1, contract='grea-rewrite-plan/1', createdAtUnix=time.time(), project=source_plan.get('project'),
                sourceRun=str(source_run), sourceCommit=source_commit, baseCommit=commit, settings=config,
                compile=compile_config, phases=phases, architecture='GreaRewrite/ARCHITECTURE.md' if spec.get('architecture') else None,
                totals=dict(items={p: sum(1 for i in items if i['phase'] == p) for p in phases}), items=items)
    (output / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    state = dict(schemaVersion=1, phaseBases={}, merged=[], items={i['id']: dict(status='pending', attempts=0) for i in items})
    (output / 'state.json').write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
    return dict(status='ok', run=str(output), report=str(output / 'plan.json'), totals=plan['totals'],
                baseCommit=commit, sourceCommit=source_commit, firstItems=[i['id'] for i in items[:5]])


def in_scope(path, prefixes):
    return any(path == p or path.startswith(p if p.endswith('/') else p + '/') or path == p.rstrip('/') for p in prefixes)


def residue(work, item):
    """Source-runtime access left inside the item's scope: boundary classes and legacy calls. Paths listed in the
    item's `legacyAllowed` (its wiring files and record entries, which belong to the legacy layer) are exempt.
    An item may add `residuePatterns` (regular expressions for the project's own source-value adapters) and
    `removedPaths` (legacy files the item must delete)."""
    work = Path(work)
    found = []
    boundaries, callers = [], []
    allowed = list(item.get('legacyAllowed') or [])
    extra = re.compile('|'.join(f'(?:{p})' for p in item['residuePatterns'])) if item.get('residuePatterns') else None
    for prefix in item['scope']:
        root = work / prefix
        files = [root] if root.is_file() else sorted(root.rglob('*.cs')) if root.is_dir() else []
        for file in files:
            rel = file.relative_to(work).as_posix()
            if allowed and in_scope(rel, allowed):
                continue
            if unity_measure.boundary(rel):
                boundaries.append(rel)
            else:
                text = file.read_text(encoding='utf-8', errors='replace')
                if LEGACY.search(text) or (extra and extra.search(text)):
                    callers.append(rel)
    left = [p for p in item.get('removedPaths') or [] if (work / p).exists()]
    if left:
        found.append(f'下列遗留文件应由本项删除，仍然存在（{len(left)} 个）：' + ', '.join(left[:8]))
    if boundaries:
        found.append(f'范围内仍有 {len(boundaries)} 个边界类文件：' + ', '.join(boundaries[:8]))
    if callers:
        named = 'SourceServices、SourceNodes、LegacyValue' + ('或源值适配写法（' + '、'.join(f'`{p}`' for p in item['residuePatterns']) + '）'
                                                             if extra else '')
        found.append(f'范围内仍有 {len(callers)} 个文件使用 {named}：' + ', '.join(callers[:8]))
    return found


def variant_types(settings=None):
    """The built-in variant types plus the run's `quality.variantTypes` (project unions such as a number-or-text)."""
    extra = ((settings or {}).get('quality') or {}).get('variantTypes') or []
    return VARIANT_TYPES + tuple(t for t in extra if t not in VARIANT_TYPES)


def union_types(text):
    """Types the text declares as number-or-text unions: entered from a number and from a string."""
    found = set()
    for match in TYPE_DECL.finditer(text):
        name = re.escape(match.group(1))
        def entry(kind):
            return re.search(rf'(?:implicit\s+operator\s+{name}|\b{name}|\bstatic\s+{name}\s+\w+)\s*\(\s*{kind}\s+\w+\s*\)',
                             text)
        if entry(NUMERIC) and entry('string'):
            found.add(match.group(1))
    return found


def project_unions(work):
    """Union types the features declare in their Gameplay and Domain folders (shared modules' ones are used across
    items). The foundation (`Core/`) is reviewed once with the base; its unions are named in `quality.variantTypes`."""
    found = set()
    for layer in ('Gameplay', 'Domain'):
        root = Path(work) / 'Assets/Game/Scripts' / layer
        for file in sorted(root.rglob('*.cs')) if root.is_dir() else []:
            if file.relative_to(root).parts[0] == 'Core':
                continue
            found |= union_types(file.read_text(encoding='utf-8', errors='replace'))
    return found


def is_variant(kind, types=VARIANT_TYPES):
    named = [t for t in types if t not in ('object', 'dynamic')]
    base = re.sub(r'[<\[?].*', '', kind).split('.')[-1]
    return base in types or any(re.search(r'\b' + v + r'\b', kind) for v in named)


def parameter_types(params):
    """Declared types of a parameter list (top-level commas; modifiers, attributes and defaults dropped)."""
    parts, depth, current = [], 0, ''
    for char in params:
        depth += char in '<([{'
        depth -= char in '>)]}'
        if char == ',' and depth == 0:
            parts.append(current)
            current = ''
        else:
            current += char
    parts.append(current)
    kinds = []
    for part in parts:
        part = re.sub(r'\[[^\]]*\]', '', part.split('=')[0]).strip()
        part = re.sub(r'^(?:(?:this|ref|out|in|params|scoped)\s+)+', '', part)
        words = part.rsplit(None, 1)
        if len(words) == 2:
            kinds.append(words[0].strip())
    return kinds


def variant_members(text, types=VARIANT_TYPES):
    """(variant, total) typed slots: field and property declarations, method parameters and return types. A slot typed
    `ProtocolValue`/`object`/a configured union is a variant; renaming a coercion helper does not change its slots."""
    variant = total = 0
    for match in MEMBER.finditer(text):
        kind = match.group(1)
        if kind in NOT_TYPES:
            continue
        total += 1
        variant += is_variant(kind, types)
    for match in METHOD.finditer(text):
        returns, name, params = match.groups()
        if returns in NOT_TYPES or name in NOT_TYPES:
            continue
        slots = parameter_types(params) + ([] if returns == 'void' else [returns])
        total += len(slots)
        variant += sum(is_variant(kind, types) for kind in slots)
    return variant, total


def protocol_file(rel):
    """Wire payloads (request/response records) may stay variant: they mirror heterogeneous protocol data."""
    name = rel.rsplit('/', 1)[-1]
    return any(word in name for word in ('Protocol', 'Request', 'Response', 'Payload', 'Message'))


def coercion_calls(text, types=VARIANT_TYPES):
    """JS coercion helpers used in a file, except helpers it declares itself with concretely typed parameters. A bool
    method whose parameters (two or more) are all variant compares loose values whatever its name (Matches, Before)."""
    variant = re.compile(r'\b(?:' + '|'.join(re.escape(t) for t in types + ('LegacyValue',)) + r')\b')
    hits = 0
    for match in METHOD.finditer(text):
        returns, name, params = match.groups()
        kinds = parameter_types(params)
        if returns == 'bool' and name not in NOT_TYPES and len(kinds) >= 2 and all(is_variant(k, types) for k in kinds):
            hits += 1
    for match in JS_COERCION.finditer(text):
        name = re.sub(r'\W', '', match.group(0).split('<')[0])
        declared = [m.group(1) for m in re.finditer(HELPER.format(name=re.escape(name)), text)] if name else []
        if declared and all(params.strip() and not variant.search(params) for params in declared):
            continue
        hits += 1
    return hits


COMMENTS = re.compile(r'//[^\n]*|/\*.*?\*/', re.S)


OBSOLETE_ATTR = re.compile(r'\[\s*(?:System\.)?Obsolete(?:Attribute)?\b(?:\s*\((?:[^()"]|"(?:\\.|[^"\\])*")*\))?\s*\]')


def without_obsolete(code):
    """The code with every [Obsolete] declaration removed (attribute, header and body): compatibility members an
    expand or migrate step keeps for callers elsewhere are not part of the new typed surface."""
    out, pos = [], 0
    for match in OBSOLETE_ATTR.finditer(code):
        if match.start() < pos:
            continue
        out.append(code[pos:match.start()])
        i, depth, n = match.end(), 0, len(code)
        while i < n:
            char = code[i]
            if char == '"':
                i += 1
                while i < n and code[i] != '"':
                    i += 2 if code[i] == '\\' else 1
            elif char in '([':
                depth += 1
            elif char in ')]':
                depth = max(depth - 1, 0)
            elif char == ';' and depth == 0:
                i += 1
                break
            elif char == '{' and depth == 0:
                braces = 0
                while i < n:
                    braces += code[i] == '{'
                    braces -= code[i] == '}'
                    i += 1
                    if braces == 0:
                        break
                if code[i:].lstrip().startswith('='):  # property initializer after an accessor block
                    continue
                break
            i += 1
        pos = i
    out.append(code[pos:])
    return ''.join(out)


def restricted_rules(settings=None):
    """`quality.restrictedTypes`: [{types, fileWords, paths, segments}]. A file may name one of `types` only if its
    file name contains one of `fileWords` (wire records: Protocol, Request, ...), it lies under one of `paths`, or one
    of its folders is named in `segments` (LegacyPorts); tests may
    always name them. Used once the typed replacements exist, to keep a kept-but-narrowed type at its boundary."""
    return [r for r in ((settings or {}).get('quality') or {}).get('restrictedTypes') or [] if r.get('types')]


def restricted_names(rel, text, rules):
    """Restricted type names a file uses where its rules do not allow them."""
    if '/Tests/' in rel or not rules:
        return []
    name = rel.rsplit('/', 1)[-1]
    code = without_obsolete(COMMENTS.sub('', text))
    found = []
    for rule in rules:
        if any(word in name for word in rule.get('fileWords') or []) or in_scope(rel, rule.get('paths') or []) or \
                any(part in (rule.get('segments') or []) for part in rel.split('/')[:-1]):
            continue
        found += [t for t in rule['types'] if t not in found and re.search(r'\b' + re.escape(t) + r'\b', code)]
    return found


def restricted(work, settings=None, limit=40):
    """Every script outside the allowed places that names a restricted type (whole tree, for rewrite-status)."""
    rules = restricted_rules(settings)
    root = Path(work) / 'Assets/Game/Scripts'
    if not rules or not root.is_dir():
        return dict(files=0, examples=[])
    hits = []
    for file in sorted(root.rglob('*.cs')):
        rel = file.relative_to(work).as_posix()
        names = restricted_names(rel, file.read_text(encoding='utf-8', errors='replace'), rules)
        if names:
            hits.append(dict(path=rel, types=names))
    return dict(files=len(hits), examples=hits[:limit])


FRIEND_GRANT = re.compile(r'\[\s*assembly\s*:\s*(?:System\.Runtime\.CompilerServices\.)?InternalsVisibleTo\s*\([^)]*\)\s*\]')


def quality(work, item, settings=None):
    """Typed-target checks for a residue item: concrete models, no JS coercion in Gameplay/Domain, one-way layers."""
    work = Path(work)
    types = variant_types(settings)
    unions = project_unions(work) - set(types)
    types += tuple(sorted(unions))
    share_limit = ((settings or {}).get('quality') or {}).get('variantShare', QUALITY['variantShare'])
    allowed = list(item.get('legacyAllowed') or [])
    variant = total = 0
    coercion, upward, variant_files, seen = [], [], [], set()
    rules, misplaced, seen_files = restricted_rules(settings), [], set()
    # An item whose job is not to type its scope (moving code, a Core cleanup step) only may not add variant
    # members; the share limit applies to items that rewrite their scope.
    baseline, base_variant = bool(item.get('variantBaseline')), 0
    for prefix in item['scope']:
        root = work / prefix
        files = [root] if root.is_file() else sorted(root.rglob('*.cs')) if root.is_dir() else []
        for file in files:
            rel = file.relative_to(work).as_posix()
            if rules and rel.startswith('Assets/Game/Scripts/') and rel not in seen_files:
                seen_files.add(rel)
                names = restricted_names(rel, file.read_text(encoding='utf-8', errors='replace'), rules)
                if names:
                    misplaced.append(f'{rel}（{"、".join(names)}）')
            if (allowed and in_scope(rel, allowed)) or '/Tests/' in rel or '/LegacyPorts/' in rel:
                continue
            layer = rel.split('/')[3] if rel.startswith('Assets/Game/Scripts/') and rel.count('/') > 3 else ''
            if layer not in ('Domain', 'Gameplay'):
                continue
            text = file.read_text(encoding='utf-8', errors='replace')
            seen |= {u for u in unions if re.search(r'\b' + re.escape(u) + r'\b', text)}
            if not protocol_file(rel):
                v, n = variant_members(without_obsolete(text), types)
                variant += v
                total += n
                if v:
                    variant_files.append((v, rel))
                if baseline:
                    base_variant += variant_members(without_obsolete(unity_measure.at_base(work, rel) or ''), types)[0]
            hits = coercion_calls(text, types)
            if hits:
                coercion.append(f'{rel}（{hits} 处）')
            # A friend grant ([assembly: InternalsVisibleTo("Grea.Presentation...Tests")]) gives a test assembly access
            # to this one; the dependency runs from the test assembly, not upward from this layer.
            code = FRIEND_GRANT.sub('', text)
            if layer == 'Gameplay' and re.search(r'\bGrea\.Presentation\b', code) or \
                    layer == 'Domain' and re.search(r'\bGrea\.(?:Presentation|Gameplay)\b|\bUnityEngine\b', code):
                upward.append(rel)
    found = []
    share = variant / total if total else 0.0
    if total >= QUALITY['minMembers'] and share > share_limit and not (baseline and variant <= base_variant):
        worst = ', '.join(f'{r}（{v}）' for v, r in sorted(variant_files, reverse=True)[:6])
        named = [t for t in types if t not in unions] + ([f'自建数字或文本联合 {"、".join(sorted(seen))}'] if seen else [])
        found.append(f'Gameplay/Domain 的字段、属性与方法签名中 {variant}/{total}（{share:.0%}）是通用变体类型'
                     f'（{"、".join(named)}），上限 {share_limit:.0%}：模型要用具体类型（int、bool、'
                     f'枚举、记录类），源值在接线或普通类入口转换一次。最多的文件：{worst}')
    if coercion:
        found.append('Gameplay/Domain 不得使用 JS 宽松运算（Loose、Less、Truthy、StrictEqual、JsMap 等，以及参数全是变体类型的比较方法，'
                     '无论叫什么名字），改成有类型的比较与集合：' + ', '.join(coercion[:8]))
    if upward:
        found.append('依赖方向只能是 Presentation → Gameplay → Domain：下列文件引用了上层'
                     '（Gameplay 经接口访问视图，Domain 不引用 Unity）：' + ', '.join(upward[:8]))
    if misplaced:
        found.append('下列文件引用了只允许出现在协议收发结构（或规则列出的目录）中的类型，改用具体类型或移入对应的'
                     ' Request/Response 等文件：' + ', '.join(misplaced[:8]))
    return dict(variantMembers=variant, members=total, variantShare=round(share, 3), coercionFiles=len(coercion),
                upwardFiles=len(upward), restrictedFiles=len(misplaced)), found


def uncovered(work, items):
    """Module folders that still use the legacy layer but that no item has in its scope, and wiring files no item
    owns. A round that leaves them out looks finished while legacy code stays behind (modules with only Gameplay
    code have no boundary class of their own and are easy to miss when items are grouped by boundaries)."""
    work = Path(work)
    scripts = work / 'Assets/Game/Scripts'
    scopes = [p for i in items for p in list(i['scope']) + list(i.get('shared', []))]
    modules = {}
    for layer in ('Domain', 'Gameplay', 'Presentation'):
        root = scripts / layer
        if not root.is_dir():
            continue
        for file in sorted(root.rglob('*.cs')):
            rel = file.relative_to(work).as_posix()
            parts = rel.split('/')
            # Files directly in Presentation/Components are the legacy facade itself (SourceServices, SourceNodes, ...).
            if '/Components/Records/' in rel or (parts[4] == 'Components' and len(parts) == 6) or in_scope(rel, scopes):
                continue
            if LEGACY.search(file.read_text(encoding='utf-8', errors='replace')):
                folder = '/'.join(parts[:6] if parts[4] == 'Components' and len(parts) > 6 else parts[:5]) + '/'
                modules[folder] = modules.get(folder, 0) + 1
    wiring = scripts / 'Bootstrap/Lifecycle/Wiring'
    orphans = sorted(f.relative_to(work).as_posix() for f in wiring.glob('*.cs')
                     if not in_scope(f.relative_to(work).as_posix(), scopes)) if wiring.is_dir() else []
    return dict(modules=[dict(path=k, legacyFiles=v) for k, v in sorted(modules.items())], wiring=orphans)


def legacy_growth(work, item):
    """Net non-blank lines the item added to its legacy-layer files (wiring and record entries)."""
    grown = 0
    counted = list((item.get('legacyBudget') or {}).get('paths') or [])
    for prefix in item.get('legacyAllowed') or []:
        if '/LegacyPorts/' in prefix:
            continue
        root = Path(work) / prefix
        files = [root] if root.is_file() else sorted(root.rglob('*.cs')) if root.is_dir() else []
        for file in files:
            rel = file.relative_to(work).as_posix()
            # Budget paths are counted whole by legacy_lines; tests are not runtime legacy code.
            if '/Tests/' in rel or in_scope(rel, counted):
                continue
            now = sum(1 for line in file.read_text(encoding='utf-8', errors='replace').splitlines() if line.strip())
            before = sum(1 for line in (unity_measure.at_base(work, rel) or '').splitlines() if line.strip())
            grown += max(0, now - before)
    return grown


def legacy_lines(work, paths):
    """Non-blank lines of the C# files under the given paths (a legacy-port budget counts these)."""
    total = 0
    for prefix in paths:
        root = Path(work) / prefix
        files = [root] if root.is_file() else sorted(root.rglob('*.cs')) if root.is_dir() else []
        for file in files:
            if '/Tests/' in file.as_posix():
                continue
            total += sum(1 for line in file.read_text(encoding='utf-8', errors='replace').splitlines() if line.strip())
    return total


def self_overload_calls(texts):
    """Calls like Read("field") inside a class that also declares Read(LegacyValue ...): C# binds them to that
    overload, not to a base Read(string), which recursed forever in a first-round boundary class."""
    found = []
    for path, text in texts.items():
        if not path.endswith('.cs') or not text:
            continue
        for name in set(re.findall(r'\s(\w+)\s*\(\s*LegacyValue\s+\w+\s*\)\s*(?:=>|\{)', text)):
            if re.search(r'(?<![\w.])' + name + r'\(\s*"[^"]*"\s*\)', text):
                found.append(f'{path}: {name}("...")')
    return found[:40]


def obsolete_uses(item, uses):
    """An `obsoleteFree` item (a migration onto replacement members) may not leave calls to [Obsolete] members in
    its scope; tests and the item's `obsoleteAllowed` paths are exempt."""
    if uses is None:
        return ['无法检查范围内对 Obsolete 成员的调用：编译命令没有输出 GreaRewrite/.build/obsolete.json。']
    allowed = list(item.get('obsoleteAllowed') or [])
    files = {}
    for use in uses:
        path = use['path']
        if '/Tests/' in path or not in_scope(path, item['scope']) or in_scope(path, allowed):
            continue
        member = re.search(r"['‘“]([^'’”]+)['’”]", use['message'])
        files.setdefault(path, []).append(f"{use['line']} 行 {member.group(1) if member else use['message'][:60]}")
    if not files:
        return []
    listed = '; '.join(f'{p}：' + ', '.join(rows[:4]) + (' 等' if len(rows) > 4 else '')
                       for p, rows in sorted(files.items(), key=lambda kv: -len(kv[1]))[:8])
    total = sum(len(rows) for rows in files.values())
    return [f'范围内仍有 {total} 处调用 Obsolete 成员（{len(files)} 个文件），按迁移表改用替代成员：{listed}']


def scope_problems(item, rows):
    touched = sorted({r['path'] for r in rows} | {r['before'] for r in rows if r['before']})
    touched = [p for p in touched if not p.startswith('GreaRewrite/')]
    granted = tuple(item.get('allowProtected', ()))
    protected = [p for p in touched if p.startswith(PROTECTED) and not (granted and p.startswith(granted))]
    allowed = list(item['scope']) + list(item.get('shared', [])) + list(granted)
    outside = [p for p in touched if not p.startswith(PROTECTED) and not in_scope(p, allowed)
               and not (p.endswith('.meta') and in_scope(p[:-5], allowed))]
    return outside, protected


def measure(work, item, settings):
    """Return (metrics, failures) for one spec item."""
    work = Path(work)
    rows = unity_measure.changes(work)
    failures = []
    if item.get('gate') == 'scoped':
        # Rebuilding after a cut: the tree does not compile yet; the item's own scope must, without new errors
        # elsewhere (see diagnostics.regressions).
        from . import diagnostics
        cache = settings.get('diagnosticsCache') or str(work.parent / 'diagnostics')
        gated, problems = diagnostics.regressions(work, list(item['scope']) + list(item.get('shared', [])), cache)
        gated.pop('fileCounts', None)
        compiled = dict(ok=not problems, scoped=gated)
        failures += problems
    else:
        compiled = workspace.compile_work(work, obsolete=bool(item.get('obsoleteFree')))
    if item.get('gate') != 'scoped' and not compiled['ok']:
        failures.append('编译未通过：' + '; '.join(compiled['errors'][:10]))
    elif item.get('gate') != 'scoped' and item.get('obsoleteFree'):
        failures += obsolete_uses(item, compiled.get('obsolete'))
    if 'obsolete' in compiled:  # the whole tree's uses: keep only the count in the metrics
        uses = compiled.pop('obsolete')
        compiled['obsoleteUses'] = None if uses is None else len(uses)
    report = unity_measure.read(work, 'GreaRewrite/REPORT.md')
    if not report or report == unity_measure.at_base(work, 'GreaRewrite/REPORT.md'):
        failures.append('缺少本项的 GreaRewrite/REPORT.md（报告须由本项写成）。')
    changed = [r for r in rows if r['status'] != 'D']
    texts = {r['path']: unity_measure.read(work, r['path']) for r in changed
             if r['path'].endswith(('.cs', '.asmdef', '.asmref'))}
    marked = sorted(p for p, t in texts.items() if t and unity_measure.MARKERS.search(t))
    if marked:
        failures.append('文件中仍有冲突标记：' + ', '.join(marked[:10]))
    outside, protected = scope_problems(item, rows)
    if protected:
        failures.append('修改了不允许修改的目录：' + ', '.join(protected[:10]))
    if outside and (item['kind'] != 'removal' or item.get('strictScope')):
        failures.append('修改了改写项范围之外的文件：' + ', '.join(outside[:10]))
    threaded = unity_measure.off_main_thread(texts)
    if threaded:
        failures.append('游戏代码不得使用 ConfigureAwait(false)（续延会离开 Unity 主线程）：' + ', '.join(threaded[:10]))
    if settings.get('tween') != 'dotween':
        tweened = sorted(p for p, t in texts.items() if t and 'DG.Tweening' in t)
        if tweened:
            failures.append('工程未安装 DOTween，下列文件引用了它：' + ', '.join(tweened[:10]))
    added = [r['path'] for r in rows if r['status'] == 'A' and r['path'].endswith('.cs')]
    missing_meta = sorted(p for p in added if not (work / (p + '.meta')).is_file())
    if missing_meta:
        failures.append('新文件缺少 .meta：' + ', '.join(missing_meta[:10]))
    failures.extend(unity_measure.meta_problems(work, rows))
    failures.extend(unity_measure.assembly_folder_problems(work))
    metrics = dict(changedFiles=len(rows), outOfScope=outside[:40], compile=compiled, selfOverloadCalls=self_overload_calls(texts),
                   legacyInChanged=sum(len(LEGACY.findall(t or '')) for t in texts.values()))
    if item.get('residue'):
        if report and not re.search(r'^#+\s*类型依据', report, re.M):
            failures.append('REPORT.md 缺少“类型依据”一节：逐项列出改动值的来源（表名与列名、协议字段、存档字段）。')
        failures.extend(residue(work, item))
        typed, problems = quality(work, item, settings)
        metrics['quality'] = typed
        failures.extend(problems)
    budget = item.get('legacyBudget')
    if budget:
        ports = legacy_lines(work, budget['paths'])
        grown = legacy_growth(work, item)
        used = ports + grown
        metrics['legacyBudget'] = dict(budget, used=used, ports=ports, legacyGrowth=grown)
        if used > budget['lines']:
            failures.append(f'遗留层超出预算：端口 {", ".join(budget["paths"])} 共 {ports} 行，接线与普通类入口净增 {grown} 行，'
                            f'合计 {used} 行，上限 {budget["lines"]} 行。端口只放对尚无有类型接口的提供方的调用；'
                            '接线与入口只做源值与有类型值的转换；本功能自己的逻辑要改成有类型代码。')
    if item['kind'] == 'removal' and not item.get('strictScope'):
        from .assemblies import problems as assembly_problems
        found, graph = assembly_problems(work)
        failures.extend(found)
        failures.extend(unity_measure.legacy_residue(work))
        metrics.update(assemblies=graph['assemblies'], asmrefs=graph['asmrefs'])
    return metrics, failures


def still_present(work, item):
    """Nothing the item had to remove may come back in a merge: its residue check runs on the integration."""
    return residue(work, item) if item.get('residue') else []


def render(name, item, settings, failures=(), architecture=None):
    text = prompt_asset(name).read_text(encoding='utf-8')
    scope = '\n'.join(f'- `{p}`' for p in item['scope'])
    shared = '\n'.join(f'- `{p}`' for p in item.get('shared', [])) or '（无）'
    read = '\n'.join(f'- `{p}`' for p in item.get('read', [])) or '（无）'
    allowed = item.get('legacyAllowed') or []
    residue_rule = ('完成时范围内不得再有名称含 LegacyBoundary 的边界类，也不得再出现 `SourceServices`、`SourceNodes`、`LegacyValue`。'
                    if item.get('residue') else '本项不检查遗留残留；按目标说明交付。')
    if item.get('residuePatterns'):
        residue_rule += ('除此之外，范围内也不得出现下列源值适配写法（正则）：' + '、'.join(f'`{p}`' for p in item['residuePatterns']) + '。')
    if extra := unity_checks.prompt(item, settings):
        residue_rule += '\n\n' + extra
    if item.get('removedPaths'):
        residue_rule += ('\n\n完成时下列遗留文件必须已删除（内容迁入归属目录的有类型代码，宿主需要的粘合放进允许的接线文件）：\n'
                         + '\n'.join(f'- `{p}`' for p in item['removedPaths']) + '\n')
    if allowed:
        residue_rule += ('下列文件属于遗留层（接线与普通类入口），可以保留遗留访问，源值与有类型值的转换集中在这里：\n'
                         + '\n'.join(f'- `{p}`' for p in allowed))
    budget = item.get('legacyBudget')
    if budget:
        residue_rule += (f'\n\n遗留端口 {", ".join(f"`{p}`" for p in budget["paths"])} 的行数，加上接线文件与普通类入口的净增行数，'
                         f'合计不超过 {budget["lines"]} 行（非空行）：端口只放对尚无有类型接口的提供方的调用，每处注明提供方；'
                         '接线与入口只做源值与有类型值的转换；本功能自己的逻辑不放在这些文件里。')
    if item.get('residue'):
        limit = (settings.get('quality') or {}).get('variantShare', QUALITY['variantShare'])
        named = '、'.join(f'`{t}`' for t in variant_types(settings))
        residue_rule += ('\n\n类型化要求（自动检查）：Gameplay/Domain 的字段、属性与方法签名（参数与返回值）中，' + named +
                         f' 合计不超过 {limit:.0%}（文件名含 Protocol、Request、Response、'
                         'Payload、Message 的协议数据除外）；Gameplay/Domain 不使用 `Loose`、`Less`、`Truthy`、`StrictEqual`、'
                         '`JsMap` 等 JS 宽松运算（本文件自己声明、参数为具体类型的辅助函数除外）；Gameplay 不引用 `Grea.Presentation`，Domain 不引用 Gameplay、Presentation 与 Unity。')
    if item.get('obsoleteFree'):
        residue_rule += ('\n\n迁移要求（自动检查）：范围内（Tests 除外）不得再调用标记为 `[Obsolete]` 的成员（编译警告 CS0618）。'
                         '检查时编译器做一次完整编译，用 `GREA_REWRITE_OBSOLETE=1 ' + workspace.compile_text() +
                         '` 可自行查看，结果在 `GreaRewrite/.build/obsolete.json`。')
    rules = restricted_rules(settings)
    if rules:
        residue_rule += '\n\n限定位置的类型（自动检查，Tests 除外）：' + '；'.join(
            '、'.join(f'`{t}`' for t in r['types']) + ' 只允许出现在' + '、'.join(
                ([f'文件名含 {"/".join(r["fileWords"])} 的文件'] if r.get('fileWords') else []) +
                [f'`{p}`' for p in r.get('paths') or []] + [f'`{g}` 目录' for g in r.get('segments') or []])
            for r in rules) + '。'
    tween = ('工程已安装 DOTween（`DG.Tweening`）：补间按改写规范改为 DOTween。'
             if settings.get('tween') == 'dotween' else '工程没有安装 DOTween，不要引入它。')
    return (text.replace('{{ITEM}}', item['id']).replace('{{TITLE}}', item['title']).replace('{{GOAL}}', item['goal'])
            .replace('{{SCOPE}}', scope).replace('{{SHARED}}', shared).replace('{{READ}}', read)
            .replace('{{RESIDUE_RULE}}', residue_rule).replace('{{TWEEN_RULE}}', tween)
            .replace('{{COMPILE}}', workspace.compile_text())
            .replace('{{ARCHITECTURE}}', f'`{architecture}`' if architecture else '（无）')
            .replace('{{FAILURES}}', '\n'.join(f'- {f}' for f in failures)))
