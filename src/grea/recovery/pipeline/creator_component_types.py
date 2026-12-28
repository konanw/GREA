"""Emit the registered SDK prototype chains used by the native Unity component adapters."""
import json
from pathlib import Path

from grea.recovery.sources.creator_component_state import EQUIVALENT, FAMILIES, SORT_QUEUE24, STORAGE, TYPES24, TYPES38

ROOT = Path(__file__).parents[1]


def supported(baseline):
    return TYPES24 if baseline == '24' else TYPES38 | {'cc.UITransform'}


# Operations supplied by the per-family native state adapters, in addition to their authored fields.
OPERATIONS = {
    'Graphics': 'moveTo lineTo rect circle ellipse quadraticCurveTo bezierCurveTo close clear stroke fill',
    'UITransform': 'width height contentSize anchorX anchorY anchorPoint setContentSize setAnchorPoint convertToNodeSpaceAR convertToWorldSpaceAR',
    'Layout': 'updateLayout', 'BlockInputEvents': 'onEnable onDisable',
    'ScrollView': 'scrollToTop scrollToBottom scrollToLeft scrollToRight scrollToTopLeft scrollToTopRight '
                  'scrollToBottomLeft scrollToBottomRight getMaxScrollOffset getScrollOffset scrollToOffset stopAutoScroll',
    'ToggleContainer': 'toggleItems', 'EditBox': 'focus blur isFocused',
    'RigidBody': 'applyForceToCenter applyLinearImpulse getMass',
    'PhysicsBoxCollider': 'apply', 'PhysicsCircleCollider': 'apply', 'PhysicsPolygonCollider': 'apply',
    'AudioSource': 'currentTime isPlaying play pause resume stop playOneShot',
    'ParticleSystem': 'particleCount resetSystem stopSystem', 'MotionStreak': 'reset',
    'MeshRenderer': 'getMaterial setMaterial',
    'Skeleton': 'setSkin findAnimation setMix setAnimation addAnimation getCurrent clearTrack clearTracks '
                'setToSetupPose setBonesToSetupPose setSlotsToSetupPose '
                'setAnimationCacheMode isAnimationCached invalidAnimationCache updateAnimationCache',
}


def bindings(baseline):
    paths = set(supported(baseline))
    paths.add('cc.Label.Overflow')
    paths.update('cc.Label.Overflow.'+mode for mode in ('NONE','CLAMP','SHRINK','RESIZE_HEIGHT'))
    sdk = json.loads((ROOT / 'sources' / f'creator{baseline}-api.json').read_bytes())
    docs = {page['owner']: set(page.get('properties', ())) | set(page.get('methods', ())) for page in sdk['pages']}
    for name in supported(baseline):
        short = name.rsplit('.', 1)[-1]
        family = EQUIVALENT.get(short, short)
        members = set(OPERATIONS.get(family, '').split())
        members.update(key for names in FAMILIES.get(family, {}).values() for key in names.split())
        if family == 'Skeleton':
            members.update('set'+level+signal+'Listener' for level in ('', 'Track')
                           for signal in ('Start','Interrupt','End','Dispose','Complete','Event'))
        doc_name = 'cc.' + name if baseline == '38' and family == 'Skeleton' else name
        for owner in {name, doc_name}:
            paths.add(owner)
            for key in members & docs.get(doc_name, set()):
                paths.add(f'{owner}.prototype.{key}')
    if baseline=='24':
        paths.update({'cc.RenderComponent','cc.Assembler','cc.Assembler2D','cc.Assembler.init','cc.Assembler.register',
                      'cc.RenderFlow.registerValidate','cc.RenderFlow.validateRenderers','cc.Material',
                      'cc.Material.create','cc.Material.getBuiltinMaterial','cc.MaterialVariant','cc.MaterialVariant.create'})
        paths.update(('cc.Camera.main', 'cc.Camera.cameras', 'cc.Camera.findCamera'))
        camera_members = ('render', 'targetTexture', 'clearFlags', 'backgroundColor', 'containsNode', 'depth', 'cullingMask')
        paths.update(f'cc.Camera.{receiver}.{member}' for receiver in ('prototype', 'main') for member in camera_members)
        paths.update('cc.Camera.ClearFlags.'+key for key in ('COLOR','DEPTH','STENCIL'))
        renderer='cc.RenderComponent'
        methods='getMaterial getMaterials setMaterial materials _resetAssembler _updateColor _activateMaterial markForValidate markForRender setVertsDirty disableRender'
    else:
        paths.update(('cc.internal.SpineSkeleton', 'cc.internal.SpineSkeletonData'))
        paths.update(('cc.Button.EventType', 'cc.Button.EventType.CLICK',
                      'cc.Toggle.EventType', 'cc.Toggle.EventType.CLICK', 'cc.Toggle.EventType.TOGGLE'))
        paths.add('sp.Skeleton.prototype.updateSocketCaches')
        paths.add('cc.UIRenderer.prototype.color')
        paths.add('cc.UITransformComponent')
        paths.update('cc.UITransformComponent.prototype.'+key for key in OPERATIONS['UITransform'].split())
        paths.update(('cc.Node.prototype._uiProps', 'cc.UITransform.prototype.__preload',
                      'cc.UITransform.prototype.onDestroy'))
        renderer='cc.UIRenderer'
        paths.add(renderer)
        methods='getMaterial setMaterial getSharedMaterial setSharedMaterial getMaterialInstance setMaterialInstance getRenderMaterial markForUpdateRenderData _markForUpdateRenderData requestRenderData destroyRenderData renderData updateRenderer fillBuffers'
    paths.update(renderer+'.prototype.'+key for key in methods.split())
    enum_owners = ['sp.Skeleton.AnimationCacheMode']
    if baseline == '38':
        for ns in ('sp', 'cc.sp'):
            enum_owners.extend(f'{ns}.{enum}' for enum in ('AnimationCacheMode', 'SpineAnimationCacheMode'))
        enum_owners.append('cc.sp.Skeleton.AnimationCacheMode')
    for owner in enum_owners:
        paths.add(owner)
        paths.update(f'{owner}.{mode}' for mode in ('REALTIME', 'SHARED_CACHE', 'PRIVATE_CACHE'))
        if baseline == '38':
            paths.add(owner+'.UNSET')
    if baseline == '24':
        paths.update(('cc.Canvas.instance', 'cc.Canvas.prototype.applySettings',
                      'sp.Skeleton.prototype.__preload', 'sp.Skeleton.prototype.update', 'sp.Skeleton.prototype.paused'))
    return paths


def registrations(baseline, *, sort_queue=False):
    catalog = json.loads((ROOT / 'sources' / f'creator{baseline}-components.json').read_bytes())
    by_name = {row['name']: row for row in catalog['classes']}
    remaining = supported(baseline)
    if baseline == '24' and sort_queue:
        by_name.update({name: {'name': name, 'parent': parent} for name, parent in SORT_QUEUE24.items()})
        remaining |= SORT_QUEUE24.keys()
    lines, visited = [], {'cc.Component'}

    def add(name):
        if name in visited:
            return
        row = by_name[name]
        parent = row['parent'] if row['parent'] in by_name else 'cc.Component'
        add(parent)
        path = name if '.' in name else 'cc.' + name
        parent_path = parent if '.' in parent else 'cc.' + parent
        args = [json.dumps(path), json.dumps(parent_path), 'true' if name in remaining else 'false']
        args.extend(json.dumps(alias) for alias in row.get('aliases', ()))
        lines.append('            Register(' + ', '.join(args) + ');')
        visited.add(name)

    for name in sorted(remaining):
        add(name)
    return '\n'.join(lines)


def authored_template(template):
    types={'int':'int', 'float':'float', 'double':'double', 'uint':'uint', 'string':'string', 'bool':'bool', 'size':'Dimensions',
           'vec':'Vector2','vecs':'Vector2[]','ref':'Reference','events':'Handler[]','color':'Color32'}
    converters={'size':'SizeValue({})','vec':'Vec({})','vecs':'new Values({}.Select(Vec).ToArray())',
                'color':'ColorValue({})','ref':'resolve({})','events':'{} ?? Array.Empty<Handler>()'}
    cases,classes,backing=[],[],[]
    for family,fields in FAMILIES.items():
        name=family+'Values'
        for alias in [family, *(k for k,v in EQUIVALENT.items() if v==family)]:
            path=('sp.' if family=='Skeleton' else 'cc.')+alias
            cases.append(f'                case "{path}":')
            backing.append(f'                case "{path}":')
        cases.append(f'                    settings=typeof({name});break;')
        lines=[f'        [Serializable] public sealed class {name} : CreatorAuthored','        {']
        writes=[]; refs=[]
        backing.append('                    switch (stored) {')
        for kind,names in fields.items():
            for key in names.split():
                aliases = STORAGE.get((family,key),(key,'_'+key,'_N$'+key))
                options = ' '.join('case '+json.dumps(k)+':' for k in dict.fromkeys((*aliases,key)))
                backing.append(f'                        {options} return "{key}";')
                value='v_'+key
                lines.append(f'            public bool has_{key}; public {types[kind]} {value};')
                conversion=converters.get(kind,'{}').format(value)
                writes.append(f'                if(has_{key}) put("{key}",{conversion});')
                if kind=='ref':
                    refs.append(f'                if(has_{key})yield return {value};')
                elif kind=='events':
                    refs.append(f'                if({value}!=null)foreach(var e in {value})yield return e.target;')
        backing.append('                        default: return null;\n                    }')
        if refs:
            lines.extend(['            internal override IEnumerable<Reference> References()', '            {', *refs, '            }'])
        lines.extend(['            internal override void Apply(Action<string,object> put,Func<Reference,object> resolve)',
                      '            {', *writes,'            }','        }'])
        classes.append('\n'.join(lines))
    return template.replace('@@INHERITED_STORAGE@@','\n'.join(backing)).replace('@@SEED_TYPES@@','\n'.join(cases)).replace('@@SEED_CLASSES@@','\n\n'.join(classes))

def render_module(baseline, host):
    from .creator_runtime_module import compile_unit
    files, registrations = {}, []
    # Scripts may extend cc.Button; what such a class inherits in 2.4 is a module of its own.
    for part in ('Renderer', 'Button') if baseline == '24' else ('Renderer',):
        name = 'Creator' + baseline + part
        emitted, register = compile_unit((ROOT/'targets'/(name+'.js')).read_bytes(), f'grea/creator{baseline}/{part.lower()}', host, name)
        files.update(emitted)
        registrations.append(register)
    return files, '\n'.join(registrations)
