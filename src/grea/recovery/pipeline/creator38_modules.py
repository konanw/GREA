"""Index source System.register declarations, explicit roots and their dependency paths."""
import json
import posixpath
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

from grea.recovery.io import encoded, sha
from .creator_package_surface import ROOT, analyze
from . import creator_api_families

ENGINE_SCAN = 'creator38-system-modules.cjs'
MODULES = ROOT + '/creator38-modules.json'
COMMONJS_ENTRY = 'commonjs-entry'


def engine_file(row):
    return 'cocos-js' in PurePosixPath(row['localPath']).parts


def resolve(name, parent, names):
    if name in names or not name.startswith('.'):
        return name
    scheme, sep, rest = parent.partition(':///')
    path = rest if sep else parent
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
    return scheme + sep + joined if sep else joined


def resolve_commonjs(name, parent):
    """Use the same root-bounded resolution as the generated value runtime."""
    parts = parent.split('/')[:-1] if name.startswith(('./', '../')) else []
    for part in name.split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            if parts:
                parts.pop()
        else:
            parts.append(part)
    path = '/'.join(parts)
    return path if path.endswith('.js') else path+'.js'


def startup_scripts(rows, spool, containers):
    """Locate the exact CommonJS wrappers named by a single published settings file."""
    settings = []
    for row in rows:
        path = PurePosixPath(row['localPath'])
        if not path.name.startswith('settings.') or path.suffix != '.json':
            continue
        try:
            data = json.loads((spool/row['sha256']).read_bytes())
        except (ValueError, UnicodeError):
            continue
        if isinstance(data, dict) and str(data.get('CocosEngine', '')).startswith('3.'):
            settings.append((row, data))
    if len(settings) != 1 or not isinstance(settings[0][1].get('jsList'), list):
        return []
    row, data = settings[0]
    aliases = defaultdict(list)
    for name in containers:
        aliases[resolve_commonjs(name,'')].append(name)
    result = []
    for index, request in enumerate(data['jsList']):
        item = dict(index=index, request=request, settingsPath=row['path'], settingsSha256=row['sha256'])
        if isinstance(request, str) and request and not request.startswith('/'):
            relative = request if request.startswith(('./', '../')) else './'+request
            candidates = {resolve_commonjs(relative,row['localPath']), resolve_commonjs(request,'')}
            matches = sorted({name for candidate in candidates for name in aliases.get(candidate,[])})
            if len(matches) == 1:
                source = containers[matches[0]]
                item.update(id=matches[0], path=source['path'], sourceSha256=source['sourceSha256'],
                            declaration=source['declaration'])
        result.append(item)
    return result


def sources(rows, spool):
    packages, engines, modules, entries, faults = [], [], {}, [], []
    containers, duplicate_containers = {}, set()
    uses, possible = defaultdict(Counter), defaultdict(Counter)
    duplicates = set()
    settings, bundles = [], defaultdict(list)
    shards = {}
    for row in sorted(rows, key=lambda r: r['path']):
        if row['category']=='Bundle' or (row['suffix']=='.json' and PurePosixPath(row['localPath']).name.startswith('settings.')):
            try:
                config = json.loads((spool/row['sha256']).read_bytes())
                if row['category']=='Bundle':
                    bundles[config['name']].append((row,config))
                elif isinstance(config,dict) and str(config.get('CocosEngine','')).startswith('3.'):
                    settings.append((row,config))
            except (UnicodeError, ValueError, KeyError): pass
        if row['category'] != 'Code' or row['suffix'] not in ('.js', '.mjs', '.ts'):
            continue
        raw = (spool/row['sha256']).read_bytes()
        if sha(raw) != row['sha256']:
            raise ValueError('Creator 38 source digest changed')
        try:
            doc = analyze(ENGINE_SCAN, raw)
            if engine_file(row):
                engines.append((row, doc))
                continue
            usage = analyze('cocos-member-scan.cjs', raw)
        except ValueError as error:
            faults.append(dict(path=row['path'], sha256=row['sha256'], reason=str(error)))
            continue
        for dest, name in [(uses, 'members'), (possible, 'uncertainMembers')]:
            for key, ops in usage[name].items():
                dest[key][row['sha256']] = len(ops)
        shard = ROOT+'/Sources/'+row['sha256']+'.json'
        shards[shard] = encoded(usage)
        packages.append(dict(path=row['path'], sha256=row['sha256'], entry=False, sourceMap=shard, nodeReceivers=usage.get('nodeReceivers', {})))
        for item in doc.get('containers', []):
            span = item['declaration']
            declaration = raw[span['start']:span['end']]
            if sha(declaration) != span['sha256']:
                raise ValueError('Creator 38 container source span differs')
            name = item['id']
            if name in containers and containers[name]['declaration']['sha256'] != span['sha256']:
                duplicate_containers.add(name)
            else:
                containers[name] = dict(item, path=row['path'], sourceSha256=row['sha256'], code=declaration.decode())
        embedded_engine = [m for m in doc['modules'] if 'cocos-js' in PurePosixPath(m.get('container', '')).parts]
        if embedded_engine:
            names = {m.get('id') or m.get('container') for m in embedded_engine}
            engine_doc = dict(doc, modules=embedded_engine, candidates=[c for c in doc['candidates'] if c['module'] in names])
            engines.append((row, engine_doc))
        for module in doc['modules']:
            if module in embedded_engine:
                continue
            name = module['id'] or module.get('container') or row['localPath']
            span = module['factory']
            factory = raw[span['start']:span['end']]
            if sha(factory) != span['sha256']:
                raise ValueError('Creator 38 factory source span differs')
            if name in modules and modules[name]['factory']['sha256'] != span['sha256']:
                duplicates.add(name)
            else:
                modules[name] = dict(module, id=name, path=row['path'], sourceSha256=row['sha256'], code='function(){return {execute:function(){}};}' if module.get('registrationOnly') else factory.decode())
        for item in doc['imports']:
            if item.get('kind') == 'entry':
                entries.append(dict(path=row['localPath'], specifier=item['specifier'], location=item['location']))
            elif item.get('kind') == COMMONJS_ENTRY:
                entries.append(dict(item, id=item['specifier'], path=row['path'], sourceSha256=row['sha256']))
    if 'cc' in modules: duplicates.add('cc')
    for name in sorted(duplicates):
        modules.pop(name)
        faults.append(dict(module=name, reason='ambiguous module declarations'))
    for name in sorted(duplicate_containers):
        containers.pop(name)
        faults.append(dict(container=name, reason='ambiguous container declarations'))
    for m in modules.values():
        m['resolved'] = [resolve(dep,m['id'],modules) for dep in m['dependencies']]
    for item in entries:
        if item.get('kind') != COMMONJS_ENTRY:
            item['id'] = resolve(item['specifier'],item['path'],modules)
    viewport = None
    for row, config in settings:
        resolution = config.get('screen',{}).get('designResolution',{}) or config.get('designResolution',{})
        if len(settings)==1 and isinstance(resolution,dict) and all(type(resolution.get(k)) in (int,float) and 0<resolution[k]<=1e7 for k in ('width','height')) and type(resolution.get('policy')) is int and 0<=resolution['policy']<=4:
            viewport = dict(width=resolution['width'],height=resolution['height'],policy=resolution['policy'],sourceSha256=row['sha256'])
        for bundle in config.get('assets',{}).get('preloadBundles',[]):
            if not isinstance(bundle,dict): continue
            name = bundle.get('bundle')
            if not isinstance(name,str) or len(bundles[name])!=1: continue
            alias = 'virtual:///prerequisite-imports/'+name
            root = modules.get(alias)
            if not root or 'aliasEvidence' not in root: continue
            config_row, _ = bundles[name][0]
            root_dir = PurePosixPath(root['path']).parent
            if root_dir != PurePosixPath(config_row['path']).parent: continue
            entries.append(dict(kind='bundle-prerequisite',id=alias,path=row['path'],specifier=alias,
                                settingsSha256=row['sha256'],bundleConfigSha256=config_row['sha256'],location=root['aliasEvidence']))
    for item in entries:
        if item.get('kind') != COMMONJS_ENTRY:
            continue
        container = containers.get(item['id'])
        if not container or container['path'] != item['path'] or container['sourceSha256'] != item['sourceSha256']:
            reason = 'CommonJS entry container is missing or ambiguous'
            location = item['location']
        elif item.get('unconvertedSetup'):
            reason = 'CommonJS entry depends on unconverted top-level setup'
            location = item['unconvertedSetup']['location']
        elif len(entries) != 1:
            reason = 'CommonJS entry is ambiguous with other startup entries'
            location = item['location']
        else:
            continue
        item['blockedReason'] = reason
        faults.append(dict(path=item['path'],entry=item['id'],location=location,reason=reason))
    ids = {e['id'] for e in entries if e.get('kind') != COMMONJS_ENTRY}
    entry_hashes = {m['sourceSha256'] for m in modules.values() if m['id'] in ids}
    entry_hashes.update(e['sourceSha256'] for e in entries if e.get('kind') == COMMONJS_ENTRY)
    for item in packages:
        item['entry'] = item['sha256'] in entry_hashes
    return modules, entries, engines, packages, uses, possible, shards, faults, viewport, containers


def method_index(providers):
    """Project unambiguous public methods backed by exact original declarations."""
    docs = json.loads(creator_api_families.REFERENCES['3.8'].read_bytes())
    pages = {p['owner']: p for p in docs['pages']}
    paths = defaultdict(dict)
    facade = defaultdict(set)
    for row,doc in providers:
        if not row.get('sdk') and PurePosixPath(row['path']).name=='cc.js':
            for module in doc['modules']:
                for alias in module['reexports']:
                    target = resolve(alias['from'],row['path'],set())
                    facade[target,alias['imported']].add(alias['public'])
    for source, doc in providers:
        for item in doc['candidates']:
            exported = item['owner'] or item['name']
            aliases = facade.get((source['path'],exported), {exported})
            if len(aliases)!=1: continue
            public = next(iter(aliases))
            owner = 'cc.'+public if item['owner'] else 'cc'
            page = pages.get(docs['aliases'].get(owner,owner), {})
            name, receiver = (item['name'] if item['owner'] else public), item['receiver']
            if name not in page.get('methods', ()) or receiver=='static' and name not in page['staticMethods']:
                continue
            if source.get('sdk') and '/fs/cocos/' not in (item['module'] or ''):
                continue
            path = owner + ('.prototype.' if receiver=='instance' else '.') + name
            paths[path][item['valueEvidence']['sha256']] = dict(item, path=path, sourceSha256=doc['sourceSha256'])
    return {k: next(iter(v.values())) for k,v in sorted(paths.items()) if len(v)==1}, sorted(k for k,v in paths.items() if len(v)>1)


def sdk_provider():
    """Use the published SDK when available. Pin its identity in every generated candidate."""
    import os
    from grea.recovery.sources.compiled import fail
    override = os.environ.get('GREA_CREATOR38_ENGINE')
    default = Path('/Applications/Cocos/Creator/3.8.8/CocosCreator.app/Contents/Resources/resources/3d/engine')
    root = Path(override).expanduser() if override else default
    path = root/'bin/.cache/dev/preview/bundled/index.js'
    if not path.is_file():
        if override:
            fail('CREATOR38_SDK_MISSING',str(path),'Expected the installed Creator 3.8 engine preview bundle')
        return []
    version = json.loads((root/'package.json').read_bytes()).get('version','')
    if not version.startswith('3.8.'):
        fail('CREATOR38_SDK_VERSION',str(root),'Expected a Creator 3.8 SDK')
    raw = path.read_bytes()
    doc = analyze(ENGINE_SCAN,raw)
    return [(dict(path='bin/.cache/dev/preview/bundled/index.js',sdk=True,version=version,sha256=sha(raw)),doc)]
