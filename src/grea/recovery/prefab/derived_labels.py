"""Project a source-identified Creator Label subclass across an entire Unity prefab plan."""
from collections import Counter, defaultdict

from grea.recovery import io

CONTRACT = 'grea-derived-label-profile/1'
MANIFEST = 'Assets/Game/Editor/Conversion/derived-labels.json'
HORIZONTAL_WIDGET_STRETCH = 8 | 32


def _color(value, channels):
    if not isinstance(value, list) or len(value) != channels or any(type(c) is not int or not 0 <= c <= 255 for c in value):
        raise ValueError('Expected byte color channels in the label profile')
    return value


def _owns_width(components):
    for component in components:
        if component.get('convertible') and component['enabled']:
            if (component['type'] == 'cc.Widget' and
                    component.get('flags', 0) & HORIZONTAL_WIDGET_STRETCH == HORIZONTAL_WIDGET_STRETCH):
                return True
            if component['type'] == 'cc.Layout' and component.get('resize') == 1:
                return True
    return False


def _instance_components(views, instances):
    rows = {row['nodeId']: row for view in views for row in view['labels']}
    links = defaultdict(set)
    for instance in instances:
        for pair in instance['nodes']:
            child, base = pair['instanceObject'], pair['templateObject']
            if child in rows and base in rows:
                links[base].add(child)
                links[child].add(base)
    visited = set()
    for node in links:
        if node in visited:
            continue
        stack = [node]
        relatives = []
        while stack:
            current = stack.pop()
            if current not in visited:
                visited.add(current)
                relatives.append(rows[current])
                stack.extend(links[current] - visited)
        # Unity pairs components by type before applying the instance's property overrides.
        for field, reserve in [('outlineWidth','reserveOutline'), ('autoWidth','reserveWidth')]:
            if any(row[field] for row in relatives):
                for row in relatives:
                    if not row[field]:
                        row[reserve] = True


def compile_profile(plan, plan_hash, path):
    path = io.safe(path)
    raw = io.read(path)
    profile = io.load(raw)
    if profile.get('contract') != CONTRACT or profile.get('planSha256') != plan_hash:
        raise ValueError('Derived label profile differs from the source plan')
    sources = profile['sources']
    if not isinstance(sources, list) or not sources:
        raise ValueError('Expected original module evidence for the derived label profile')
    for source in sources:
        if io.sha(io.read(io.inside(path.parent, source['path']))) != source['sha256']:
            raise ValueError('Derived label source evidence changed')
    fonts = {a['id']: a['path'] for a in plan['assets'] if a.get('kind') == 'cc.TTFFont'}
    profiles = {}
    for spec in profile['components']:
        kind = spec['componentType']
        if not kind or kind.startswith('cc.') or kind in profiles or spec.get('baseType') != 'cc.Label':
            raise ValueError('Expected a unique registered custom Label type')
        if spec['fontSourceId'] not in fonts:
            raise ValueError('Label font is absent from the original import plan')
        profiles[kind] = spec
    if not profiles:
        raise ValueError('Expected at least one registered Label subclass')
    nodes = {n['sourceId']: n for n in plan['nodes']}
    components = {c['sourceId']: c for c in plan['components']}
    views, used, projected = [], set(), set()
    missing, auto_width, localized = {}, 0, 0
    for prefab in plan['sourcePrefabs']:
        labels = []
        pending = [(prefab['root'], '', [], False)]
        while pending:
            node_id, relative, indices, in_horizontal_layout = pending.pop()
            node = nodes[node_id]
            node_components = [components[cid] for cid in node['components']]
            node_has_label = False
            for c in node_components:
                component_id = c['sourceId']
                spec = profiles.get(c['type'])
                if spec is None:
                    continue
                if component_id in projected or c['node'] != node_id or node_has_label:
                    raise ValueError('Conflicting derived text renderer identity on '+node_id)
                node_has_label = True
                projected.add(component_id)
                used.add(c['type'])
                data = c['sourceData']
                defaults = spec['defaults']
                styles = spec.get('styles', {})
                style = styles.get(str(data.get(spec.get('styleField'), spec.get('defaultStyle'))),
                                   styles.get(str(spec.get('defaultStyle')), {}))
                color = data.get('_color', {}).get('values', [0xffffffff])[0]
                rgba = [(color >> shift) & 255 for shift in (0, 8, 16, 24)]
                if 'color' in style:
                    rgba[:3] = _color(style['color'], 3)
                language_id = data.get(spec.get('languageField'), 0)
                source_value = data.get('_string', '')
                value = source_value
                if language_id:
                    localized += 1
                    key = str(language_id)
                    table = spec['strings']
                    if key not in table:
                        missing[key] = missing.get(key, 0) + 1
                    value = table.get(key, '')
                if not isinstance(value, str):
                    raise ValueError('Expected original string for '+component_id)
                size = style.get('size', data.get('_fontSize', defaults['size']))
                width = style.get('outlineWidth', 0)
                if type(size) is not int or size <= 0 or type(width) is not int or width < 0:
                    raise ValueError('Invalid label size or outline width for '+component_id)
                outline = ''.join(f'{channel:02x}' for channel in _color(style['outlineColor'], 3)) if width else ''
                overflow = data.get('_overflow', data.get('_N$overflow', defaults['overflow']))
                # Translated and runtime-populated labels cannot use the cached source width.
                translated = bool(language_id and value and value != source_value)
                runtime_text = not language_id and source_value == ''
                fit = overflow == 0 and (
                    node['size'][0] <= 1 or
                    ((translated or runtime_text) and in_horizontal_layout and not _owns_width(node_components))
                )
                auto_width += fit
                labels.append(dict(sourceId=component_id, nodeId=node_id, path=relative, indices=indices,
                                   font=fonts[spec['fontSourceId']], value=value, rgba=rgba, languageKey=str(language_id) if language_id else '',
                                   size=size, enabled=c['enabled'],
                                   horizontal=data.get('_horizontalAlign', defaults['horizontal']),
                                   vertical=data.get('_verticalAlign', defaults['vertical']), wrap=data.get('_enableWrapText', defaults['wrap']),
                                   autoWidth=fit, outline=outline, outlineWidth=width))
            horizontal_layout = any(c['type'] == 'cc.Layout' and c['enabled'] and c.get('convertible')
                and c.get('layoutType') == 1 and c.get('resize') in (0, 1) for c in node_components)
            for index in reversed(range(len(node['children']))):
                child = node['children'][index]
                name = nodes[child]['name']
                pending.append((child, relative+'/'+name if relative else name, indices+[index], horizontal_layout))
        if labels:
            views.append(dict(sourceId=prefab['sourceId'], path=prefab['path'], labels=labels))
    _instance_components(views, plan.get('prefabInstances', []))
    if used != set(profiles):
        raise ValueError('Derived label profile includes a type absent from the source prefabs')
    return dict(contract='grea-derived-labels/1', profileSha256=io.sha(raw), planSha256=plan_hash,
                sources=sources, prefabs=views, instances=len(projected), localized=localized, autoWidth=auto_width,
                missingLanguageKeys=sorted(missing), missingLanguageReferences=sum(missing.values()))


def renderer_inventory(plan, projection):
    """List retained script types with serialized engine rendering fields for review."""
    selected = {row['sourceId'] for view in (projection or {}).get('prefabs', []) for row in view['labels']}
    projected_types = set()
    counts = defaultdict(Counter)
    for component in plan.get('components', []):
        kind = component['type']
        if component.get('convertible') or kind.startswith(('cc.', 'sp.')):
            continue
        data = component.get('sourceData') or {}
        if component.get('sourceId') in selected:
            projected_types.add(kind)
        fields = counts[kind]
        if '_string' in data and ('_fontSize' in data or '_font' in data):
            fields['serializedText'] += 1
        if '_spriteFrame' in data:
            fields['serializedSprite'] += 1
        if '_skeletonData' in data:
            fields['serializedSkeleton'] += 1
    return [dict(type=kind, **counts[kind], declaredBase='cc.Label' if kind in projected_types else None)
            for kind in sorted(counts) if counts[kind]]


def read_verified_projection(stage, root):
    spec = stage['derivedLabels']
    path = io.inside(root, MANIFEST)
    data = io.read(path)
    if io.sha(data) != spec['sha256']:
        raise ValueError('Derived label projection bytes differ from the exported candidate')
    projection = io.load(data)
    if projection['instances'] != spec['instances'] or len(projection['prefabs']) != spec['prefabs']:
        raise ValueError('Derived label counts differ from the exported candidate')
    return projection


def verify_readback(stage, candidate):
    projection = stage.get('derivedLabels')
    if projection is None:
        return []
    path = candidate/'Analysis/Readback/derived-labels.json'
    if path.is_file():
        receipt = io.load(io.read(path))
        if (receipt.get('mode') == 'native-import' and receipt.get('manifest') == projection['sha256']
                and receipt.get('prefabs') == projection['prefabs']
                and receipt.get('instances') == receipt.get('readBack') == projection['instances']):
            return []
    return [io.diagnostic('DERIVED_LABEL_READBACK_MISSING', str(path),
                          'Expected all source-identified custom labels saved and reopened in the native import')]
