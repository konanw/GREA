"""Python plans and assembles a native Unity Editor import candidate."""
from importlib.resources import files
from pathlib import Path
import json
import uuid
import re
from .. import __version__
from ..byte_budgets import GENERATED_DOCUMENT_NODES
from ..io import safe, inside, read, load, sha, encoded, new_output, finish, write_json, diagnostic, stage_document, stage_bytes, stage_manifest
from ..sources.compiled import fail
from ..normalize import is_centered_radial_fill, is_linear_sprite_fill
from ..layout import standard
from ..layout.standard import VERSION
from ..layout.standard import find_analysis
from grea.kernel.legacy_names import IDENTITY_SALT
from grea.kernel.unity_version import PROJECT_VERSION_TEXT, UGUI_VERSION, UNITY_EDITOR, UNITY_PROFILE

PROFILE = UNITY_PROFILE


def guid(namespace, identity):
    return uuid.uuid5(uuid.NAMESPACE_URL, f'{IDENTITY_SALT}/'+namespace+'/'+identity).hex


# The standard game framework packages every exported project carries (embedded, with their meta files); converted
# code and the Agents finishing it build on them. Its editor part compiles only where the project has URP.
FRAMEWORK_PACKAGES = ('com.grea.framework',)
# Unity multiplies two of these values, so each stays below the square root of the largest 32-bit float.
GEOMETRY_LIMIT = 1e18
GEOMETRY_DEFAULTS = {'position':(0,0,0),'scale':(1,1,1),'size':(0,0),'anchor':(.5,.5)}
# What the engine services assembly references from them: timers, key-value store, file save and audio voices.
FRAMEWORK_REFERENCES = ['Grea.Foundation.Contracts', 'Grea.Foundation.Runtime', 'Grea.Game.Contracts', 'Grea.Game.Runtime']


def embed_framework(out):
    from grea.common import package_root
    source = package_root() / 'tools/unity/framework/packages'
    for name in FRAMEWORK_PACKAGES:
        for path in sorted((source / name).rglob('*')):
            if path.is_symlink():
                raise ValueError('Framework package contains a symlink: ' + str(path))
            # The framework's own test assemblies need the Unity Test Framework, which game projects do not install.
            if path.relative_to(source / name).parts[0] in ('Tests', 'Tests.meta'):
                continue
            if path.is_file():
                target = out / 'Packages' / name / path.relative_to(source / name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())


def generated_meta(asset, namespace, identity):
    """Give a converter-owned asset a persistent identity before Unity first sees it."""
    meta = asset.with_name(asset.name + '.meta')
    if not meta.exists():
        meta.write_text('fileFormatVersion: 2\nguid: ' + guid(namespace, identity) + '\n', encoding='utf-8', newline='\n')


def texture_meta(uid):
    return ('fileFormatVersion: 2\nguid: '+uid+'\nTextureImporter:\n  serializedVersion: 13\n'
            '  externalObjects: {}\n  textureType: 0\n  textureShape: 1\n  alphaUsage: 1\n  alphaIsTransparency: 1\n')


def follow_assets(fields, resolve):
    """The authored fields of a component, with each asset named where it is found instead of where it was used."""
    return re.sub(r'(?<="assetId":)"(?:[^"\\]|\\.)*"', lambda match: json.dumps(resolve(json.loads(match[0])), ensure_ascii=False), fields)


def collapsed_texts(components, planned, saved):
    """Texts that the saved asset gives no room, although the source does. Their size follows the font, so a check that
    only accepts what the text measured would accept nothing as well."""
    for component in components:
        if component['type'] in ('cc.Label', 'cc.RichText') and (component.get('text') or '').strip():
            size, source = (saved.get(component['node']) or {}).get('size'), planned[component['node']].get('size')
            if size and source and any(now <= 0 < then for now, then in zip(size, source)):
                yield component


# UnityImporter.cs, LargestPicture.
LARGEST_PICTURE=8192


def picture_was_scaled(planned,saved):
    """Unity fitted a picture above its limit into it: the longer side has the limit, the rest keeps the proportion."""
    scale=LARGEST_PICTURE/max(planned['size'])
    pairs=[*zip(planned['size'],saved.get('size')or[],strict=False),*zip(planned['border'],saved.get('border')or[],strict=False)]
    return max(saved.get('size')or[0])==LARGEST_PICTURE and len(pairs)==6 and all(abs(before*scale-after)<=1 for before,after in pairs)


def widget_root_position(source, saved, flags):
    """The position to expect of a Prefab root that a Widget lays out.

    It takes its place from a parent the Prefab does not contain, so on the axes the Widget aligns the position is only
    where the stand-in parent has its pivot. The other axes, and the size, are still compared with the source."""
    saved = saved or source
    return [saved[axis] if axis < 2 and flags & (56, 7)[axis] else value for axis, value in enumerate(source)]


def widget_geometry_matches(widget, node, parent):
    if parent is None:
        return False
    left,bottom,right,top=widget['margins']
    size=[parent['size'][0]-left-right,parent['size'][1]-bottom-top]
    position=[left+node['anchor'][0]*size[0]-parent['anchor'][0]*parent['size'][0],
              bottom+node['anchor'][1]*size[1]-parent['anchor'][1]*parent['size'][1]]
    return (all(abs(a-b)<.001 for a,b in zip(size,node['size'])) and
            all(abs(a-b)<.001 for a,b in zip(position,node['position'])))


def layout_issues(layout,children):
    issues=[]
    if layout['layoutType']not in(1,2,3)or layout['resize']not in(0,1,2)or any(v!=int(v)for v in layout['padding']):
        issues.append(('LAYOUT_SUBSET_UNSUPPORTED','Native linear/flow layout requires known modes and integer padding'))
    if layout['layoutType']in(1,2)and any(any(v<0 for v in n['scale'][:2])for n in children):
        issues.append(('LAYOUT_NEGATIVE_SCALE_PENDING','Negative-scale linear pivots need a separate native bounds contract'))
    if layout['layoutType']==3 and(layout['startAxis']not in(0,1)or layout.get('constraint',0)not in(0,1,2)or type(layout.get('constraintCount',2))is not int or layout.get('constraintCount',2)<1):
        issues.append(('GRID_SUBSET_UNSUPPORTED','Unknown flow axis or row/column constraint'))
    if layout['resize']==2 and layout.get('affectedByScale')and any(0 in n['scale'][:2]for n in children):
        issues.append(('LAYOUT_ZERO_SCALE_PENDING','Child resizing cannot divide by a zero effective scale'))
    return issues


def grid_native_extent(layout,parent,children):
    import math
    children=[n for n in children if n['active']]
    if not children:return None,'EMPTY_LAYOUT_HANDOFF'
    if any(n['scale'][:2]!=[1,1] for n in children):return None,'GRID_SCALED_CHILD_HANDOFF'
    width,height=children[0]['size'];spacing_x,spacing_y=layout['spacingXY']
    if width<=0 or height<=0 or width+spacing_x<=0:return None,'GRID_CELL_GEOMETRY_HANDOFF'
    left,bottom,right,top=layout['padding']
    columns=max(1,math.floor((parent['size'][0]-left-right+spacing_x+.001)/(width+spacing_x)))
    rows=math.ceil(len(children)/columns)
    extent=bottom+top+height*rows+spacing_y*(rows-1)
    if abs(extent-parent['size'][1])>.001:return None,'GRID_CACHED_CONTAINER_HANDOFF'
    return extent,None


def linear_container_matches(layout, parent, children):
    axis=0 if layout['layoutType']==1 else 1
    children=[child for child in children if child['active']]
    before,after=((layout['padding'][0],layout['padding'][2]) if axis==0 else (layout['padding'][1],layout['padding'][3]))
    extent=before+after+sum(child['size'][axis] for child in children)+max(0,len(children)-1)*layout['spacingXY'][axis]
    return abs(extent-parent['size'][axis])<.001


def cross_axis_mapping(layout, parent, children):
    # Creator linear layouts leave the other axis untouched. uGUI drives both axes;
    # only a shared, representable alignment is safe to emit as a standard group.
    axis = 1 if layout['layoutType'] == 1 else 0
    children = [child for child in children if child['active']]
    before, after = ((layout['padding'][1], layout['padding'][3]) if axis == 1
                     else (layout['padding'][0], layout['padding'][2]))
    extent = parent['size'][axis]
    for scaled in (False, True):
        if scaled and any(child['scale'][axis] <= 0 for child in children):
            continue
        for alignment in (.5, 0., 1.):
            def matches(child):
                size = child['size'][axis] * (child['scale'][axis] if scaled else 1.)
                position = (-parent['anchor'][axis] * extent + before
                            + (extent - before - after - size) * alignment
                            + child['anchor'][axis] * size)
                return abs(position - child['position'][axis]) < .001
            if all(matches(child) for child in children):
                return dict(crossAxisScale=scaled, crossAxisAlignment=alignment)
    return None


def settle_repeated(components, diagnostics, toggle_rows=()):
    """A source node may hold the same component twice; a GameObject takes one. The first enabled one becomes native.
    A Toggle and a Button are both selectable, of which a GameObject also takes one: the Toggle stays."""
    toggles = {row['nodeSourceId']: row['sourceId'] for row in toggle_rows if row['kind'] == 'cc.Toggle' and not row.get('nativeBindingBlocked')}
    for c in components:
        if c['type'] == 'cc.Button' and c.get('convertible') and not c.get('nativeControl') and c['node'] in toggles:
            c['convertible'] = False
            diagnostics.append(diagnostic('SOURCE_COMPONENT_REPEATED',c['sourceId'],
                'The node already has a cc.Toggle that became native: '+toggles[c['node']],c['sourceId']))
    owners = {}
    for c in components:
        if c.get('convertible') and not c.get('nativeControl') and c['type'] in ('cc.Button','cc.Widget','cc.Mask','cc.Layout','cc.ScrollView','cc.BlockInputEvents'):
            owners.setdefault((c['node'],c['type']),[]).append(c)
    for rows in owners.values():
        keep = next((c for c in rows if c.get('enabled',True)),rows[0])
        for c in rows:
            if c is not keep:
                c['convertible'] = False
                diagnostics.append(diagnostic('SOURCE_COMPONENT_REPEATED',c['sourceId'],
                    'The node already has a '+c['type']+' that became native: '+keep['sourceId'],c['sourceId']))


def untrimmed_frames(ir):
    if ir.get('previewResourceSelection'):
        return {f['sourceId']for f in ir['spriteFrames']}
    """Untrimmed sprite variants exist only for Sprites that reference them (PROJECT-SPEC 5.4)."""
    aliases=ir.get('aliases',{})
    def resolve(value):
        seen=set()
        while value in aliases and value not in seen:seen.add(value);value=aliases[value]
        return value
    return {resolve(c['spriteFrame']) for c in ir['components'] if c['type']=='cc.Sprite' and c.get('spriteFrame') and c.get('trim',True) is False}


def plan(ir_path, namespace, output, bindings_path=None,animation_selection=None,layout=None,system_font_resolution=None,expected_system_font_resolution=None,static_font_generation=None,expected_static_font_generation=None,static_source_bundle=None,expected_static_source_bundle=None,*,package_engine_sources=None,native_controls=None):
    """``native_controls`` (a dict, optional ``classNames``/``builtinBases``) plans Creator 3.x controls for a project without the source runtime; see native_controls."""
    ir_path = safe(ir_path)
    ir = stage_document(ir_path)
    if ir.get('schemaVersion') != 1 or ir.get('sourceProfile') not in ('cocos-2.4.15-bundle','cocos-2.4.15-project','cocos-3.8.7-bundle','cocos-3.4.1-bundle','cocos-2.4.11-bundle','cocos-2.1.2-resource','generic-image-resources-v1','egret-custom-resource-plist-v1'):
        fail('UNSUPPORTED_IR', '$', 'Expected normalize schema 1')
    source_manifest = None
    mask_engine = None
    automatic_masks = (package_engine_sources is not None and ir['sourceProfile'] == 'cocos-2.4.15-bundle'
                       and any(c['type'] == 'cc.Mask' for c in ir['components']))
    if automatic_masks:
        from grea.recovery.prefab.prefab_sync_instances import load_verified_source_manifest
        from grea.recovery.prefab.static.prefab_static_mask_continuation import contract_available, prepare_package_masks
        source_manifest = load_verified_source_manifest(ir['sourceManifestPath'], ir['sourceManifestSha256'], ir['sourceProfile'])
        automatic_masks = contract_available(source_manifest, package_engine_sources)
    if automatic_masks:
        mask_engine = prepare_package_masks(ir, source_manifest, package_engine_sources)
    # Every other version keeps the clipping that the serialized fields state by themselves.
    declared_masks = (any(c['type'] == 'cc.Mask' for c in ir['components']) and not automatic_masks
                      and (ir['sourceProfile'] not in ('cocos-2.4.15-bundle', 'cocos-3.4.1-bundle') or source_manifest is not None))
    from grea.recovery.prefab.static.prefab_static_pipeline import ensure_static_fields
    ensure_static_fields(ir)
    from grea.recovery.prefab.prefab_richtext_pipeline import enrich as enrich_richtext
    enrich_richtext(ir)
    from grea.recovery.prefab.static.prefab_static_button import enrich as enrich_buttons
    enrich_buttons(ir)
    from grea.recovery.prefab.static.prefab_static_pipeline import enrich_declarations
    enrich_declarations(ir,static_source_bundle,expected_static_source_bundle)
    source_files = stage_manifest(ir_path.parent)['files']
    expected = {f['path']: f['sha256'] for f in source_files}
    diagnostics = list(ir['diagnostics'])
    for node in ir['nodes']:
        if node.get('sourceUITransformEnabled')is False:
            diagnostics.append(dict(code='SOURCE_UI_TRANSFORM_LIFECYCLE_UNSUPPORTED',sourceId=node['sourceId'],severity='warning',message='Source disabled UITransform geometry is retained; Unity RectTransform has no enabled state and source parent-change listener lifecycle needs manual review'))
    binding_receipt=None;label_bindings={};animation_bindings=[]
    if bindings_path:
        raw=read(bindings_path);binding=load(raw)
        if binding.get('sourceManifestSha256')!=ir['sourceManifestSha256']:
            fail('BINDING_SOURCE_MISMATCH',str(bindings_path),'Binding targets a different source manifest')
        evidence={x['sha256']:x for x in ir.get('evidenceFiles',[])}
        if binding.get('evidenceSha256') not in evidence:
            fail('BINDING_EVIDENCE_MISSING',str(bindings_path),'Explicit inspect evidence hash is required')
        offset,length=binding.get('offset'),binding.get('bytes')
        if type(offset) is not int or type(length) is not int or offset<0 or length<=0 or offset+length>evidence[binding['evidenceSha256']]['bytes']:
            fail('BINDING_EVIDENCE_RANGE',str(bindings_path),'Evidence byte range is invalid')
        for item in binding.get('labelFonts',[]):
            if type(item.get('syntheticBold',False)) is not bool or not isinstance(item.get('font'),str):
                fail('INVALID_FONT_BINDING',str(bindings_path),'Font identity and syntheticBold must be typed')
            if item['component'] in label_bindings:fail('DUPLICATE_BINDING',item['component'],'Duplicate component binding')
            label_bindings[item['component']]=item
        known_ids={c['sourceId'] for c in ir['components'] if c['type']=='cc.Label'}
        if set(label_bindings)-known_ids:fail('UNKNOWN_BINDING_COMPONENT',str(bindings_path),'Binding references unknown Label')
        animation_bindings=binding.get('animationBindings',[])
        binding_receipt=dict(sha256=sha(raw),**binding)
        diagnostics=[d for d in diagnostics if not (d.get('sourceId') in label_bindings and d['message'].startswith('system font requires'))]
    from ..layout import LayoutPlanner
    overrides,overrides_sha=layout or ({},None)
    naming=LayoutPlanner('unity',ir.get('sourceNames'),overrides)
    untrimmed=untrimmed_frames(ir);suffix=lambda relative:Path(relative).suffix.lower()
    naming.reserve([(f['sourceId'],'sprite',suffix(f['image']),'',None,None) for f in ir['spriteFrames']]
        +[(f['sourceId']+'@original','sprite',suffix(f['originalImage']),'',None,None) for f in ir['spriteFrames'] if f['sourceId'] in untrimmed]
        +[(a['sourceId'],a['kind'],suffix(a['path']),'',None,None) for a in ir['assets']]
        +[(a['sourceId'],'font-asset','.asset','',None,None) for a in ir['assets'] if a['kind']=='cc.TTFFont']
        +[r for f in ir.get('bitmapFonts',[]) for r in ((f['sourceId']+'@atlas','bitmap-atlas',suffix(f['atlasImage']),'',None,None),(f['sourceId'],'font-asset','.asset','',None,None))])
    textures, copies = [], []
    def resource(relative, identity, role, kind):
        source = inside(ir_path.parent, relative)
        if relative not in expected or sha(read(source)) != expected[relative]:
            fail('SOURCE_CHANGED', relative, 'Normalized asset differs from output manifest')
        target = naming.path(identity,kind,source.suffix.lower())
        copies.append(dict(source=relative,target=target,sha256=expected[relative],sourceId=identity,role=role,
                           guid=guid(namespace,identity)))
        return target
    for frame in ir['spriteFrames']:
        sid = frame['sourceId']
        left,top,right,bottom = frame['capInsets']
        textures.append(dict(id=sid, path=resource(frame['image'],sid,'sprite','sprite'),
                             border=[left,bottom,right,top], size=frame['rect'][2:4],
                             originalSize=frame['originalSize'],offset=frame['offset']))
        if sid in untrimmed:
            textures.append(dict(id=sid+'@original',path=resource(frame['originalImage'],sid+'@original','sprite','sprite'),
                                 border=[left,bottom,right,top] if frame['rect'][2:4]==frame['originalSize'] and all(v==0 for v in frame['offset']) else [0,0,0,0],
                                 size=frame['originalSize'],originalSize=frame['originalSize'],offset=[0,0]))
    assets=[]
    for asset in ir['assets']:
        item=dict(id=asset['sourceId'],kind=asset['kind'],path=resource(asset['path'],asset['sourceId'],'native',asset['kind']),fontCoverage=asset.get('fontCoverage'))
        if asset['kind']=='cc.TTFFont':item['fontAssetPath']=naming.path(asset['sourceId'],'font-asset','.asset')
        assets.append(item)
    bitmap_fonts=[]
    for font in ir.get('bitmapFonts',[]):
        item={k:v for k,v in font.items() if k!='atlasImage'}
        item['id']=font['sourceId']
        item['atlasGuid']=guid(namespace,font['sourceId']+'@atlas')
        item['path']=resource(font['atlasImage'],font['sourceId']+'@atlas','bitmap-atlas','bitmap-atlas')
        item['fontPath']=naming.path(font['sourceId'],'font-asset','.asset')
        bitmap_fonts.append(item)
    resource_ids = {a['id'] for a in assets if a['kind']=='cc.TTFFont'}|{f['id'] for f in bitmap_fonts}
    system_font_binding=None;system_label_bindings={}
    if bool(system_font_resolution)!=bool(expected_system_font_resolution):
        fail('SYSTEM_FONT_RECEIPT_PIN_REQUIRED',str(ir_path),'Resolution receipt and expected SHA must be supplied together')
    if system_font_resolution:
        from grea.recovery.prefab.prefab_system_fonts import prepare as prepare_system_fonts
        prepared=prepare_system_fonts(ir,sha(stage_bytes(ir_path)),system_font_resolution,expected_system_font_resolution)
        if prepared.status!='prepared':fail('SYSTEM_FONT_BINDING_NOT_READY',str(system_font_resolution),prepared.record.get('reason','Invalid font receipt'))
        system_font_binding=prepared.record
        system_label_bindings={b['sourceLabelId']:b for b in prepared.record['labelBindings']}
        # Projected Label subclasses exist only in native-control mode, from the same class scan.
        native_label_types={t for t,base in ((native_controls or {}).get('builtinBases') or {}).items() if base=='cc.Label'}
        if not set(prepared.record['systemFonts'].get('labelTypes',[]))<=native_label_types:
            fail('SYSTEM_FONT_LABEL_TYPES_MISMATCH',str(system_font_resolution),'Font receipt counts Label subclasses this plan does not project')
        if set(system_label_bindings)&set(label_bindings):fail('SYSTEM_FONT_BINDING_CONFLICT',str(ir_path),'Multiple font policies target the same Label')
        resource_ids.update(f['assetId']for f in prepared.record['systemFonts']['fonts'])
    sprite_ids = {s['id'] for s in textures}
    nodes = ir['nodes']
    node_ids = {n['sourceId'] for n in nodes}
    if len(node_ids) != len(nodes):
        fail('DUPLICATE_NODE','$','Duplicate node identities')
    by_node={n['sourceId']:n for n in nodes}
    for n in nodes:
        for field,default in GEOMETRY_DEFAULTS.items():
            if any(not abs(v)<=GEOMETRY_LIMIT for v in n[field]):
                diagnostics.append(diagnostic('SOURCE_GEOMETRY_OUT_OF_RANGE',n['sourceId'],
                    f'{field} {n[field]} does not fit a 32-bit float; the default is used',n['sourceId']))
                n[field]=[v if abs(v)<=GEOMETRY_LIMIT else d for v,d in zip(n[field],default)]
        if len(n['children'])!=len(set(n['children'])):
            fail('INVALID_NODE_GRAPH',n['sourceId'],'Duplicate child reference')
        for child in n['children']:
            if child not in by_node or by_node[child]['parent']!=n['sourceId']:
                fail('INVALID_NODE_GRAPH',n['sourceId'],'Child missing or parent does not agree')
        if n['parent'] in by_node and n['sourceId'] not in by_node[n['parent']]['children']:
            fail('INVALID_NODE_GRAPH',n['sourceId'],'Parent does not list child')
        if n['parent'] and n['parent'] not in node_ids:
            diagnostics.append(diagnostic('MISSING_PARENT',n['sourceId'],'Parent not present in IR',n['sourceId']))
        if n['size'][0] <= 0 or n['size'][1] <= 0:
            diagnostics.append(diagnostic('ZERO_SIZE_NODE',n['sourceId'],'Node needs visibility/layout review',n['sourceId']))
        seen=set();cursor=n
        while cursor.get('parent') in node_ids:
            if cursor['sourceId'] in seen:
                fail('NODE_CYCLE',n['sourceId'],'Parent cycle')
            seen.add(cursor['sourceId']);cursor=by_node[cursor['parent']]
    native_types={'cc.Sprite','cc.Label','cc.Widget','cc.Mask','cc.ScrollView','cc.Layout','cc.Button','cc.BlockInputEvents','cc.LabelOutline','cc.ProgressBar'}
    native_materials={f['sourceId'] for f in ir.get('materials',[]) if f['nativeRole']=='standard-ugui'}
    from grea.recovery.prefab import prefab_material_pipeline as material_pipeline
    material_profile,material_gaps=material_pipeline.discover(ir,ir_path)
    identity_label_materials = material_pipeline.identity_label_materials(ir)
    diagnostics.extend(material_gaps)
    def resolve_id(value):
        seen=set()
        while value in ir.get('aliases',{}):
            if value in seen:fail('REDIRECT_CYCLE',value,'IR alias cycle')
            seen.add(value);value=ir['aliases'][value]
        return value
    native=None
    if native_controls is not None:
        from . import native_controls as native_plan
        native=native_plan.Context(ir,node_ids,sprite_ids,resource_ids,assets,resolve_id,native_controls)
    sprite_effects,effect_gaps={},{}
    if native:
        # Native mode has no source renderer: translate the 2D effects the sprites use.
        custom={resolve_id(m) for c in ir['components'] if c['type']=='cc.Sprite' for m in c.get('materials',[])}-native_materials
        if custom and ir.get('sourceManifestPath'):
            from ..shader import creator3_sprite_effects
            source_assets=load(stage_bytes(Path(ir['sourceManifestPath'])),max_nodes=GENERATED_DOCUMENT_NODES)['assets']
            sprite_effects,effect_gaps=creator3_sprite_effects.plan(source_assets,custom,namespace)
    components=[]
    for c in ir['components']:
        entry=dict(c)
        if native and c['type'] in native.builtin_bases:
            # The script class extends a built-in: its serialized base fields become the native component.
            entry,base_gaps=native_plan.project_builtin_base(c,native.builtin_bases[c['type']],native)
            for message in base_gaps:diagnostics.append(diagnostic('NATIVE_CONTROL_GAP',c['sourceId'],message,c['sourceId']))
        if c['sourceId'] in system_label_bindings:
            bind=system_label_bindings[c['sourceId']]
            entry.update(sourceFont=c.get('font'),font=bind['nativeFontAssetId'],nativeSystemFontBinding=bind)
            diagnostics.append(diagnostic('SYSTEM_FONT_PLATFORM_UNVERIFIED',c['sourceId'],'Explicit macOS font resolution; source OS and visual equivalence remain unverified',c['sourceId']))
        if c['sourceId'] in label_bindings:
            bind=label_bindings[c['sourceId']]
            if c.get('font') is not None:fail('BINDING_REPLACES_EXPLICIT_FONT',c['sourceId'],'Only absent system-font references may be source-bound')
            entry['font']=bind['font']
            entry['bold']=bind.get('syntheticBold',False)
        for field in ('spriteFrame','font'):
            value=entry.get(field);seen=set()
            while value in ir.get('aliases',{}):
                if value in seen:fail('REDIRECT_CYCLE',value,'IR alias cycle')
                seen.add(value);value=ir['aliases'][value]
            if field in entry:entry[field]=value
        c=entry
        entry['convertible']=c['type'] in native_types and c['node'] in node_ids
        entry['nativeId']=guid(namespace,c['sourceId'])
        from grea.recovery.prefab.prefab_target_behaviors import binding as behavior_binding
        native_behavior=behavior_binding(c,'unity',namespace)
        if native_behavior is not None:
            entry.update(behaviorBinding=native_behavior,nativeType=native_behavior['typeName'],
                         convertible=c['node'] in node_ids and not c.get('materials'))
            diagnostics.append(diagnostic('BEHAVIOR_RUNTIME_UNVERIFIED',c['sourceId'],'Source-bound native script/fields; behavioral gaps and runtime checks remain',c['sourceId']))
            components.append(entry);continue
        if native and native_plan.plan(entry,native,diagnostics):
            components.append(entry);continue
        if c.get('supported') is False and not (native and c.get('sourceScriptType')):
            entry['convertible']=False
            diagnostics.append(diagnostic('SOURCE_COMPONENT_PROFILE_HANDOFF',c['sourceId'],'Source component semantics are not implemented for this profile',c['sourceId']))
            components.append(entry);continue
        if c.get('sourceControlProfile') and not native:
            # Default (source-runtime) mode: native uGUI controls would duplicate the source runtime's input handling.
            entry['convertible']=False
            diagnostics.append(diagnostic('SOURCE_COMPONENT_PROFILE_HANDOFF',c['sourceId'],'Creator 3.x control projection is not yet verified as native Unity controls',c['sourceId']))
            components.append(entry);continue
        if automatic_masks and c['type'] == 'cc.Mask':
            # Package preflight has already proved this mask's shape and source material.
            entry['nativeType'] = 'UnityEngine.UI.Mask'
            components.append(entry)
            continue
        if declared_masks and c['type'] == 'cc.Mask':
            if c['maskType'] == 0 and c['inverted'] is False:
                entry['nativeType'] = 'UnityEngine.UI.RectMask2D'
            else:
                entry['convertible'] = False
                diagnostics.append(diagnostic('MASK_SUBSET_UNSUPPORTED',c['sourceId'],'Only non-inverted rectangular mask supported',c['sourceId']))
            components.append(entry)
            continue

        if material_pipeline.supported_component(c,material_profile,resolve_id):
            entry['nativeMaterialSourceId']=material_profile['spec']['materialSourceId']
        elif (material_pipeline.identity_text_component(c,material_profile,resolve_id)
              or c['type'] in ('cc.Label', 'cc.RichText') and len(c.get('materials', [])) == 1
              and c['materials'][0] in identity_label_materials):
            entry['nativeTextMaterialIdentitySourceId']=resolve_id(c['materials'][0])
            entry['nativeTextMaterialPolicy']='source-proven-identity-default-only'
        elif c['type']=='cc.Sprite' and len(c.get('materials',[]))==1 and resolve_id(c['materials'][0]) in sprite_effects:
            entry['spriteMaterialPath']=sprite_effects[resolve_id(c['materials'][0])]['materialPath']
        elif any(resolve_id(mat) not in native_materials for mat in c.get('materials',[])):
            entry['convertible']=False
            reasons=sorted({effect_gaps[resolve_id(mat)] for mat in c['materials'] if resolve_id(mat) in effect_gaps})
            diagnostics.append(diagnostic('CUSTOM_MATERIAL_HANDOFF',c['sourceId'],'Material is not recognized standard UI texture'+(': '+'; '.join(reasons) if reasons else ''),c['sourceId']))
        if c['type']=='cc.Sprite':
            frame=next((t for t in textures if t['id']==c.get('spriteFrame')),None)
            # Zero fill draws no pixels. Nonempty fills require identical source and packed bounds.
            supported_fill = ((is_linear_sprite_fill(c) or is_centered_radial_fill(c)) and frame and
                              (c['fillRange'] == 0 or
                               (frame['size'] == frame['originalSize'] and frame['offset'] == [0, 0])))
            if (c.get('spriteFrame') is not None and c.get('spriteFrame') not in sprite_ids
                    or (c['mode'] not in (0, 1, 2) and not supported_fill)):
                entry['convertible']=False
                diagnostics.append(diagnostic('SPRITE_NOT_CONVERTIBLE',c['sourceId'],'Missing frame or unsupported mode',c['sourceId']))
            if c.get('spriteFrame') is None:
                entry['needsSpriteBinding']=True
                diagnostics.append(diagnostic('SOURCE_SPRITE_UNBOUND',c['sourceId'],'Source Sprite has no frame; native Image is disabled until AI binds an actual Sprite and enables it',c['sourceId']))
            untrimmed_identity=bool(frame and frame['size']==frame['originalSize'] and frame['offset']==[0,0])
            if not c.get('trim',True) and c['mode'] in (1,2) and untrimmed_identity:
                entry['untrimmedGeometryPolicy']='identity-full-frame-zero-offset'
            if not c.get('trim',True) and c['mode'] in (1,2) and not untrimmed_identity:
                if ir.get('sourceProfile') == 'cocos-2.4.15-bundle' and frame:
                    # Creator 2.4 sliced/tiled assemblers consume frame UVs and
                    # insets regardless of the simple-sprite trim switch.
                    entry['untrimmedGeometryPolicy'] = 'creator24-packed-frame-insets'
                else:
                    entry['convertible']=False
                    diagnostics.append(diagnostic('SLICED_UNTRIMMED_UNSUPPORTED',c['sourceId'],'Needs Cocos size-mode evidence',c['sourceId']))
        elif c['type']=='cc.Label':
            entry['nativeTextStylePolicy']='tmp-font-style-flags-v1'
            if c.get('font') not in resource_ids:
                entry['convertible']=False
                diagnostics.append(diagnostic('FONT_NOT_CONVERTIBLE',c['sourceId'],'No imported matching font; no fallback text',c['sourceId']))
            ttf=next((a for a in assets if a['id']==c.get('font') and a.get('fontCoverage')),None)
            if ttf:
                from ..assets.ttf import missing
                absent=missing(ttf['fontCoverage'],c['text'])
                if absent:
                    entry['convertible']=False
                    diagnostics.append(diagnostic('SOURCE_FONT_GLYPHS_MISSING',c['sourceId'],'Original TTF lacks codepoints: '+str(absent),c['sourceId']))
            font=next((f for f in bitmap_fonts if f['id']==c.get('font')),None)
            entry['bitmapLabel']=bool(font)
            if font:
                from ..assets.bitmap import single_line
                try:
                    entry['sourceBold']=entry.get('bold',False)
                    entry['bold']=False
                    entry['bitmapProbe']=single_line(font,c['text'],c['fontSize'],c.get('spacing',0))
                    codepoints=list(map(ord,c['text']))
                    actual_pairs={(codepoints[i],codepoints[i+1]) for i in range(len(codepoints)-1)}
                    if c['fontSize']!=font['pointSize'] and any((k['first'],k['second']) in actual_pairs and k['advance'] for k in font['kernings']):
                        fail('BITMAP_KERNING_SCALE_UNSUPPORTED',c['sourceId'],'Source pair offsets are unscaled, native TMP scales font features; this text needs a reviewed font variant')
                except ValueError as error:
                    entry['convertible']=False
                    diagnostics.append(diagnostic(getattr(error,'code','BITMAP_LAYOUT_UNSUPPORTED'),c['sourceId'],str(error),c['sourceId']))
            if c.get('overflow')not in(0,1,2,3):entry['convertible']=False
            entry['presentationPolicy']='native-tmp-sizing-v1'
            diagnostics.append(diagnostic('LABEL_METRICS_NOT_VERIFIED',c['sourceId'],'TMP line metrics need engine/reference comparison',c['sourceId']))
        elif c['type']=='cc.Widget':
            node=by_node.get(c['node'],{})
            entry.setdefault('center',[0,0]);entry.setdefault('centerAbsolute',[True,True])
            flags=c['flags'];horizontal=flags&56;vertical=flags&7
            invalid=(flags&~63 or horizontal in(24,48,56)or vertical in(3,6,7)or c.get('alignMode',1)not in(0,1,2))
            if invalid or c.get('target')not in(None,node.get('parent'))or (ir.get('sourceProfile')!='cocos-2.4.15-bundle' and node.get('scale',[1,1])[:2]!=[1,1]) or node.get('rotation')!=[0,0,0,1]:
                entry['convertible']=False
                diagnostics.append(diagnostic('WIDGET_CONTEXT_UNSUPPORTED',c['sourceId'],'Requires parent-relative target, valid edge/center flags and supported local transform',c['sourceId']))
            if flags and node.get('parent')not in by_node:
                entry['externalParentContext']='candidate-design-root'
                diagnostics.append(diagnostic('WIDGET_EXTERNAL_PARENT_CONTEXT',c['sourceId'],'Prefab root keeps native constraints for its future parent; the candidate Scene uses its declared design root, not a recovered original game viewport',c['sourceId']))
            entry['presentationPolicy']='native-rect-constraints-v1'
        elif c['type']=='cc.Mask':
            if c['maskType']!=0 or c['inverted']:
                entry['convertible']=False
                diagnostics.append(diagnostic('MASK_SUBSET_UNSUPPORTED',c['sourceId'],'Only non-inverted rectangular mask supported',c['sourceId']))
            elif ir['sourceProfile'] == 'cocos-3.4.1-bundle':
                entry['nativeType'] = 'UnityEngine.UI.RectMask2D'
        elif c['type']=='cc.ScrollView':
            if c['content'] not in node_ids or by_node[c['content']].get('parent') not in node_ids:
                entry['convertible']=False
                diagnostics.append(diagnostic('SCROLL_SUBSET_UNSUPPORTED',c['sourceId'],'Native content and viewport must both resolve',c['sourceId']))
            entry['staticNativeBinding']=True;entry['dynamicScrollingVerified']=False
            diagnostics.append(diagnostic('SCROLL_PHYSICS_NOT_VERIFIED',c['sourceId'],'Native axes/content/viewport retained for static recovery; drag and inertia remain unverified',c['sourceId']))
        elif c['type']=='cc.Layout':
            children=[by_node[k]for k in by_node[c['node']]['children']]
            for code,message in layout_issues(c,children):
                entry['convertible']=False;diagnostics.append(diagnostic(code,c['sourceId'],message,c['sourceId']))
            entry.setdefault('alignCross',False);entry.setdefault('affectedByScale',False)
            entry['presentationPolicy']='unity-layout-components-v2'if c['layoutType']==3 else'native-linear-layout-v1'
            if c['layoutType']==3 and entry['convertible']:
                from grea.recovery.editor.native_layout_patch import classify
                try:
                    choice=classify(c,by_node[c['node']],children,c['cellSize']if c.get('cellSizeFromSource')else None)
                    entry['nativeLayoutMode']=choice['mode'];entry['nativeCellSize']=choice['cellSize']or[]
                except ValueError as error:
                    entry['convertible']=False
                    diagnostics.append(diagnostic('NATIVE_GRID_REVIEW_REQUIRED',c['sourceId'],'Authored rectangles retained; no source layout runtime emitted: '+str(error),c['sourceId']))
        elif c['type']=='cc.Button':
            static_color=c.get('staticButtonBinding',{}).get('renderReady') and c.get('target') in (node_ids|{None})
            if not static_color and (c['transition'] not in (0,3) or c['target'] not in (None,c['node'])):
                entry['convertible']=False
                diagnostics.append(diagnostic('BUTTON_SUBSET_UNSUPPORTED',c['sourceId'],'Only self-targeted none/scale transitions supported',c['sourceId']))
            if c['events']:
                diagnostics.append(diagnostic('BUTTON_BUSINESS_UNBOUND',c['sourceId'],'Native Button generated; original handlers remain AI work: '+','.join(e.get('handler') or '?' for e in c['events']),c['sourceId']))
        elif c['type']=='cc.LabelOutline':
            label=next((x for x in ir['components'] if x['node']==c['node'] and (x['type']=='cc.Label' or native and native.builtin_bases.get(x['type'])=='cc.Label')),None)
            if not label:entry['convertible']=False
            diagnostics.append(diagnostic('OUTLINE_METRICS_NOT_VERIFIED',c['sourceId'],'Bitmap outline is baked; TTF outline width needs actual pixel comparison',c['sourceId']))
        if not entry['convertible']:
            diagnostics.append(diagnostic('COMPONENT_HANDOFF',c['sourceId'],'Native mapping unavailable for '+str(c['type']),c['sourceId']))
        components.append(entry)
    for c in components:
        if c['type']=='cc.LabelOutline' and c['convertible'] and not any(x['type']=='cc.Label' and x['node']==c['node'] and x['convertible'] for x in components):
            c['convertible']=False
            diagnostics.append(diagnostic('MISSING_OUTLINE_LABEL',c['sourceId'],'Label dependency could not be converted',c['sourceId']))
    # Editor-created controllers/materials are named by owning prefab module and node, never by GUID (PROJECT-SPEC 5.5).
    def owned(component,tail):
        asset=component['node'].split('#',1)[0];meta=dict(ir.get('sourceNames',{}).get(asset,{}))
        logical=meta.get('logicalPath') or '';parent,_,owner=logical.rpartition('/')
        meta.update(sourceId=component['sourceId'],logicalPath=(parent+'/' if parent else '')+str(by_node.get(component['node'],{}).get('name') or 'node')+tail)
        return meta,owner or None
    if native:native_plan.settle_shared_selectables(components,diagnostics)
    native_assets=[(c,'controller','.controller','_button') if c['type'] in ('cc.Button','cc.Toggle')
                   else (c,'controller','.controller','_animation') if c['type']=='cc.Animation' else (c,'material','.mat','_outline') for c in components
                   if c['convertible'] and (c['type']=='cc.Button' and c.get('transition')==3
                                            and not (c.get('nativeControl') or {}).get('scaleTarget')
                                            or native and c['type']=='cc.Toggle' and c.get('transition')==3
                                            and not (c.get('nativeControl') or {}).get('scaleTarget') or c['type']=='cc.LabelOutline'
                                            or native and c['type']=='cc.Animation' and (c.get('nativeControl') or {}).get('kind')=='animation')]
    naming.reserve([(c['sourceId'],kind,suffix,'',*owned(c,tail)) for c,kind,suffix,tail in native_assets])
    for c,kind,suffix,tail in native_assets:
        c['controllerPath' if kind=='controller' else 'materialPath']=naming.path(c['sourceId'],kind,suffix,metadata=owned(c,tail)[0])
        if kind=='controller' and c['type']!='cc.Animation':
            for state in ('normal','pressed'):
                c[state+'ClipPath']=naming.derived_path(c['sourceId']+'@'+state,c['controllerPath'],'_'+state,'.anim')
    from .common import reject_layout_conflicts
    diagnostics.extend(reject_layout_conflicts(components))
    from .progress import configure_progress
    diagnostics.extend(configure_progress(components,by_node))
    from ..assets.animation import plan_clips
    animations,animation_gaps=plan_clips(ir,namespace,PROFILE,animation_selection,naming,
                                        runtime_bindings=animation_bindings,native_components=components)
    if animation_selection:
        unselected={c['sourceId'] for c in ir.get('animationClips',[]) if c['sourceId'] not in animation_selection}
        diagnostics=[d for d in diagnostics if d.get('sourceId') not in unselected]
    diagnostics.extend(animation_gaps)
    from .prefabs import plan_prefabs
    source_prefabs,prefab_gaps=plan_prefabs(ir,components)
    naming.reserve([(prefab['sourceId'],'prefab','.prefab','',None,None) for prefab in source_prefabs])
    for prefab in source_prefabs:prefab['path']=naming.path(prefab['sourceId'],'prefab','.prefab')
    diagnostics.extend(prefab_gaps)
    out = new_output(output,[ir_path.parent])
    static_font_inputs=None
    if bool(static_font_generation)!=bool(expected_static_font_generation):
        fail('STATIC_FONT_INPUTS_PAIR','fonts','Generation receipt and expected SHA are required together')
    if static_font_generation:
        if not system_font_binding:fail('STATIC_FONT_RESOLUTION_REQUIRED','fonts','Static inputs require an explicit resolved font binding')
        from grea.recovery.prefab.prefab_system_fonts import prepare_static_inputs
        staged=prepare_static_inputs(static_font_generation,expected_static_font_generation,system_font_binding,out)
        if staged.status!='staged':fail('STATIC_FONT_INPUTS_INVALID','fonts',staged.record.get('reason','Staging failed'))
        static_font_inputs=staged.record
    elif system_font_binding and any(f.get('populationMode')=='StaticSDFRequired'for f in system_font_binding['systemFonts']['fonts']):
        fail('STATIC_FONT_INPUTS_REQUIRED','fonts','Resolved static face requires an explicit pinned generation receipt')
    (out/'resources').mkdir()
    for copy in copies:
        target = out/'resources'/(sha(copy['target'].encode())[:24]+Path(copy['target']).suffix)
        target.write_bytes(read(inside(ir_path.parent,copy['source'])))
        copy['source']='resources/'+target.name
    from .common import native_color_nodes
    nodes=native_color_nodes(nodes,components)
    for node in nodes:
        if node.get('sourceGeometryProfile'):
            diagnostics.append(diagnostic('COCOS3_UNITY_LAYER_HANDOFF',node['sourceId'],'Original layer bits retained as provenance; native uGUI uses target UI layer 5, source camera visibility is pending',node['sourceId']))
    from grea.recovery.prefab.prefab_target_behaviors import prepare as prepare_behaviors
    behavior_scripts=prepare_behaviors(ir,ir_path.parent,'unity',namespace,out)
    from grea.recovery.prefab.static.prefab_static_carriers import prepare as prepare_static
    snapshots=[c for c in components if c.get('staticFieldSnapshot')]
    native_classes=None
    native_gaps=[]
    if package_engine_sources is not None and ir['sourceProfile']=='cocos-2.4.15-bundle':
        # Source classes whose whole field chain is typed get one readable component that owns the fields.
        from grea.recovery.code.js.class_shapes import export_plan
        native_gaps=[]
        # Methods serialized data calls by name: a class with one keeps its prototype in the host.
        dispatched={e['function'] for clip in ir.get('animationClips',[]) for e in clip.get('events',[]) if isinstance(e.get('function'),str)}
        dispatched|={e['handler'] for c in components for e in (c.get('events') or []) if isinstance(e,dict) and isinstance(e.get('handler'),str)}
        native_classes=export_plan(package_engine_sources,[c['staticFieldSnapshot'] for c in snapshots],native_gaps,frozenset(dispatched))
        diagnostics.extend(diagnostic('SOURCE_CLASSES_NOT_CONVERTED',gap['sourceSha256'],
            'The classes of this script have no Unity components of their own: '+reason['message'])
            for gap in native_gaps for reason in gap['reasons'] if reason['kind']=='source_not_converted')
    static_fields=prepare_static(snapshots, 'unity', 'Grea.StaticFields.N'+sha(namespace.encode())[:12], out, native=native_classes)
    for c in components:
        if c['sourceId'] in static_fields['bindings']:c['staticFieldBinding']=static_fields['bindings'][c['sourceId']]

    if native:native_plan.settle_shared_nodes(components,diagnostics)
    material_binding=material_pipeline.prepare(material_profile,'unity',out)
    if material_binding:
        material_binding['spec']['spriteBindings']=[dict(sourceId=c['sourceId'])for c in components if c.get('convertible')and c.get('nativeMaterialSourceId')]
    result=dict(schemaVersion=1,toolVersion=__version__,targetProfile=PROFILE,namespace=namespace,projectLayout=VERSION,layoutOverridesSha256=overrides_sha,
                staticFieldScripts=static_fields['scripts'],nativeClassOwners=static_fields['nativeOwners'],nativeClassGaps=native_gaps,behaviorScripts=behavior_scripts,systemFontBinding=system_font_binding,staticFontInputs=static_font_inputs,materialBinding=material_binding,
                sourcePrefabs=source_prefabs,naming=naming.report(),
                scopeMode=ir.get('scopeMode','asset-selection'),sourceProfile=ir['sourceProfile'],
                sourceIrSha256=sha(stage_bytes(ir_path)),sourceManifestPath=ir.get('sourceManifestPath'),sourceManifestSha256=ir['sourceManifestSha256'],
                sourceRoots=ir.get('sourceRoots',{}),sourceLocations=ir.get('sourceLocations',{}),designSize=[750,1334],pixelsPerUnit=100,
                textures=textures,assets=assets,bitmapFonts=bitmap_fonts,animations=animations,bindings=binding_receipt,nodes=nodes,components=components,copies=copies,
                diagnostics=diagnostics,galleryOnly=not bool(nodes),editorValidation='not_run')
    if native:result['nativeControls']=native_plan.summary(components)
    if sprite_effects:result['spriteEffects']=[sprite_effects[k] for k in sorted(sprite_effects)]
    if any(c['type']in('cc.Toggle','cc.ToggleContainer') and not c.get('nativeControl') for c in components):
        from grea.recovery.prefab.static.prefab_static_toggle import prepare as prepare_toggle
        toggle=prepare_toggle(ir['sourceManifestPath'],result,'unity',out/'toggle-source')
        result['toggleBinding']={**toggle,'bindings':list(toggle['bindings'].values())}
        result['diagnostics'].extend(toggle['diagnostics'])
        for c in components:
            if c['sourceId']in toggle['bindings']:
                c['convertible']=toggle['bindings'][c['sourceId']]['staticComplete']
                c['nativeType']=c['type'];c['staticToggleBinding']=True
    settle_repeated(components,diagnostics,(result.get('toggleBinding')or{}).get('bindings',()))
    for c in components:
        if c.get('nativeSourceFields'):c['nativeSourceFields']=follow_assets(c['nativeSourceFields'],resolve_id)
    if not native:
        # Native mode plans every component itself; here the compatibility code or these substitutes show the rest.
        from . import substitutes
        from grea.recovery.pipeline.creator_spine43 import provider as spine_provider
        substitutes.plan(components,resolve_id,sprite_ids,spine_provider() is not None)
    from .prefabs import native_relationships
    allow_flattened=ir['sourceProfile'] in ('cocos-3.4.1-bundle','cocos-3.8.7-bundle') and ir.get('scopeMode')=='whole-input'
    result['sourcePrefabs'],result['prefabInstances']=native_relationships(ir,source_prefabs,components,
        flattened_gaps=diagnostics if allow_flattened else None)
    if ir.get('sourceProfile') in ('cocos-2.4.15-bundle','cocos-2.4.15-project'):
        from grea.recovery.prefab.prefab_sync_instances import load_verified_source_manifest, bind_sync_prefab_instances, needs_sync_prefab_binding, SyncPrefabError
        if needs_sync_prefab_binding(result):
            try:
                if source_manifest is None:
                    source_manifest=load_verified_source_manifest(ir.get('sourceManifestPath'),ir.get('sourceManifestSha256'),ir.get('sourceProfile'))
                result=bind_sync_prefab_instances(result,source_manifest,source_ir=ir,source_profile=ir.get('sourceProfile'))
            except SyncPrefabError as error:
                fail(error.code,error.where,error.detail)
    from grea.recovery.prefab.static.prefab_static_asset_dependencies import plan_source_prefab_dependencies, PrefabDependencyError
    try:
        dependencies=plan_source_prefab_dependencies(result)
    except PrefabDependencyError as error:
        fail(error.code,'sourcePrefabs',str(error.details))
    result['staticPrefabAssetDependencies']=dependencies
    prefab_by_id={row['sourceId']:row for row in result.get('sourcePrefabs',[])}
    result['sourcePrefabs']=[prefab_by_id[sid] for sid in dependencies['order']]
    result['diagnostics'].extend(diagnostic('STATIC_PREFAB_DEPENDENCY_GAP',row.get('owner')or'sourcePrefabs',str(row)) for row in dependencies['gaps'])
    from grea.recovery.prefab.static.prefab_static_button_targets import apply as apply_button_targets
    apply_button_targets(result)
    if ir.get('excludedMaskGraphs'):
        result['excludedMaskGraphs'] = ir['excludedMaskGraphs']
    if declared_masks:
        result['declaredMasks'] = True
    if automatic_masks and any(c['type'] == 'cc.Mask' for c in result['components']):
        from grea.recovery.prefab.static.prefab_static_mask_continuation import package_contract
        result['staticMasks'] = package_contract(result, ir, source_manifest, mask_engine)
    if (any(node.get('sourceType') == 'cc.Scene' for node in ir['nodes'])
            and (package_engine_sources is not None or ir.get('scopeMode') == 'whole-input')):
        from ..sources.launch_scene import bind, plan_scenes
        if source_manifest is None:
            raw = stage_bytes(ir['sourceManifestPath'])
            if sha(raw) != ir['sourceManifestSha256']:
                fail('SOURCE_MANIFEST_CHANGED', ir['sourceManifestPath'], 'Source manifest differs from the normalized IR pin')
            source_manifest = load(raw, max_nodes=GENERATED_DOCUMENT_NODES)
            if source_manifest.get('sourceProfile') != ir['sourceProfile']:
                fail('SOURCE_MANIFEST_PROFILE', ir['sourceManifestPath'], 'Source profile differs from the normalized IR')
        if package_engine_sources is not None and ir['sourceProfile'] in ('cocos-2.4.15-bundle', 'cocos-3.4.1-bundle'):
            bind(result, ir, source_manifest, package_engine_sources, guid)
        plan_scenes(result, ir, source_manifest, guid)
    if ir['sourceProfile']=='cocos-3.4.1-bundle' and any(a.get('kind')=='cc.SpriteAtlas' for a in ir.get('quarantinedAssets',[])):
        from ..assets.creator_atlas import project as project_named_atlases
        if source_manifest is None:
            raw=stage_bytes(ir['sourceManifestPath'])
            if sha(raw)!=ir['sourceManifestSha256']:fail('SOURCE_MANIFEST_CHANGED',ir['sourceManifestPath'],'Source hash differs')
            source_manifest=load(raw,max_nodes=GENERATED_DOCUMENT_NODES)
        result['namedSpriteAtlases']=project_named_atlases(source_manifest,result['textures'],ir.get('aliases',{}))
        for issue in result['namedSpriteAtlases']['gaps']:
            diagnostics.append(diagnostic('NAMED_SPRITE_ATLAS_INCOMPLETE',issue['sourceId'],issue['reason'],issue['sourceId']))
    from .substitutes import missing_from_source
    missing_from_source(result,resolve_id,source_manifest)
    write_json(out/'plan.json',result)
    return finish(out,result)


# The Spine 3.8 static Prefab stages are retired: Spine uses the 4.3 runtime of the package conversion.
RETIRED_SPINE_STAGES=('spineNativeStage','staticSpineRendering','staticSpineContinuation')


def _native_source_evidence(plan):
    """Carry source pins for every consuming module, independently of peers."""
    if not plan.get('spriteOutlineBinding'):
        return {}
    return {key:plan.get(key)for key in ('sourceManifestPath','sourceManifestSha256','sourceIrSha256')}


def export(plan_path, output):
    from grea.recovery.pipeline.export_plan import open_plan
    plan_path = safe(plan_path)
    plan, entries, _ = open_plan(plan_path)
    return _export_verified(plan_path, output, plan, entries[plan_path.name]['sha256'])


def dispatch_export(plan_path, output, *, label_profile=None):
    from grea.recovery.pipeline.export_plan import open_plan
    plan_path = safe(plan_path)
    plan, entries, _ = open_plan(plan_path)
    if plan.get('targetProfile') != PROFILE:
        raise ValueError("Only Unity plans can be exported")
    return _export_verified(plan_path, output, plan, entries[plan_path.name]['sha256'], label_profile)


def _export_verified(plan_path, output, p, plan_hash, label_profile=None):
    if p.get('targetProfile')!=PROFILE or p.get('schemaVersion')!=1:
        fail('UNSUPPORTED_PLAN','$','Expected Unity plan schema 1')
    for key in RETIRED_SPINE_STAGES:
        if p.get(key):
            fail('SPINE_38_STAGE_RETIRED',key,'The Spine 3.8 static stage is retired; Spine uses the 4.3 runtime of the package conversion')
    from grea.recovery.prefab.static.prefab_static_mask_continuation import validate_export_contract, StaticMaskContinuationError
    try:validate_export_contract(p)
    except StaticMaskContinuationError as error:
        prefix=str(error).partition(':')[0]
        code=prefix if re.fullmatch(r'STATIC_MASK_[A-Z_]+',prefix)else'STATIC_MASK_CONTRACT_INVALID'
        fail(code,'staticMasks',str(error))
    for c in p['copies']:
        if sha(read(inside(plan_path.parent,c['source'])))!=c['sha256']:
            fail('SOURCE_CHANGED',c['source'],'Plan resource differs')
        if not c['target'].startswith(standard.ROOTS['unity']['content']+'/'):
            fail('UNSAFE_TARGET',c['target'],'Unexpected target root')
    from grea.recovery.prefab.derived_labels import MANIFEST, compile_profile, renderer_inventory
    derived = compile_profile(p, plan_hash, label_profile) if label_profile is not None else None
    out=new_output(output,[plan_path.parent])
    if derived:
        write_json(out/MANIFEST, derived)
    if p.get('sourceResourceCompletion'):
        from grea.recovery.prefab.static.prefab_static_asset_completion import emit as emit_source_assets
        emit_source_assets(p,plan_path.parent/p['sourceResourceCompletion']['stageRelativePath'],out,'unity')
    if p.get('staticRetainedAssets'):
        from grea.recovery.prefab.static.prefab_static_retained_assets import emit as emit_retained
        emit_retained(p['staticRetainedAssets'],plan_path.parent,out,'unity')
    named_atlases=None
    if p.get('namedSpriteAtlases'):
        from ..assets.creator_atlas import install as install_named_atlases
        named_atlases=install_named_atlases(out,p['namedSpriteAtlases'])
    if p.get('staticControls'):
        from grea.recovery.prefab.static.prefab_static_controls import emit_unity
        emit_unity(p['staticControls'],out)
    if any(x['maskType']==2 for x in (p.get('staticMasks')or{}).get('masks',[])):
        shader=out/'Assets/Game/Content/Materials/StaticMasks/NativeStaticImageMask.shader'
        shader.parent.mkdir(parents=True,exist_ok=True)
        shader.write_bytes(files('grea.recovery.targets').joinpath('materials/static_mask/NativeStaticImageMask.shader').read_bytes())
        Path(str(shader)+'.meta').write_text('fileFormatVersion: 2\nguid: '+guid(p['namespace'],'static-mask-shader')+'\n', newline='\n')
    static_fonts=p.get('staticFontInputs')
    for item in (static_fonts or {}).get('copies',[]):
        raw=read(inside(plan_path.parent,item['relativePath']))
        if sha(raw)!=item['sha256'] or len(raw)!=item['sizeBytes']:fail('STATIC_FONT_INPUT_CHANGED',item['relativePath'],'Plan-owned font input differs')
        dest=inside(out,item['relativePath'])
        dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(raw)
    for folder in [standard.ROOTS['unity']['conversion'],'Packages','ProjectSettings','Analysis']:
        (out/folder).mkdir(parents=True,exist_ok=True)
    ownership=[]
    for c in p['copies']:
        target=inside(out,c['target']);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(read(inside(plan_path.parent,c['source'])))
        metadata='fileFormatVersion: 2\nguid: '+c['guid']+'\n'
        if c['role'] in ('sprite','bitmap-atlas'):
            metadata=texture_meta(c['guid'])
        Path(str(target)+'.meta').write_text(metadata,encoding='utf-8', newline='\n')
        ownership.append(dict(path=c['target'],sourceId=c['sourceId'],guid=c['guid']))
    # Shipped sources keep their GUID keys across layouts; only their location follows the 2.x project layout.
    for template,relative,key in [('ContentPreviewView.cs',standard.unity('previewView'),'native-view-script'),
            ('IntrinsicGridLayoutGroup.cs',standard.UNITY_LAYOUT_DIR+'/IntrinsicGridLayoutGroup.cs','intrinsic-grid-script'),
            ('UnityNumericCode.cs',standard.unity('numericCode'),'numeric-code-editor'),
            ('UnityBehaviorBindings.cs',str(Path(standard.unity('importer')).with_name('UnityBehaviorBindings.cs')),'behavior-bindings-editor'),
            ('UnityStaticRetainedAssets.cs',str(Path(standard.unity('importer')).with_name('UnityStaticRetainedAssets.cs')),'static-retained-assets-editor'),
            ('UnityStaticControls.cs',str(Path(standard.unity('importer')).with_name('UnityStaticControls.cs')),'static-controls-editor'),
            ('UnityStaticSortQueue.cs',str(Path(standard.unity('importer')).with_name('UnityStaticSortQueue.cs')),'static-sort-editor/UnityStaticSortQueue.cs'),
            ('UnityStaticSortQueueProxy.cs',str(Path(standard.unity('importer')).with_name('UnityStaticSortQueueProxy.cs')),'static-sort-editor/UnityStaticSortQueueProxy.cs'),
            ('UnityStaticSortQueueIntegration.cs',str(Path(standard.unity('importer')).with_name('UnityStaticSortQueueIntegration.cs')),'static-sort-editor/UnityStaticSortQueueIntegration.cs'),
            ('UnityStaticSortTextSource.cs',str(Path(standard.unity('importer')).with_name('UnityStaticSortTextSource.cs')),'static-sort-editor/UnityStaticSortTextSource.cs'),
            ('UnityStaticSortVertexPrecision.cs',str(Path(standard.unity('importer')).with_name('UnityStaticSortVertexPrecision.cs')),'static-sort-editor/UnityStaticSortVertexPrecision.cs'),
            ('NativeStaticSortTextSource.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortTextSource.cs','static-sort-runtime/NativeStaticSortTextSource.cs'),
            ('NativeStaticSortTextSlotEnumerationIdentity.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortTextSlotEnumerationIdentity.cs','static-sort-runtime/NativeStaticSortTextSlotEnumerationIdentity.cs'),
            ('NativeStaticSortQueueProxyGraphic.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortQueueProxyGraphic.cs','static-sort-runtime/NativeStaticSortQueueProxyGraphic.cs'),
            ('NativeStaticSortQueueProxyPresenter.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortQueueProxyPresenter.cs','static-sort-runtime/NativeStaticSortQueueProxyPresenter.cs'),
            ('NativeStaticSortQueueRuntime.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortQueueRuntime.cs','static-sort-runtime/NativeStaticSortQueueRuntime.cs'),
            ('Creator24SortOrder.cs','Assets/Game/Scripts/Presentation/StaticSort/Creator24SortOrder.cs','static-sort-runtime/Creator24SortOrder.cs'),
            ('Creator24SortRoot.cs','Assets/Game/Scripts/Presentation/StaticSort/Creator24SortRoot.cs','static-sort-runtime/Creator24SortRoot.cs'),
            ('NativeStaticSortQueueProxyRaycaster.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortQueueProxyRaycaster.cs','static-sort-runtime/NativeStaticSortQueueProxyRaycaster.cs'),
            ('NativeStaticSortInputSurface.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortInputSurface.cs','static-sort-runtime/NativeStaticSortInputSurface.cs'),
            ('NativeStaticSortQueueProxyMarker.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortQueueProxyMarker.cs','static-sort-runtime/NativeStaticSortQueueProxyMarker.cs'),
            ('NativeStaticSortOrderIdentity.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortOrderIdentity.cs','static-sort-runtime/NativeStaticSortOrderIdentity.cs'),
            ('NativeStaticSortRootIdentity.cs','Assets/Game/Scripts/Presentation/StaticSort/NativeStaticSortRootIdentity.cs','static-sort-runtime/NativeStaticSortRootIdentity.cs'),
            ('UnityStaticMaskSort.cs',str(Path(standard.unity('importer')).with_name('UnityStaticMaskSort.cs')),'static-mask-editor/UnityStaticMaskSort.cs'),
            ('UnityBitmapMissingGlyphsIntegration.cs',str(Path(standard.unity('importer')).with_name('UnityBitmapMissingGlyphsIntegration.cs')),'bitmap-missing-editor'),
            ('NativeBitmapMissingGlyphs.cs','Assets/Game/Scripts/Presentation/Bitmap/NativeBitmapMissingGlyphs.cs','bitmap-missing-runtime'),
            ('UnityStaticMaskIntegration.cs',str(Path(standard.unity('importer')).with_name('UnityStaticMaskIntegration.cs')),'static-mask-editor/UnityStaticMaskIntegration.cs'),
            ('UnityStaticMaskClipProbe.cs',str(Path(standard.unity('importer')).with_name('UnityStaticMaskClipProbe.cs')),'static-mask-editor/UnityStaticMaskClipProbe.cs'),
            ('NativeStaticEllipseMaskGraphic.cs','Assets/Game/Scripts/Presentation/StaticMasks/NativeStaticEllipseMaskGraphic.cs','static-mask-runtime/NativeStaticEllipseMaskGraphic.cs'),
            ('NativeStaticInvertedMaskGraphic.cs','Assets/Game/Scripts/Presentation/StaticMasks/NativeStaticInvertedMaskGraphic.cs','static-mask-runtime/NativeStaticInvertedMaskGraphic.cs'),
            ('NativeStaticMaskIdentity.cs','Assets/Game/Scripts/Presentation/StaticMasks/NativeStaticMaskIdentity.cs','static-mask-runtime/NativeStaticMaskIdentity.cs'),
            ('CreatorStencilMask.cs','Assets/Game/Scripts/Presentation/StaticMasks/CreatorStencilMask.cs','static-mask-runtime/CreatorStencilMask.cs'),
            ('CreatorSpriteMesh.cs',standard.UNITY_LAYOUT_DIR+'/CreatorSpriteMesh.cs','native-ui/CreatorSpriteMesh.cs'),
            ('UnityStaticLayoutCompletionIntegration.cs',str(Path(standard.unity('importer')).with_name('UnityStaticLayoutCompletionIntegration.cs')),'static-layout-editor'),
            ('UnityStaticTextMetrics.cs',str(Path(standard.unity('importer')).with_name('UnityStaticTextMetrics.cs')),'static-text-metrics-editor'),
            ('NativeStaticLayoutCompletion.cs','Assets/Game/Scripts/Presentation/StaticLayout/NativeStaticLayoutCompletion.cs','static-layout-runtime'),
            ('UnityStaticAnimationIntegration.cs',str(Path(standard.unity('importer')).with_name('UnityStaticAnimationIntegration.cs')),'static-animation-integration'),
            ('UnityStaticAnimationBindings.cs',str(Path(standard.unity('importer')).with_name('UnityStaticAnimationBindings.cs')),'static-animation-editor'),
            ('UnityStaticProgressIntegration.cs',str(Path(standard.unity('importer')).with_name('UnityStaticProgressIntegration.cs')),'static-progress-editor'),
            ('UnityStaticFields.cs',str(Path(standard.unity('importer')).with_name('UnityStaticFields.cs')),'static-fields-editor'),
            ('UnitySourceComponentCoverage.cs',str(Path(standard.unity('importer')).with_name('UnitySourceComponentCoverage.cs')),'source-component-coverage-editor'),
            ('UnityStaticFieldIntegration.cs',str(Path(standard.unity('importer')).with_name('UnityStaticFieldIntegration.cs')),'static-field-integration-editor'),
            ('UnityRuntimeComponentReferences.cs',str(Path(standard.unity('importer')).with_name('UnityRuntimeComponentReferences.cs')),'runtime-component-references-editor'),
            ('materials/ui_color/UnityMaterialBindings.cs',str(Path(standard.unity('importer')).with_name('UnityMaterialBindings.cs')),'material-bindings-editor'),
            ('UnityPreviewState.cs',str(Path(standard.unity('importer')).with_name('UnityPreviewState.cs')),'preview-state-editor'),
            ('UnityStaticSpriteFrames.cs',str(Path(standard.unity('importer')).with_name('UnityStaticSpriteFrames.cs')),'static-sprite-frames-editor'),
            ('UnityPreviewClones.cs',str(Path(standard.unity('importer')).with_name('UnityPreviewClones.cs')),'preview-clones-editor'),
            ('UnityStaticPreview.cs',str(Path(standard.unity('importer')).with_name('UnityStaticPreview.cs')),'static-preview-editor'),
            ('UnityContextPreview.cs',str(Path(standard.unity('importer')).with_name('UnityContextPreview.cs')),'context-preview-editor'),
            ('UnityStaticRichText.cs',str(Path(standard.unity('importer')).with_name('UnityStaticRichText.cs')),'static-richtext-editor'),
            ('UnityStaticToggle.cs',str(Path(standard.unity('importer')).with_name('UnityStaticToggle.cs')),'static-toggle-editor'),
            ('UnityNativeControls.cs',str(Path(standard.unity('importer')).with_name('UnityNativeControls.cs')),'native-controls-editor'),
            ('UnitySystemFonts.cs',str(Path(standard.unity('importer')).with_name('UnitySystemFonts.cs')),'system-fonts-editor'),
            ('UnityPrefabInstances.cs',standard.unity('prefabInstances'),'prefab-instances-editor'),
            *([('UnityLaunchScene.cs',str(Path(standard.unity('importer')).with_name('UnityLaunchScene.cs')),'launch-scene-editor'),
               ('RecoveredSourceScene.cs',standard.ROOTS['unity']['game']+'/Scripts/Domain/RecoveredSourceScene.cs','launch-scene-binding')]
              if p.get('sourceScenes') or p.get('launchScene') else []),
            ('UnitySubstitutes.cs',str(Path(standard.unity('importer')).with_name('UnitySubstitutes.cs')),'substitutes-editor'),
            *[(name,standard.UNITY_LAYOUT_DIR+'/'+name,'native-ui/'+name) for name in ('NativeLinearLayoutGroup.cs','NativeRectConstraints.cs','NativeTextLineBox.cs','NativeHorizontalProgressFill.cs','UnityStaticProgress.cs','NativeStaticAnimationBinding.cs','NativeStaticEditBox.cs','NativeStaticGraphics.cs','NativeRetainedMaterial.cs','NativeStaticLabelStyle.cs','NativeInputBlocker.cs','NativeInputBlockerSurface.cs','NativeStaticButtonTarget.cs','NativeStaticButtonTargetContract.cs','NativeStaticTextOutline.cs','CreatorLabelOutline.cs','CreatorOutlineText.cs','CreatorTextLayout.cs','CreatorText.cs','NativeProgressBar.cs','NativeSlider.cs','NativeScaleTarget.cs','NativePageView.cs','NativePageIndicator.cs','NativeMotionStreak.cs')],
            ('UnityDynamicUi.cs',standard.unity('dynamicUi'),'native-ui/UnityDynamicUi.cs'),
            ('UnityButtonAnimations.cs',Path(standard.unity('importer')).with_name('NativeButtonAnimations.cs').as_posix(),'button-animations-editor'),
            ('UnityNativeAnimations.cs',Path(standard.unity('importer')).with_name('NativeAnimations.cs').as_posix(),'native-animations-editor'),
            ('UnityDerivedLabels.cs',str(Path(standard.unity('importer')).with_name('UnityDerivedLabels.cs')),'derived-label-editor'),
            ('UnityPrefabIdentitySeed.cs',str(Path(standard.unity('importer')).with_name('UnityPrefabIdentitySeed.cs')),'prefab-identity-editor'),
            ('UnityImporter.cs',standard.unity('importer'),'editor-adapter')]:
        dest=out/relative;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(files('grea.recovery.targets').joinpath(template).read_bytes())
        Path(str(dest)+'.meta').write_text('fileFormatVersion: 2\nguid: '+guid(p['namespace'],key)+'\n', newline='\n')
    from grea.recovery.prefab.prefab_target_behaviors import emit as emit_behaviors
    emit_behaviors(p,plan_path.parent,'unity',out)
    from grea.recovery.prefab.static.prefab_static_carriers import emit as emit_static
    emit_static(p,plan_path.parent,'unity',out)
    if p.get('spriteOutlineBinding'):
        from grea.recovery.prefab.prefab_sprite_outline_pipeline import emit_attached
        emit_attached(plan_path.parent,plan_path.parent,out)
    if p.get('spriteEffects'):
        from ..shader.creator3_sprite_effects import emit as emit_effects
        emit_effects(p['spriteEffects'],out)
    from grea.recovery.prefab.prefab_material_pipeline import emit as emit_material
    emit_material(p.get('materialBinding'),plan_path.parent,out)
    if p.get('staticTimeMaterials'):
        from grea.recovery.prefab.static.prefab_static_time_materials import emit as emit_static_time
        emit_static_time(p['staticTimeMaterials'],plan_path.parent,out)
        helper_root=out/'Assets/Game/Editor/Conversion/StaticTime'
        helper_root.mkdir(parents=True,exist_ok=True)
        for name in ('UnityStaticTimeMaterialBindings.cs','UnityStaticTimeMaterialsIntegration.cs'):
            dest=helper_root/name
            dest.write_bytes(files('grea.recovery.targets').joinpath('materials/static_time/'+name).read_bytes())
            Path(str(dest)+'.meta').write_text('fileFormatVersion: 2\nguid: '+guid(p['namespace'],'static-time-helper/'+name)+'\n', newline='\n')

    # Only the typed, finite import instruction subset is sent to the Editor.
    instruction={key:p.get(key,[]) for key in ('designSize','pixelsPerUnit','textures','assets','bitmapFonts','nodes','components','galleryOnly','animations','sourcePrefabs','prefabInstances')}
    instruction['sourcePrefabs'] = [dict(prefab, guid=guid(p['namespace'], 'source-prefab/' + prefab['sourceId']))
                                    for prefab in instruction['sourcePrefabs']]
    instruction.update(_native_source_evidence(p))
    if p.get('launchScene'):
        instruction['launchScene'] = p['launchScene']
    scenes = p.get('sourceScenes') or ([dict(p['launchScene'], launch=True)] if p.get('launchScene') else [])
    if scenes:
        instruction['sourceScenes'] = scenes
    instruction['staticCompletionEnabled']=bool(p.get('staticCompletion'))
    instruction['staticAnimationBindingsEnabled']=bool(p.get('staticAnimationBindingsEnabled'))
    instruction['staticRetainedAssets']=p.get('staticRetainedAssets')
    instruction['staticPresentation']=p.get('staticPresentation')
    instruction['layoutCompletion']=p.get('layoutCompletion')
    instruction['staticLayoutContinuation']=p.get('staticLayoutContinuation')
    instruction['staticMasks']=p.get('staticMasks')
    instruction['staticMasksPresent']=p.get('staticMasks') is not None
    if p.get('declaredMasks'):instruction['declaredMasks']=True
    if isinstance(instruction['staticMasks'],dict)and instruction['staticMasks'].get('contract')=='grea-recovery-static-mask-continuation/1':
        mask_ids={row['sourceId']for row in instruction['staticMasks']['masks']}
        instruction['components']=[dict(row,nativeType='UnityEngine.UI.Mask')if row.get('sourceId')in mask_ids
            else row for row in instruction['components']]
    instruction['staticSortQueue']=p.get('staticSortQueue')
    instruction['staticSortContinuation']=p.get('staticSortContinuation')
    instruction['staticTextContinuationJson']=encoded(p['staticTextContinuation']).decode('utf-8') if p.get('staticTextContinuation') else None
    instruction['staticTextSlotCaptureLifecycleContract']=p.get('staticTextSlotCaptureLifecycleContract')
    instruction['staticTextSlotRoleRoutingContract']=p.get('staticTextSlotRoleRoutingContract')
    instruction['bitmapMissingGlyphs']=p.get('bitmapMissingGlyphs')
    instruction['staticParticleBoundary']=p.get('staticParticleBoundary')
    instruction['staticAnimationEvidence']=p.get('staticAnimationEvidence')
    instruction['staticAnimationComponentOrigins']=p.get('staticAnimationComponentOrigins')
    instruction['staticAnimationAssetReferences']=p.get('staticAnimationAssetReferences')
    instruction['staticControlBindings']=(p.get('staticControls')or{}).get('bindings')
    instruction['systemFontBinding']=p.get('systemFontBinding')
    instruction['staticFontReceiptPath']=(static_fonts or {}).get('portableReceiptRelativePath')
    instruction['staticFontReceiptSha256']=(static_fonts or {}).get('portableReceiptSha256')
    instruction['materialBinding']=(p.get('materialBinding')or {}).get('spec')
    instruction['sourceManifestSha256']=p.get('sourceManifestSha256')
    instruction['sourceProfile']=p.get('sourceProfile')
    instruction['staticTimeMaterialsJson']=encoded(p['staticTimeMaterials']).decode('utf-8') if p.get('staticTimeMaterials') else None
    instruction['spriteOutlineBindingJson']=encoded(p['spriteOutlineBinding']).decode('utf-8') if p.get('spriteOutlineBinding') else None
    instruction['tmpResources']=dict(packageName='com.unity.ugui',packageVersion=UGUI_VERSION,resource='Package Resources/TMP Essential Resources.unitypackage',importMode='package-completion-callback')
    instruction['glyphReadback']='native-quad-padding-v1'
    instruction['sceneRoundtrip']=True
    instruction['sourcePrefabReadback']='native-layout-settled-v1'
    instruction['previewState']=p.get('previewState')
    instruction['previewStates']=p.get('previewStates')
    instruction['toggleBinding']=p.get('toggleBinding')
    # Unity JsonUtility can materialize a null nested serializable object with
    # null fields. Object non-nullness therefore cannot enable this feature.
    instruction['toggleBindingPresent']=p.get('toggleBinding') is not None
    instruction['behaviorBindingReadback']='persistent-source-fields-v1'
    instruction['transformReadback']='full-local-v1'
    instruction['sourceDiagnostics']=p.get('diagnostics',[])
    instruction['sourceDiagnosticCount']=len(p['diagnostics'])
    instruction['prefabGuid']=guid(p['namespace'],'native-prefab')
    instruction['prefabRelationshipReadback']='native-source-correspondence-v1'
    instruction['uiGeometryReadback']='native-ui-layout-roundtrip-v1'
    from .dynamic_ui import probe_sources
    instruction['uiStateProbeVersion']=2;instruction['uiProbeSources']=probe_sources(instruction)
    instruction['textLineBoxReadback']='native-cocos-ttf-line-box-v1'
    instruction['sceneGuid']=guid(p['namespace'],'native-scene')
    if p['galleryOnly']:
        instruction['galleryReadback']='exact-sprite-and-rect-v1'
        instruction['textures']=[dict(t,guid=guid(p['namespace'],t['id']))for t in instruction['textures']]
    write_json(out/standard.unity('importPlan'),instruction)
    write_json(out/standard.unity('outputPaths'),standard.unity_output_paths())
    write_json(out/'Packages/manifest.json',dict(dependencies={'com.unity.ugui':UGUI_VERSION,
               'com.unity.modules.ui':'1.0.0','com.unity.modules.imgui':'1.0.0','com.unity.modules.animation':'1.0.0',
               'com.unity.modules.audio':'1.0.0'}))
    embed_framework(out)
    (out/'ProjectSettings/ProjectVersion.txt').write_text(PROJECT_VERSION_TEXT, newline='\n')
    from ..layout.records import UNFINISHED, readme, start_here, unity_steps
    what='这是 GREA 从原游戏包转换出的 Unity 工程。图片、字体、音频和界面已经转成工程资源，还不是能玩的游戏。'
    readme(out,what,f'用 Unity {UNITY_EDITOR} 打开这个文件夹，等脚本编译完，选菜单 **Tools > GreaRecovery > Import Candidate** 生成 Prefab 和场景。')
    if not (out/'Docs/START-HERE.md').exists():
        start_here(out,[what],unity_steps(UNITY_EDITOR,standard.ROOTS['unity']['conversion']),UNFINISHED,
                   [('Analysis/candidate.json','这次转换的摘要，`diagnostics` 列出没能还原的内容')])
    from ..assets.animation import module_report
    write_json(find_analysis(out,'animation-module.json'),module_report(p.get('animations',[])))
    groups={}
    module_names={n['sourceId'].split('#')[0]:n['name'] for n in p['nodes'] if n['parent'] is None}
    component_types={c['sourceId']:c['type'] for c in p['components']}
    def cause(d):
        code=d['code'];message=d['message'].lower()
        if component_types.get(d.get('sourceId')) in ('cc.SortOrder','cc.SortRoot'):return 'render-order'
        if any(term in code for term in ('FONT','LABEL','BITMAP','OUTLINE')):return 'text-and-font-metrics'
        if any(term in code for term in ('SPRITE','TEXTURE','NATIVE','REFERENCE','REDIRECT')):return 'asset-binding'
        if any(term in code for term in ('NODE','WIDGET','LAYOUT','GRID','SCROLL','MASK')):return 'native-layout'
        if code=='BUTTON_BUSINESS_UNBOUND':return 'button-business-handlers'
        if any(term in code for term in ('IDENTITY','CONFIG')):return 'source-format'
        if any(term in message for term in ('cc.sortorder','cc.sortroot')):return 'render-order'
        return 'unknown-components-and-behavior'
    for d in p['diagnostics']:
        if d['code'].startswith('ANIMATION_'):continue
        sid=d.get('sourceId') or 'source-config';module=sid.split('#',1)[0] if '#' in sid else 'resources'
        key=(module,cause(d));groups.setdefault(key,[]).append(d)
    tasks=[]
    for (module,root_cause),gaps in sorted(groups.items()):
        task_id='module-'+sha((module+'/'+root_cause).encode())[:12]
        tasks.append(dict(taskId=task_id,module=module,moduleName=module_names.get(module,'Resources'),rootCause=root_cause,
            sourceRefs=sorted({str(d.get('sourceId') or d.get('location')) for d in gaps}),
            sourceManifest=dict(path=p.get('sourceManifestPath'),sha256=p.get('sourceManifestSha256')),
            sourceLocations=[dict(location=d.get('location'),sourceId=d.get('sourceId')) for d in gaps],
            gaps=gaps,generatedTargets=[standard.unity('previewPrefab')],
            allowedPaths=[standard.ROOTS['unity']['game']+'/'],dependencies=['matching original evidence'],
            verificationScope=['affected UI module in real Editor','source reference comparison']))
    if p.get('animations') or any(d['code'].startswith('ANIMATION_') for d in p['diagnostics']):
        from ..assets.animation import handoff_task
        tasks.append(handoff_task(p['animations'],p['diagnostics']))
    write_json(find_analysis(out,'handoff.json'),dict(schemaVersion=1,tasks=tasks,
               verification=dict(static='pending',editor='not_run',visual='not_run',business='not_run')))
    write_json(find_analysis(out,'source-map.json'),dict(assets=ownership,sourceRoots=p.get('sourceRoots',{}),sourceLocations=p.get('sourceLocations',{}),
        fonts=[dict(sourceId=f['id'],target=f['fontPath'],atlas=f['path']) for f in p.get('bitmapFonts',[])]+[dict(sourceId=a['id'],target=str(Path(a['path']).with_suffix('.asset'))) for a in p['assets'] if a['kind']=='cc.TTFFont'],
        nodes=[dict(sourceId=n['sourceId'],target=standard.unity('previewPrefab'),name=n['name']) for n in p['nodes']],
        components=[dict(sourceId=c['sourceId'],node=c['node'],type=c['type'],convertible=c['convertible'],
            target=standard.unity('previewPrefab'),viewField={'cc.Sprite':'Images','cc.Label':'Labels','cc.Button':'Buttons'}.get(c['type']),
            bindingEvidence='Actual indices and native fileIDs require Analysis/Readback/editor-readback.json') for c in p['components']]))
    if p.get('bindings'):write_json(find_analysis(out,'font-bindings.json'),p['bindings'])
    write_json(find_analysis(out,'name-map.json'),p.get('naming',{}))
    report=dict(schemaVersion=1,toolVersion=__version__,targetProfile=PROFILE,namespace=p['namespace'],projectLayout=VERSION,
                scopeMode=p.get('scopeMode','asset-selection'),
                planSha256=plan_hash,sourceRoots=p.get('sourceRoots',{}),sourceManifestSha256=p.get('sourceManifestSha256'),diagnostics=p['diagnostics'],editorValidation='not_run',
                visualValidation='not_run',businessValidation='not_run',galleryOnly=p['galleryOnly'])
    report['counts'] = dict(scope='candidate-import-plan', assets=len(p['assets'])+len(p['textures']),
                            spriteFrames=len({t['id'].removesuffix('@original') for t in p['textures']}),
                            spriteVariants=len(p['textures']), nodes=len(p['nodes']), components=len(p['components']),
                            plannedPrefabs=len(p.get('sourcePrefabs', [])))
    retained_renderers = renderer_inventory(p, derived)
    if retained_renderers:
        write_json(find_analysis(out,'custom-renderers.json'),dict(types=retained_renderers,
                   scope='Serialized rendering fields on retained custom components; base type requires source registration evidence'))
    if derived:
        report['derivedLabels'] = dict(path=MANIFEST, sha256=sha((out/MANIFEST).read_bytes()), prefabs=len(derived['prefabs']),
                                       instances=derived['instances'], missingLanguageReferences=derived['missingLanguageReferences'])
    if named_atlases:
        report['namedSpriteAtlases']=named_atlases
    # ugui 2.7 no longer brings in physics, physics2d and audio; name the ones the candidate's scripts use.
    from grea.kernel import unity_modules
    report['declaredModules']=unity_modules.declare(out,unity_modules.undeclared(out))
    write_json(find_analysis(out,'candidate.json'),report)
    return finish(out,report)


def close(actual,expected,tolerance=.001):
    if isinstance(expected,list):
        return isinstance(actual,list) and len(actual)==len(expected) and all(close(a,b,tolerance) for a,b in zip(actual,expected))
    return type(actual) in (int,float) and abs(actual-expected)<=tolerance


def source_ttf_shrink_evidence(instruction):
    """Return only source-version-pinned system-TTF sizing facts, never mesh proof."""
    from grea.recovery.prefab.static.prefab_static_text_continuation import SCHEMA, SOURCE_PROFILE, SOURCE_VERSION, _SOURCE_ENGINE_PINS, _RAW_BASE
    raw=instruction.get('staticTextContinuationJson')
    if not isinstance(raw,str):return {}
    try:fragment=load(raw.encode('utf-8'))
    except (ValueError,TypeError):return {}
    if (not isinstance(fragment,dict)or fragment.get('contract')!=SCHEMA or fragment.get('schemaVersion')!=1
        or fragment.get('sourceProfile')!=SOURCE_PROFILE or fragment.get('sourceVersion')!=SOURCE_VERSION
        or fragment.get('sourceManifestSha256')!=instruction.get('sourceManifestSha256')):return {}
    files=fragment.get('sourceEngineFiles')
    if not isinstance(files,list)or any(not isinstance(row,dict)or not isinstance(row.get('logicalPath'),str)for row in files):return {}
    by_path={row.get('logicalPath'):row for row in files}
    if len(by_path)!=len(files)or set(by_path)!=set(_SOURCE_ENGINE_PINS):return {}
    if any(by_path[path].get('sha256')!=digest or by_path[path].get('originUrl')!=_RAW_BASE+path
           or type(by_path[path].get('bytes'))is not int or by_path[path]['bytes']<=0
           for path,digest in _SOURCE_ENGINE_PINS.items()):return {}
    groups=fragment.get('components')
    if not isinstance(groups,list)or any(not isinstance(row,dict)or not isinstance(row.get('sourceLabelId'),str)for row in groups):return {}
    by_id={row.get('sourceLabelId'):row for row in groups}
    if len(by_id)!=len(groups)or any(not isinstance(key,str)or not key for key in by_id):return {}
    return by_id


def _source_ttf_zero_floor(spec,source_sizing):
    if not isinstance(source_sizing,dict):return False
    policy=source_sizing.get('layoutPolicy');native=source_sizing.get('nativeFontBinding')
    if not isinstance(native,dict):return False
    binding=native.get('binding')
    system=(spec.get('systemFont')is True and source_sizing.get('fontKind')=='system-font'
        and native.get('kind')=='system-font' and isinstance(binding,dict)and binding.get('sourceSystemFont')is True
        and binding==spec.get('nativeSystemFontBinding')and binding.get('sourceLabelId')==spec.get('sourceId'))
    explicit=(spec.get('systemFont')is False and source_sizing.get('fontKind')=='explicit-ttf'
        and native.get('kind')=='explicit-ttf'and native.get('assetIds')==[spec.get('font')])
    wrap=source_sizing.get('sourceWrap')
    shrink='wrapped-integer-binary-search-v2.4.15'if wrap is True else 'unwrapped-scale-floor-v2.4.15'
    return bool((system or explicit)and spec.get('nativeTextSizingPolicy')=='cocos24-ttf-shrink-v1'
        and source_sizing.get('sourceLabelId')==spec.get('sourceId')and type(wrap)is bool
        and source_sizing.get('sourceText')==spec.get('text')and close(source_sizing.get('sourceFontSize'),spec.get('fontSize'))
        and source_sizing.get('sourceOverflow')==2 and isinstance(policy,dict)
        and policy.get('profile')=='cocos-2.4.15-ttf-label-v1'and policy.get('shrinkPolicy')==shrink
        and type(policy.get('sourceShrinkLowerBound'))in(int,float)and policy['sourceShrinkLowerBound']==0
        and type(policy.get('targetAutoSizeMin'))in(int,float)and policy['targetAutoSizeMin']==0
        and policy.get('targetAutoSizing')is True and close(policy.get('sourceFontSizeMaximum'),spec.get('fontSize'))
        and close(policy.get('targetAutoSizeMax'),spec.get('fontSize')))


def label_font_matches(spec,actual,font,evidence=None,source_sizing=None):
    """SHRINK sizes may vary only with explicit native auto-size/bounds proof."""
    import math
    if not actual or not font or not font.get('guid') or actual.get('fontGuid')!=font['guid'] or actual.get('text')!=spec['text']:return False
    if spec.get('bitmapMissingGlyphPolicy')=='cocos24-bitmap-missing-glyph-skip-v1':
        if actual.get('bitmapMissingGlyphPolicy')!=spec['bitmapMissingGlyphPolicy'] or actual.get('bitmapMissingGlyphProofVerified')is not True or actual.get('bitmapDisplayText')!=spec['bitmapMissingGlyphDisplayText']:return False
        if not spec['bitmapMissingGlyphDisplayText'] and (actual.get('characterCount')!=0 or actual.get('glyphBounds')):return False
    elif actual.get('allCharactersPresent')is not True:return False
    if close(actual.get('fontSize'),spec['fontSize']) and not actual.get('autoSizeReadback'):return True
    if spec.get('overflow')!=2:return close(actual.get('fontSize'),spec['fontSize'])
    proof=evidence or actual
    config=proof.get('autoSizing')is True and (not evidence or proof.get('prefabUnchanged')is True)
    measured=proof.get('actualFontSize',proof.get('fontSize'));low=proof.get('fontSizeMin');high=proof.get('fontSizeMax')
    if not all(type(v)in(int,float)and math.isfinite(v)for v in (measured,low,high)):return False
    if evidence and (not close(measured,actual.get('fontSize'))or proof.get('fontGuid')!=font['guid'] or proof.get('text')!=spec['text']or proof.get('allCharactersPresent')is not True or not close(proof.get('requestedFontSize'),spec['fontSize'])):return False
    floor_valid=(0<=low<=high if _source_ttf_zero_floor(spec,source_sizing)else 0<low<=high)
    return bool(config and close(high,spec['fontSize'])and floor_valid and low-.001<=measured<=high+.001)


def bitmap_label_probe(spec,font,effective_size):
    """Native TMP keeps the emitted margin fixed while SHRINK scales glyph metrics."""
    original=spec['bitmapProbe']
    if spec.get('overflow')!=2 or close(effective_size,spec['fontSize']):return original,spec['fontSize'],original['inkRight']
    from ..assets.bitmap import single_line
    probe=single_line(font,spec['text'],effective_size,spec.get('spacing',0)*effective_size/spec['fontSize'])
    fixed_right_margin=original['inkRight']-original['advance']
    return probe,effective_size,probe['advance']+fixed_right_margin


def node_geometry_matches(actual,source,full=False):
    if not actual or actual.get('active')!=source['active']:
        return False
    if any(not close(actual.get(key),source[field]) for key,field in [('size','size'),('pivot','anchor'),('position','position')]):
        return False
    if source.get('sourceGeometryProfile'):
        if not close(actual.get('opacity'),source['opacity']):return False
        if source.get('verifyUiColor') and not close(actual.get('color'),source['color']):return False
    if full:
        rotation=actual.get('rotation');expected=source['rotation']
        # q and -q describe the same native rotation. No angular tolerance change.
        if not close(actual.get('scale'),source['scale']) or not (close(rotation,expected) or close(rotation,[-v for v in expected])):
            return False
    return True


def gallery_readback(instruction,readback):
    if instruction.get('galleryReadback')!='exact-sprite-and-rect-v1':return []
    expected={t['id']:t for t in instruction['textures']if not t['id'].endswith('@original')}
    rows=readback.get('gallery')
    actual={r.get('id'):r for r in rows}if isinstance(rows,list)and all(isinstance(r,dict)for r in rows)else{}
    valid=instruction.get('galleryOnly')is True and not instruction.get('nodes')and not instruction.get('components')and not instruction.get('sourcePrefabs')and readback.get('nativeScope')=='resources-and-gallery-only'and readback.get('sourceGraphVerification')=='not_run'
    valid=valid and isinstance(rows,list)and len(actual)==len(rows)and set(actual)==set(expected)
    if valid:valid=all(actual[key].get('spriteGuid')==spec['guid']and actual[key].get('geometryVerified')is True for key,spec in expected.items())
    return []if valid else[diagnostic('NATIVE_GALLERY_READBACK','Analysis/Readback/editor-readback.json','Resource-only preview must prove exact sprite identities/rects without claiming source graph restoration')]


def launch_scene_readback(instruction, readback, root):
    spec = instruction.get('launchScene')
    if not spec:
        return []
    from ..sources.containers import fingerprint
    saved = readback.get('launchScene')
    actual = saved if isinstance(saved, dict) else {}
    node_ids = actual.get('globalObjectIds') or []
    builds = actual.get('enabledBuildScenes') or []
    scene = inside(root, spec['path'])
    settings = root/'ProjectSettings/EditorBuildSettings.asset'
    matches = (all(actual.get(k) == spec[k] for k in ('sourceId','root','path','guid')) and
               actual.get('savedReopened') is True and actual.get('nodeIds') == spec['nodes'] and
               isinstance(node_ids, list) and all(isinstance(x, str) and
                   re.fullmatch(r'GlobalObjectId_V1-2-'+spec['guid']+r'-[1-9]\d*-\d+', x) for x in node_ids) and
               len(set(node_ids)) == len(node_ids) == spec['nodeCount'] and isinstance(builds, list) and
               builds[:1] == [spec['path']] and scene.is_file() and fingerprint(scene) == actual.get('sha256') and
               settings.is_file() and fingerprint(settings) == actual.get('buildSettingsSha256'))
    return [] if matches else [diagnostic('SOURCE_LAUNCH_SCENE_READBACK', spec['sourceId'],
        'Saved scene, source node identities or enabled build scenes differ from the native readback')]


def _readback_context(root,instruction,native,identity_replay,readback_path,rb,template_guids):
    """What the checks of one owner need from the whole plan and the small fields of the readback."""
    from collections import defaultdict
    from grea.recovery.cocos.cocos_native_finish import font_evidence
    components,instances=defaultdict(list),defaultdict(list)
    for row in instruction['components']:components[row['node']].append(row)
    for row in instruction.get('prefabInstances')or[]:instances[row['owner']].append(row)
    return dict(root=root,instruction=instruction,native=native,identityReplay=identity_replay,templateGuids=template_guids,
                templates=instruction.get('sourcePrefabs')or[],componentsByNode=components,instancesByOwner=instances,
                nodes={n['sourceId']:n for n in instruction['nodes']},fonts={f['id']:f for f in rb.get('fonts')or[]},
                sourceSizing=source_ttf_shrink_evidence(instruction),extraFonts=font_evidence(root,instruction,readback_path))


def _saved_owner_gaps(context,spec,actual,scene):
    """Check one saved source Prefab or source scene against its part of the plan."""
    from .prefabs import verify_native_relationships
    from .dynamic_ui import expectations
    from grea.recovery.code.js.code_validation import numeric as verify_numeric
    from grea.recovery.prefab.static.prefab_static_readback import verify as verify_static
    from grea.recovery.prefab.static.prefab_static_completion_readback import verify_prefab as verify_completion
    from grea.recovery.prefab.static.prefab_static_progress import verify as verify_progress
    from grea.recovery.prefab.prefab_target_behaviors import verify_bindings
    instruction,diagnostics=context['instruction'],[]
    owner,target=spec['sourceId'],spec['path']
    specs=[c for node in spec['nodes']for c in context['componentsByNode'].get(node,())]
    instances=context['instancesByOwner'].get(owner,[])
    if not scene:
        diagnostics.extend(verify_native_relationships(instances,context['templates'],actual.get('prefabInstances'),owner,context['templateGuids']))
    if not actual.get('guid') or actual.get('nodeCount')!=spec['nodeCount'] or actual.get('missingScripts')!=0 or actual.get('path')!=target or target not in context['native']:
        diagnostics.append(diagnostic('SOURCE_SCENE_NOT_VERIFIED'if scene else'SOURCE_PREFAB_NOT_VERIFIED',owner,'Independent native save/reopen evidence is absent or inconsistent'))
    expected_guid=context['identityReplay'].get(owner,{}).get('guid',spec.get('guid'))
    if expected_guid and actual.get('guid')!=expected_guid:
        diagnostics.append(diagnostic('SOURCE_SCENE_GUID_CHANGED'if scene else'SOURCE_PREFAB_GUID_CHANGED',owner,'Saved asset did not retain its planned GUID'))
    if not scene and instruction.get('prefabRelationshipReadback')=='native-source-correspondence-v1':
        root_variant=any(x['root']==spec['root']for x in instances)
        if actual.get('nativePrefabType')!=('Variant'if root_variant else'Regular'):
            diagnostics.append(diagnostic('NATIVE_PREFAB_ASSET_TYPE',owner,'Native Prefab/Variant asset type differs from the source relation'))
    if instruction.get('sourcePrefabReadback')=='native-layout-settled-v1':
        saved_nodes={n['sourceId']:n for n in actual.get('nodes',[])}
        # A scene's Canvas takes the size of the screen; the geometry of its nodes is compared in the preview scene.
        phase='canvas-sized-by-screen'if scene else'native-layout-settled-v1'
        if actual.get('savedReloaded') is not True or actual.get('geometryPhase')!=phase or set(saved_nodes)!=set(spec['nodes']):
            diagnostics.append(diagnostic('SOURCE_SCENE_NODES_NOT_VERIFIED'if scene else'SOURCE_PREFAB_GEOMETRY_NOT_VERIFIED',owner,'Saved native hierarchy evidence is absent'))
        elif scene:
            # The scene is on when it opens, or the compatibility code is there to switch it on.
            shown=saved_nodes[spec['root']]
            if shown.get('active')is not True and not any(name.endswith('RecoveredSourceNode')for name in shown.get('componentTypes')or[]):
                diagnostics.append(diagnostic('SOURCE_SCENE_HIDDEN',owner,'The saved scene is switched off and shows nothing: '+target,owner))
        else:
            prefab_expected,ui_gaps=expectations(dict(instruction,components=specs),actual.get('nativeInitialNodes'),owner,[context['nodes'][sid]for sid in spec['nodes']]);diagnostics.extend(ui_gaps)
            placed=next((c['flags']for c in specs if c['node']==spec['root']and c['type']=='cc.Widget'and c.get('externalParentContext')),0)
            for source in prefab_expected:
                if placed and source['sourceId']==spec['root']:
                    source['position']=widget_root_position(source['position'],saved_nodes[spec['root']].get('position'),placed)
                if not node_geometry_matches(saved_nodes[source['sourceId']],source,instruction.get('transformReadback')=='full-local-v1'):
                    diagnostics.append(diagnostic('SOURCE_PREFAB_GEOMETRY_MISMATCH',source['sourceId'],'Independent saved prefab differs: '+target,source['sourceId']))
        if set(saved_nodes)==set(spec['nodes']):
            for text in collapsed_texts(specs,context['nodes'],saved_nodes):
                diagnostics.append(diagnostic('TEXT_WITHOUT_ROOM',text['sourceId'],'The saved text has no width or height: '+target,text['sourceId']))
        if actual.get('referencesVerified') is not True or actual.get('referenceFailures'):
            diagnostics.append(diagnostic('SOURCE_PREFAB_REFERENCE_MISMATCH',owner,'Saved component references differ: '+str(actual.get('referenceFailures'))))
    if not scene:
        diagnostics.extend(verify_numeric(specs,actual.get('numericCodeBindings'),'unity',owner))
        diagnostics.extend(verify_completion(instruction,specs,actual,owner))
    diagnostics.extend(verify_progress(specs,actual.get('staticProgressFields'),owner))
    diagnostics.extend(verify_static(specs,actual.get('staticFieldBindings'),actual.get('guid'),owner))
    if instruction.get('behaviorBindingReadback')=='persistent-source-fields-v1':
        diagnostics.extend(verify_bindings(specs,actual.get('behaviorBindings'),actual.get('guid'),owner))
    return diagnostics

def _preview_gaps(context,instruction,rb):
    """Check the nodes, labels and view references of the preview scene that this part of the plan covers."""
    from .dynamic_ui import expectations
    root,diagnostics=context['root'],[]
    scene_expected,ui_gaps=expectations(instruction,rb.get('nativeInitialNodes'),'UnityScene');diagnostics.extend(ui_gaps)
    expected_nodes=node_specs=context['nodes'];by_font=context['fonts']
    source_sizing,extra_fonts=context['sourceSizing'],context['extraFonts']
    by_node={n['sourceId']:n for n in rb.get('nodes',[])}
    for spec in scene_expected:
        actual=by_node.get(spec['sourceId'])
        if not node_geometry_matches(actual,spec,instruction.get('transformReadback')=='full-local-v1'):
            diagnostics.append(diagnostic('NODE_READBACK_MISMATCH',spec['sourceId'],'Saved RectTransform differs from plan'))
    by_label={l['sourceId']:l for l in rb.get('labels',[])}
    for spec in instruction['components']:
        if spec['type']!='cc.Label' or not spec['convertible']:continue
        actual=by_label.get(spec['sourceId']);font=by_font.get(spec.get('font'))
        if not label_font_matches(spec,actual,font,extra_fonts.get(spec['sourceId']),source_sizing.get(spec['sourceId'])):
            diagnostics.append(diagnostic('LABEL_FONT_READBACK_MISMATCH',spec['sourceId'],'Saved text/font/GUID/glyph coverage differs; no fallback accepted'))
            continue
        if spec.get('bitmapProbe'):
            geometry=by_node.get(spec['node'],{});node=node_specs[spec['node']]
            size=geometry.get('size',node['size']);pivot=geometry.get('pivot',node['anchor'])
            source_font=next(f for f in instruction['bitmapFonts']if f['id']==spec['font'])
            probe,line_size,aligned_width=bitmap_label_probe(spec,source_font,actual['fontSize']);glyphs=actual.get('glyphBounds',[])
            if instruction.get('glyphReadback')=='native-quad-padding-v1':
                from .common import native_ink_box
                try:
                    if actual.get('geometryProbe') not in ('saved-node','isolated-active-clone'):raise ValueError('No native geometry probe')
                    glyphs=[native_ink_box(g) for g in glyphs]
                except (ValueError,KeyError):
                    diagnostics.append(diagnostic('BITMAP_INK_PROOF_MISSING',spec['sourceId'],'Native quad padding/geometry proof absent or invalid'))
                    continue
            expected=[b for b in probe['boxes'] if b['width']>0 and b['height']>0]
            if len(glyphs)!=len(expected):
                diagnostics.append(diagnostic('BITMAP_QUAD_READBACK_MISMATCH',spec['sourceId'],'Visible glyph count differs'))
                continue
            origin_x=-pivot[0]*size[0]+spec['horizontalAlign']*.5*(size[0]-aligned_width)
            origin_top=(1-pivot[1])*size[1]-spec['verticalAlign']*.5*(size[1]-line_size)
            for actual_glyph,box in zip(glyphs,expected):
                intended=dict(left=origin_x+box['x'],top=origin_top-box['top'],width=box['width'],height=box['height'])
                if actual_glyph.get('unicode')!=box['unicode'] or any(not close(actual_glyph.get(key),value,.03) for key,value in intended.items()):
                    diagnostics.append(diagnostic('BITMAP_QUAD_READBACK_MISMATCH',spec['sourceId'],'Glyph origin/size differs from source metric probe'))
                    break
    if instruction.get('textLineBoxReadback')=='native-cocos-ttf-line-box-v1':
        label_rows={r['sourceId']:r for r in rb.get('labels',[])};bitmap_ids={f['id']for f in instruction.get('bitmapFonts',[])}
        for c in instruction['components']:
            if not(c.get('convertible')and c['type']=='cc.Label'and c['overflow']in(0,3)and c['font']not in bitmap_ids):continue
            row=label_rows.get(c['sourceId'],{});node=by_node.get(c['node'],{});line_height=c['lineHeight']or c['fontSize']
            if (row.get('lineBoxPresent')is not True or not {'NativeTextLineBox','Grea.NativeTextLineBox'}&set(node.get('componentTypes',[]))or
                not close(row.get('lineBoxLineHeight'),line_height)or not close(row.get('lineBoxExtra'),.26)):
                diagnostics.append(diagnostic('NATIVE_TTF_LINEBOX_MISSING',c['sourceId'],'Saved native TTF line box/leading differs'))
            current=c['node'];active=c['enabled']
            while current is not None:
                n=expected_nodes[current];active=active and n['active'];current=n['parent']
            if active and(row.get('lineBoxActive')is not True or not close((node.get('size')or[0,0])[1],row.get('lineBoxHeight'),.05)):
                diagnostics.append(diagnostic('NATIVE_TTF_LINEBOX_HEIGHT',c['sourceId'],'Active native text height differs from its measured typographic line box'))
    view_refs={v['sourceId']:v for v in rb.get('viewReferences',[])}
    for spec in instruction['components']:
        if spec['convertible'] and spec['type'] in ('cc.Sprite','cc.Label','cc.Button'):
            binding=view_refs.get(spec['sourceId'])
            if not binding or not binding.get('bound') or binding.get('index',-1)<0 or not binding.get('prefabFileId'):
                diagnostics.append(diagnostic('VIEW_REFERENCE_READBACK_MISMATCH',spec['sourceId'],'Serialized native View reference or fileID is missing'))
    return diagnostics


def _coverage_findings(instruction,rb,source_diagnostics,*,earlier,queue_verified,text_proofs):
    """Judge every planned component of this part against its saved counterpart.

    ``earlier`` holds what the other checks of this part found. Whether a missing file explains an object can only be
    told from everything that fails for it, so both lists are marked together."""
    from grea.recovery.unity.unity_verification_contract import coverage_readback, native_diagnostics
    from grea.recovery.prefab.prefab_component_coverage import assess, with_scene_owners
    from grea.recovery.unity.unity_static_family_coverage import merge_sort, gate_layout
    from grea.recovery.unity.unity_scroll_evidence import verify as verify_scroll_static
    diagnostics=[];instruction,rb=with_scene_owners(instruction),with_scene_owners(rb)
    normalized_readback=coverage_readback(rb,None)
    try:normalized_readback=merge_sort(normalized_readback,instruction,rb,queue_verified=queue_verified)
    except ValueError as error:diagnostics.append(diagnostic('STATIC_SORT_COVERAGE_INVALID','staticSortQueue',str(error)))
    normalized_readback,family_proofs=gate_layout(normalized_readback,instruction,rb)
    family_proofs.update(text_proofs)
    coverage=assess(dict(instruction,diagnostics=source_diagnostics),normalized_readback,'unity')
    scroll_static=verify_scroll_static(instruction,rb,coverage)
    diagnostics.extend(scroll_static['diagnostics'])
    family_proofs={**family_proofs,**scroll_static['familyProofs']}
    diagnostics.extend(native_diagnostics(rb.get('diagnostics')))
    diagnostics.extend(coverage.get('diagnostics',[]))
    from grea.recovery.unity.unity_verification_contract import mark_missing_source_assets
    return mark_missing_source_assets(earlier+diagnostics,instruction,coverage),coverage,family_proofs


def _verify_batches(readback,context,instruction,owned_files):
    """Check a large project owner by owner; yield each part's own diagnostics, coverage and proofs."""
    from grea.recovery.unity.unity_readback_batches import batches
    from grea.recovery.unity.unity_mask_clipping_readback import verify as verify_mask_clipping
    for plan,saved in batches(instruction,readback):
        found=[]
        for kind,scene in (('sourcePrefabs',False),('sourceScenes',True)):
            rows={row['sourceId']:row for row in saved[kind]}
            for spec in plan[kind]or[]:
                found.extend(_saved_owner_gaps(context,spec,rows.get(spec['sourceId'],{}),scene=scene))
        if plan['nodes']:
            found.extend(_preview_gaps(context,plan,saved))
            found.extend(verify_mask_clipping(plan,saved,candidate=context['root'],owned_files=owned_files))
        yield _coverage_findings(plan,saved,plan['sourceDiagnostics'],earlier=found,queue_verified=False,text_proofs={})


# Static continuation stages add contracts that name nodes across owners. A package conversion has none of them.
WHOLE_READBACK_CONTRACTS=('staticSortQueue','staticSortContinuation','staticTextContinuationJson','staticTimeMaterialsJson',
                          'spriteOutlineBindingJson','layoutCompletion')
INLINE_READBACK=128*1024**2


def verify(candidate, output, level='static', *, readback_pins=None):
    root=safe(candidate);m=stage_manifest(root);diagnostics=[]
    from ..byte_budgets import record, UNITY_INSTRUCTION
    from grea.recovery.pipeline.export_plan import read_import_instruction
    instruction, instruction_sha = read_import_instruction(root, m, standard.locate(m, 'importPlan'))
    if m.get('buttonMaterialProjection') is not None:
        from grea.recovery.prefab.button_material_retry import projected_instruction
        instruction = projected_instruction(root,m,instruction,instruction_sha)
    from ..sources.containers import fingerprint
    native={};editor='not_run';rb=None;coverage={};raw_native_diagnostics=[];text_family_proofs={}
    saved_meta_observations=[]
    aggregate_proof = None;batched=None
    if level=='editor':
        from ..assets.creator_atlas import verify_readback as verify_named_atlases
        from ..prefab.derived_labels import read_verified_projection, verify_readback
        diagnostics.extend(verify_readback(m, root))
        diagnostics.extend(verify_named_atlases(root,m.get('namedSpriteAtlases')))
        if m.get('derivedLabels'):
            rendered = read_verified_projection(m, root)
            instruction['derivedLabelWidthNodes'] = {row['nodeId'] for view in rendered['prefabs'] for row in view['labels']
                                                     if row['autoWidth'] and row['enabled']}
            del rendered
        readback_path=find_analysis(root,'editor-readback.json')
        if readback_pins is not None and not readback_path.is_file():
            fail('NATIVE_AGGREGATE_INVALID',str(readback_path),'Pinned native receipt missing')
        if not readback_path.is_file():
            diagnostics.append(diagnostic('EDITOR_NOT_RUN','Analysis/Readback/editor-readback.json','Run native import in the declared Editor first'))
        else:
            from grea.recovery.unity.unity_prefab_identity_seed import replay_receipt
            identity_replay = replay_receipt(root, instruction, instruction_sha)
            whole=[key for key in WHOLE_READBACK_CONTRACTS if instruction.get(key)]
            if readback_pins is None and readback_path.stat().st_size > INLINE_READBACK and not whole:
                from grea.recovery.unity.unity_readback_batches import Readback
                batched=Readback(readback_path)
            if readback_pins is not None:
                from grea.recovery.unity.unity_aggregate_readback import read_pair
                rb, aggregate_proof = read_pair(root,instruction,instruction_sha,*readback_pins)
            elif batched is not None:
                rb=batched.light
            else:
                rb=load(read(readback_path,max_bytes=INLINE_READBACK),max_nodes=8_000_000)
            if (rb.get('buttonMaterialProjectionSha256') or None) != (m.get('buttonMaterialProjection') or {}).get('sha256'):
                diagnostics.append(diagnostic('BUTTON_MATERIAL_PROJECTION_READBACK_PIN',str(readback_path),'Native material adapter identity differs'))
            from grea.recovery.editor.native_readback_contract import saved_readback_admission
            raw_native_diagnostics=rb.get('diagnostics')
            admission=saved_readback_admission(rb,gallery=instruction.get('galleryOnly')is True,
                expected_plan_sha256=instruction_sha,
                expected_source_manifest_sha256=instruction.get('sourceManifestSha256'))
            for issue in admission['issues']:
                diagnostics.append(diagnostic(issue['code'],str(readback_path)+'#'+issue['field'],issue['message']))
            native=admission['nativeFiles']
            for relative,expected in native.items():
                file=inside(root,relative)
                if not file.is_file() or fingerprint(file)!=expected:
                    diagnostics.append(diagnostic('NATIVE_FILE_CHANGED',relative,'Native file differs from saved readback'))
            diagnostics.extend(gallery_readback(instruction,rb))
            diagnostics.extend(launch_scene_readback(instruction,rb,root))
            from grea.recovery.prefab.static.prefab_static_completion_readback import verify_assets as verify_retained
            diagnostics.extend(verify_retained(instruction,rb.get('staticRetainedAssetReadback')))
            from grea.recovery.prefab.static.prefab_static_sort_readback import verify as verify_static_sort
            sort_gaps=verify_static_sort(instruction,rb,spine_native_bindings=None)
            diagnostics.extend(sort_gaps)
            if instruction.get('staticTextContinuationJson'):
                from grea.recovery.prefab.static.prefab_static_text_continuation import verify as verify_static_text
                text_result=verify_static_text(instruction,root,rb)
                diagnostics.extend(text_result['diagnostics'])
                text_family_proofs=text_result['family_proofs']
            from grea.recovery.prefab.prefab_sprite_outline_unity_readback import verify as verify_outline_saved
            diagnostics.extend(verify_outline_saved(instruction,root,rb))
            if instruction.get('staticTimeMaterialsJson'):
                from grea.recovery.prefab.static.prefab_static_time_materials import verify as verify_static_time
                time_spec=load(instruction['staticTimeMaterialsJson'].encode('utf-8'))
                time_path=root/'Analysis/Readback/static-time-materials.json'
                time_read=load(read(time_path)) if time_path.is_file() else {}
                expected_owners={b['ownerPrefabId'] for mat in time_spec['materials'] for b in mat['spriteBindings']}
                owner_rows=time_read.get('prefabs',[])
                owner_map={row.get('sourcePrefabId'):row for row in owner_rows if isinstance(row,dict)}
                if len(owner_map)!=len(owner_rows) or set(owner_map)!=expected_owners:
                    diagnostics.append(diagnostic('STATIC_TIME_MATERIAL_OWNER_MISMATCH',str(time_path),'Saved per-Prefab material denominator differs'))
                for owner in expected_owners:
                    local_materials=[]
                    for mat in time_spec['materials']:
                        subset=[b for b in mat['spriteBindings'] if b['ownerPrefabId']==owner]
                        if subset:local_materials.append(dict(mat,spriteBindings=subset))
                    diagnostics.extend(verify_static_time(dict(time_spec,materials=local_materials),
                        dict(time_read,materials=owner_map.get(owner,{}).get('materials',[])),'unity'))

            from grea.recovery.code.js.code_validation import numeric as verify_numeric
            from grea.recovery.prefab.prefab_material_pipeline import verify as verify_material
            diagnostics.extend(verify_material(instruction.get('materialBinding'),rb.get('materialBinding'),'unity'))
            diagnostics.extend(verify_numeric(instruction['components'],rb.get('numericCodeBindings'),'unity','scene',rb.get('numericCodeExercise',[])))
            if (instruction.get('bitmapFonts') or any(a['path'].lower().endswith('.ttf') for a in instruction['assets'])
                    or (instruction.get('systemFontBinding') or {}).get('status')=='prepared'):
                resources=rb.get('tmpResources') or {}
                expected_resources=instruction.get('tmpResources',{})
                if resources.get('status')!='ready' or resources.get('completionProof') not in ('package-completed-event','preexisting-files') or any(resources.get(k)!=expected_resources.get(k) for k in ('packageName','packageVersion','resource')) or not all(resources.get(k) for k in ('archiveSha256','bitmapGuid','distanceGuid','mobileGuid','settingsGuid')):
                    diagnostics.append(diagnostic('TMP_RESOURCES_NOT_VERIFIED','Analysis/Readback/tmp-resources.json','Exact installed package, essential resource import and native shader/settings identities are unverified'))
            if instruction.get('sceneRoundtrip') and rb.get('sceneReopened') is not True:
                diagnostics.append(diagnostic('SCENE_ROUNDTRIP_NOT_VERIFIED','Candidate.unity','Saved scene was not normally closed/reopened before native readback'))
            json_assets={a['id']:a for a in rb.get('jsonAssets',[])}
            actual_prefabs={a['sourceId']:a for a in rb.get('sourcePrefabs',[])}
            from .prefabs import verify_native_relationships
            template_guids=({sid:batched.header('sourcePrefabs',sid,('guid',)).get('guid')for sid in batched.ids('sourcePrefabs')}
                            if batched is not None else {sid:row.get('guid')for sid,row in actual_prefabs.items()})
            diagnostics.extend(verify_native_relationships(instruction.get('prefabInstances',[]),instruction.get('sourcePrefabs',[]),rb.get('prefabInstances'),'scene',template_guids))
            if any(x.get('mountedChildren')or x.get('mountedComponents')for x in instruction.get('prefabInstances',[])):
                diagnostics.extend(verify_native_relationships(instruction['prefabInstances'],instruction.get('sourcePrefabs',[]),rb.get('candidatePrefabInstances'),'candidate-prefab',template_guids))
            from .dynamic_ui import verify_probes
            diagnostics.extend(verify_probes(instruction,rb.get('dynamicUiProbes')))
            context=_readback_context(root,instruction,native,identity_replay,readback_path,rb,template_guids)
            if batched is None:
                for spec in instruction.get('sourcePrefabs')or[]:
                    diagnostics.extend(_saved_owner_gaps(context,spec,actual_prefabs.get(spec['sourceId'],{}),scene=False))
                actual_scenes={a['sourceId']:a for a in rb.get('sourceScenes')or[]}
                for spec in instruction.get('sourceScenes')or[]:
                    diagnostics.extend(_saved_owner_gaps(context,spec,actual_scenes.get(spec['sourceId'],{}),scene=True))
                diagnostics.extend(_preview_gaps(context,instruction,rb))
            for spec in instruction['assets']:
                if spec['kind']=='cc.JsonAsset':
                    actual=json_assets.get(spec['id'],{})
                    if actual.get('textSha256')!=fingerprint(root/spec['path']) or not actual.get('guid'):
                        diagnostics.append(diagnostic('JSON_READBACK_MISMATCH',spec['path'],'Native TextAsset text/identity differs or is absent'))
            if batched is None:
                from grea.recovery.unity.unity_mask_clipping_readback import verify as verify_mask_clipping
                diagnostics.extend(verify_mask_clipping(instruction,rb,candidate=root,
                    owned_files={row['path']:row for row in m['files']}))
            by_id={s['id']:s for s in rb.get('sprites',[])}
            for spec in instruction['textures']:
                actual=by_id.get(spec['id'])
                meta=(root/(spec['path']+'.meta')).read_text() if (root/(spec['path']+'.meta')).is_file() else ''
                scaled=max(spec['size'])>LARGEST_PICTURE
                if scaled and actual and picture_was_scaled(spec,actual):
                    diagnostics.append(diagnostic('PICTURE_SCALED_DOWN',spec['path'],f"The picture was scaled from {spec['size'][0]}x{spec['size'][1]} to fit Unity's limit"))
                elif not actual or actual.get('size')!=spec['size'] or actual.get('border')!=spec['border']:
                    diagnostics.append(diagnostic('SPRITE_READBACK_MISMATCH',spec['path'],'Native sprite size or border mismatch'))
                if not actual or actual.get('guid','') not in meta or not actual.get('fileId'):
                    diagnostics.append(diagnostic('SPRITE_READBACK_MISMATCH',spec['path'],'Native sprite GUID/fileID mismatch'))
            if rb.get('editableRoundtrip')is not True:
                diagnostics.append(diagnostic('EDITABLE_ROUNDTRIP_NOT_VERIFIED',standard.locate(m,'editableProbe'),'Native edit/save/reopen proof is absent or failed'))
            by_font={f['id']:f for f in rb.get('fonts',[])}
            for spec in instruction.get('bitmapFonts',[]):
                actual=by_font.get(spec['id'])
                if not actual or actual.get('glyphCount',0)<len(spec['glyphs']) or not close(actual.get('pointSize'),spec['pointSize']) or not close(actual.get('lineHeight'),spec['lineHeight']):
                    diagnostics.append(diagnostic('BITMAP_FONT_READBACK_MISMATCH',spec['id'],'Saved static font glyph count or metrics differ'))
                if spec.get('atlasGuid') and (not actual or actual.get('atlasGuid')!=spec['atlasGuid'] or actual.get('materialAtlasGuid')!=spec['atlasGuid']):
                    diagnostics.append(diagnostic('BITMAP_ATLAS_READBACK_MISMATCH',spec['id'],'Saved font and material must reference the original atlas GUID'))
            for required in (standard.locate(m,'previewPrefab'),standard.locate(m,'previewScene')):
                if required not in native:
                    diagnostics.append(diagnostic('NATIVE_ARTIFACT_MISSING',required,'No saved native artifact hash'))
            from ..assets.animation import verify_native
            diagnostics.extend(verify_native(instruction.get('animations',[]),rb.get('animations',[]),native))
            editor='partial' if rb.get('diagnostics') else 'pass'
            # These diagnostics are emitted only after exact static native checks;
            # keep their unexecuted dynamic behavior separate from Editor failure.
            dynamic_boundaries={'SPINE_DYNAMIC_BEHAVIOR_INCOMPLETE','ANIMATION_DYNAMIC_CURVES_NOT_LOWERED'}
            if any(d['code']not in dynamic_boundaries|{'EDITOR_NOT_RUN'} for d in diagnostics):editor='fail'
    for item in m['files']:
        path=inside(root,item['path'])
        expected=native.get(item['path']) if level=='editor' and item['path'].endswith('.meta') else item['sha256']
        if expected is None: expected=item['sha256']
        changed=not path.is_file() or fingerprint(path)!=expected
        if changed and level=='editor' and item['path']=='ProjectSettings/ProjectVersion.txt' and path.is_file():
            from .common import normalized_unity_version
            changed=not normalized_unity_version(read(path),UNITY_EDITOR)
        if changed and level=='editor' and item['path']=='ProjectSettings/ProjectSettings.asset' and path.is_file():
            from .common import completed_player_settings
            changed=not completed_player_settings(read(path))
        if changed:
            diagnostics.append(diagnostic('GENERATED_FILE_CHANGED',item['path'],'Missing or modified generated file'))
    from ..identities import verify as verify_assigned
    identity_gaps=verify_assigned(root,m);diagnostics.extend(identity_gaps)
    if identity_gaps and editor in ('pass','partial'):editor='fail'
    guids={}
    for path in (root/'Assets').rglob('*.meta'):
        for line in path.read_text(encoding='utf-8').splitlines():
            if line.startswith('guid: '):
                value=line[6:]
                if value in guids:
                    diagnostics.append(diagnostic('DUPLICATE_TARGET_GUID',str(path.relative_to(root)),'GUID duplicates '+guids[value]))
                guids[value]=str(path.relative_to(root))
    for item in instruction['textures']+instruction['assets']:
        if not inside(root,item['path']).is_file():
            diagnostics.append(diagnostic('TARGET_REFERENCE_MISSING',item['path'],'Import resource does not exist'))
    adapter=root/standard.locate(m,'importer')
    if not adapter.is_file() or list((root/'Assets').rglob('ir.json')):
        diagnostics.append(diagnostic('TARGET_LAYOUT_INVALID','Assets','Missing Editor adapter or runtime IR found'))
    if standard.current(m):
        from ..layout.verify import scan
        diagnostics.extend(scan([f['path'] for f in m['files']]))
    from grea.recovery.unity.unity_verification_contract import statuses, deduplicate_diagnostics
    family_proofs={}
    if batched is not None:
        from grea.recovery.unity.unity_batched_report import write_batched_report
        with batched:
            return write_batched_report(new_output(output,[root]),root,m,instruction,instruction_sha,diagnostics,batched,
                _verify_batches(batched,context,instruction,{row['path']:row for row in m['files']}),editor)
    if level=='editor' and rb is not None:
        diagnostics,coverage,family_proofs=_coverage_findings(instruction,rb,instruction.get('sourceDiagnostics',m.get('diagnostics',[])),
                                                              earlier=diagnostics,queue_verified=not sort_gaps,text_proofs=text_family_proofs)
    diagnostics=deduplicate_diagnostics(diagnostics)
    from grea.recovery.unity.unity_diagnostic_resolution import reconcile
    reconciliation=reconcile(diagnostics,coverage,family_proofs=family_proofs)
    diagnostics=reconciliation['diagnostics']
    dimensions=statuses(editor,diagnostics,coverage,level)
    out=new_output(output,[root])
    result=dict(schemaVersion=1,toolVersion=__version__,candidateManifestSha256=fingerprint(root/'manifest.json'),
                diagnostics=diagnostics,staticValidation='conflict' if any(d['code'] in ('GENERATED_FILE_CHANGED','DUPLICATE_TARGET_GUID','TARGET_REFERENCE_MISSING','TARGET_LAYOUT_INVALID','NATIVE_FILE_CHANGED','ASSIGNED_NATIVE_IDENTITY_CHANGED','LAYOUT_FORBIDDEN_NAME') for d in diagnostics) else 'pass',
                componentCoverage=coverage,nativeDiagnostics=raw_native_diagnostics,
                diagnosticResolution=reconciliation['summary'],
                savedGeneratedMetaReadback=saved_meta_observations,**dimensions,
                visualValidation='not_run',businessValidation='not_run')
    from grea.recovery.unity.unity_verification_contract import unresolved_diagnostics
    current_diagnostics=unresolved_diagnostics(diagnostics,coverage)
    result['byteBudgets'] = [record('unityImportInstruction', UNITY_INSTRUCTION,
                                    (root / standard.locate(m, 'importPlan')).stat().st_size, basis='file size')]
    if aggregate_proof is not None:
        result['aggregateReadback']=aggregate_proof
    result['currentDiagnosticCounts']={key:len(rows)for key,rows in current_diagnostics.items()}
    result['verificationScope']=('resource-gallery' if locals().get('instruction',{}).get('galleryOnly')is True else 'saved-source-node-subset')if level=='editor' else 'generated-files'
    completion_blockers=list(current_diagnostics['blocking'])
    required=('staticValidation','nativeStaticValidation','staticPresentationValidation')if level=='editor' else('staticValidation',)
    completion_blockers.extend(key for key in required if result.get(key)!='pass')
    if aggregate_proof is not None:
        from grea.recovery.unity.unity_aggregate_readback import write_verified_report
        return write_verified_report(out,result,completion_blockers)
    write_json(out/'verification.json',result)
    return finish(out,result,blocking_diagnostics=completion_blockers)


def handoff(candidate, output):
    from ..sources.containers import fingerprint
    root=safe(candidate)
    package=load(read(find_analysis(root,'handoff.json')))
    out=new_output(output,[root])
    package['candidateManifestSha256']=fingerprint(root/'manifest.json')
    write_json(out/'handoff.json',package)
    lines=['# AI接续工作包','', '这是候选工程，Editor/原版画面对照/业务分别按验证记录处理。',
           '仅修改目标的 Manual/manual 区；生成区需要明确解除所有权后才可手改。','']
    for task in package['tasks']:
        lines.extend(['## '+task.get('moduleName',task.get('module','Module'))+' / '+task.get('rootCause',task['taskId']),'',
                      '任务：'+task['taskId'],
                      '来源：'+str(task['sourceRefs']),
                      '目标：'+', '.join(task['generatedTargets']),
                      '根因：'+task.get('rootCause','unknown')+'；详细诊断 '+str(len(task['gaps']))+' 条，见同目录 handoff.json。',
                      '摘要：'+'; '.join(dict.fromkeys(g['code'] for g in task['gaps'])),
                      '验证：'+', '.join(task['verificationScope']),''])
    (out/'HANDOFF.md').write_text('\n'.join(lines)+'\n',encoding='utf-8', newline='\n')
    return finish(out,dict(schemaVersion=1,diagnostics=[],tasks=len(package['tasks']),toolVersion=__version__))
