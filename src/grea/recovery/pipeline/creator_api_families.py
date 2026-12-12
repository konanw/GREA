"""Join versioned Creator API names, original method definitions and actual package use."""
import json
from collections import Counter, defaultdict
from pathlib import Path

from grea.recovery.io import encoded, sha

INDEX = 'Analysis/Code/Creator/api-families.json'
REFERENCES = {v: Path(__file__).parents[1] / ('sources/creator'+v.replace('.', '')+'-api.json') for v in ('2.4', '3.8')}


WIDGET_PATHS = {'cc.Widget', 'cc.Widget.prototype.updateAlignment', 'cc.Widget.prototype.target',
                'cc.Widget.prototype.alignMode', 'cc.Widget.prototype.isStretchWidth', 'cc.Widget.prototype.isStretchHeight'}
for side in ('Left', 'Bottom', 'Right', 'Top', 'HorizontalCenter', 'VerticalCenter'):
    WIDGET_PATHS.update('cc.Widget.prototype.' + name for name in
                        (side[0].lower() + side[1:], 'isAlign' + side, 'isAbsolute' + side))
WIDGET_PATHS.update('cc.Widget.AlignMode.' + name for name in ('ONCE', 'ON_WINDOW_RESIZE', 'ALWAYS'))


def class_contracts(baseline, native):
    # Describe only constructors and state owners installed by the selected startup.
    contracts = {'cc.Node': ('SourceEngineNodes', 'Unity GameObject and RectTransform')}
    contracts['cc.NodePool'] = ('CreatorNodePool', 'per-instance source node array and component handler')
    contracts['cc.EffectAsset'] = ('CreatorAssetPackages', 'per-instance source techniques, shaders and combinations'
                                   if baseline == '3.8' else 'per-instance source techniques, shaders and properties')
    for event_type in (('cc.EventHandler', 'cc.Component.EventHandler') if baseline == '3.8' else ('cc.Component.EventHandler',)):
        contracts[event_type] = ('CreatorComponentEvents', 'event target, component identity, method and custom data')
    contracts['cc.Scene'] = ('CreatorNodeScene', 'Unity scene root and source node identity')
    event_prefix = 'cc.Event.' if baseline == '2.4' else 'cc.'
    for name in ('cc.Event', 'cc.Touch', event_prefix + 'EventMouse', event_prefix + 'EventTouch'):
        contracts[name] = ('CreatorNodeEvents', 'source event or touch fields')
    from .creator_component_types import supported
    for name in supported(baseline.replace('.', '')):
        contracts[name] = ('CreatorComponentTypes', 'CreatorComponentState and Unity component')
    contracts['cc.Widget'] = ('CreatorWidget', 'NativeStaticLayoutCompletion.WidgetSlot')
    contracts['cc.Component'] = ('source registration host', 'source component lifecycle')
    if baseline == '3.8':
        for name in ('Vec2', 'Vec3', 'Vec4', 'Quat', 'Size', 'Rect'):
            contracts['cc.' + name] = ('Creator38Exports', 'source value fields')
    else:
        for name in ('Vec2', 'Vec3'):
            contracts['cc.' + name] = ('source registration host', 'source value fields')
    return {owner: dict(constructor=ctor, instanceState=state) for owner, (ctor, state) in contracts.items()
            if owner in native}


def inventory(members, possible, sources, plans, definitions, native, managed, platform, baseline='2.4'):
    contracts = class_contracts(baseline, native)
    raw = REFERENCES[baseline].read_bytes()
    reference = json.loads(raw)
    docs = defaultdict(list)
    for page in reference['pages']:
        docs[page['owner']].append(page)
    root_properties = set().union(*(r.get('properties', ()) for r in docs['cc']))
    aliases = {f'cc.{key}': 'cc.' + key[:1].upper() + key[1:] for key in root_properties
               if 'cc.' + key[:1].upper() + key[1:] in docs}
    aliases.update({'cc.assetManager.' + name: 'cc.AssetManager.' + name[:1].upper() + name[1:]
                    for name in ('downloader', 'parser', 'factory', 'dependUtil', 'packManager', 'cacheManager')
                    if 'cc.AssetManager.' + name[:1].upper() + name[1:] in docs})

    aliases.update(reference.get('aliases', {}))
    root_members = root_properties | set().union(*(r.get('methods', ()) for r in docs['cc']))

    def family(path):
        base = path.split('()')[0].split('[*]')[0].split('.prototype')[0]
        parts = base.split('.')
        for i in range(len(parts), 1, -1):
            candidate = '.'.join(parts[:i])
            if candidate in docs or candidate in aliases:
                return aliases.get(candidate, candidate)
        return '.'.join(parts[:2]) if len(parts) > 1 and parts[1] not in root_members else parts[0]

    records = defaultdict(lambda: dict(methods=set(), runtimePaths=defaultdict(set),
        uses=Counter(), entryReferences=0, references=0, possibleReferences=0))
    for owner, pages in docs.items():
        record = records[owner]
        record['documentation'] = [p['page'] for p in pages if 'page' in p]
        record['sourceFiles'] = sorted({f for p in pages for f in p.get('sourceFiles', ())})
        record['methods'].update(m for p in pages for m in p.get('methods', ()))
    for category, paths in [('source_definition', definitions), ('unity_binding', native),
                            ('host_profile', managed), ('platform_binding', platform)]:
        for path in paths:
            if path.startswith('cc.'):
                records[family(path)]['runtimePaths'][category].add(path)
    for graph in plans:
        if graph['status'] == 'compiled':
            for path in graph['projectedMembers']:
                records[family(path)]['runtimePaths']['source_member_projection'].add(path)
    entries = {s['sha256'] for s in sources if s['entry']}
    for member in members:
        owner = family(member.get('resolvedMember', member['path']))
        member['apiFamily'] = owner
        record = records[owner]
        record['uses'][member['conversion']] += 1
        record['references'] += member['uses']
        record['entryReferences'] += sum(member['sources'].get(entry, 0) for entry in entries)
    for path, origins in possible.items():
        records[family(path)]['possibleReferences'] += sum(origins.values())

    exact = {'source_definition', 'unity_binding', 'host_profile', 'platform_binding', 'source_member_projection'}
    review = defaultdict(list)
    for member in members:
        owner = member['apiFamily']
        path = member['path']
        state = contracts.get(owner, {})
        entry_uses = sum(member['sources'].get(key, 0) for key in entries)
        member['bindingAssessment'] = dict(
            owner=owner, constructor=state.get('constructor', 'unverified'),
            member=member['conversion'], instanceState=state.get('instanceState', 'unverified'))
        if entry_uses and member['conversion'] not in exact | {'engine_namespace'}:
            review[owner].append(dict(path=path, entryReferences=entry_uses,
                                      decision=member['conversion'], reason=member.get('reason')))
    rows = []
    for owner, record in sorted(records.items()):
        record['methods'] = sorted(record['methods'])
        record['runtimePaths'] = {k: sorted(v) for k, v in sorted(record['runtimePaths'].items())}
        rows.append(dict(owner=owner, **record, classContract=contracts.get(owner, {}),
                         entryReview=review.get(owner, [])))
    summary = dict(path=INDEX, baseline=baseline, baselineId=baseline.replace('.', ''), entryReviewExpressions=sum(map(len, review.values())), referencePages=len(reference['pages']), documentedOwners=len(docs),
                   documentedMethodEntries=sum(len(r['methods']) for r in rows),
                   observedFamilies=sum(r['references'] > 0 for r in rows),
                   projectedFamilies=sum('source_member_projection' in r['runtimePaths'] for r in rows))
    payload = dict(schemaVersion=1, summary=summary, documentation=reference['documentation'],
                   memberDeclarations='Analysis/Code/Creator/creator'+baseline.replace('.', '')+'-declarations.json',
                   nativeMemberVerification='Analysis/Readback/creator'+baseline.replace('.', '')+'-member-verification.json',
                   referenceSha256=sha(raw), documentationSourceRevisions=reference['sourceRevisions'],
                   sourceMap='Analysis/Code/Creator/package-members.json', families=rows,
                   semantics='Methods are documented names including inherited members. Runtime paths reflect installed bindings or compiled projections. Reference counts are original source use sites. A method may need receiver or platform state when called.')
    if docs.get('cc.Node'):
        from . import creator_node_hierarchy
        payload['nodeSystem'] = creator_node_hierarchy.inventory(docs['cc.Node'][0], baseline.replace('.', ''), sources, native)
    return encoded(payload), summary
