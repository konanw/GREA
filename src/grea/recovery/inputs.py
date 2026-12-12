"""Explicit local input-set contract; no sibling discovery or network resolution."""
import re
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from .io import safe, read, load, sha, inside
from .sources.compiled import fail


def input_set(path):
    path=safe(path);raw=read(path);data=load(raw)
    from .sources.creator_versions import BUNDLE
    if data.get('schemaVersion')!=1 or not BUNDLE.fullmatch(str(data.get('sourceProfile'))) and data.get('sourceProfile') not in ('cocos-2.4.15-bundle','cocos-2.4.15-project','cocos-3.8.7-bundle','cocos-3.4.1-bundle','cocos-2.4.11-bundle','cocos-2.1.2-resource','generic-image-resources-v1','egret-custom-resource-plist-v1'):
        fail('INPUT_SET_SCHEMA',str(path),'Expected input-set schema 1 and explicit supported sourceProfile')
    from .sources.containers import MAX_TOTAL,MAX_EXPLICIT_TOTAL
    limits=data.get('limits',{})
    if not isinstance(limits,dict) or set(limits)-{'maxInputBytes', 'maxDirectoryBytes'}:
        fail('INPUT_SET_LIMITS',str(path),'Expected maxInputBytes or maxDirectoryBytes')
    max_input_bytes=limits.get('maxInputBytes',MAX_TOTAL)
    if type(max_input_bytes)is not int or not 1<=max_input_bytes<=MAX_EXPLICIT_TOTAL:
        fail('INPUT_SET_LIMITS',str(path),'maxInputBytes must be an integer in 1..8GiB; default 2048 MiB')
    directory_bytes = limits.get('maxDirectoryBytes')
    if 'maxDirectoryBytes' in limits and (type(directory_bytes) is not int or not 1 <= directory_bytes <= max_input_bytes):
        fail('INPUT_SET_LIMITS', str(path), 'maxDirectoryBytes must be a positive integer within maxInputBytes')
    inputs=data.get('inputs')
    if not isinstance(inputs,list) or not 1<=len(inputs)<=16:
        fail('INPUT_SET_SCHEMA',str(path),'Expected 1..16 explicit local inputs')
    known={};seen=set();roots=[]
    game=data.get('game',{})
    if not isinstance(game,dict): fail('INPUT_SET_SCHEMA','game','Expected identity object')
    for field in ('gameId','appId','version','engineVersion'):
        if game.get(field) is not None: known[field]=game[field]
    for entry in inputs:
        name=entry.get('id')
        if not isinstance(name,str) or not re.fullmatch('[A-Za-z0-9_-]{1,64}',name) or name.casefold() in seen:
            fail('INPUT_SET_ID',str(name),'Expected unique simple root ID')
        seen.add(name.casefold());root=safe(path.parent/entry['path'])
        identity=entry.get('identity',{})
        if not isinstance(identity,dict): fail('INPUT_SET_SCHEMA',name,'Expected identity object')
        for field in ('gameId','appId','version','engineVersion'):
            value=identity.get(field)
            if value is not None:
                if not isinstance(value,str) or not value: fail('INPUT_SET_SCHEMA',name,'Identity values must be nonempty strings or null')
                if field in known and known[field]!=value:
                    fail('INPUT_IDENTITY_CONFLICT',name,'Conflicting '+field+' across explicit roots')
                known[field]=value
        config=entry.get('config')
        if config is not None:
            config=inside(root,config)
            if not config.is_file(): fail('INPUT_CONFIG_MISSING',name,'Declared config is unavailable')
        cache=entry.get('cacheList')
        cache_path=inside(root,cache) if cache else None
        cache_kind=entry.get('cacheKind') or ('temp' if cache_path and cache_path.name=='tempFileList.json' else 'cache')
        if cache_path and (not cache_path.is_file() or cache_kind not in ('cache','temp','legacy-flat')):
            fail('INPUT_CACHE_SCHEMA',name,'Expected an existing explicit cache/temp list')
        roots.append(dict(id=name,path=root,config=config,cacheList=cache_path,cacheKind=cache_kind,
                          maxDirectoryBytes=directory_bytes))
    for i,root in enumerate(roots):
        for other in roots[i+1:]:
            a,b=root['path'],other['path']
            if a==b or a.is_relative_to(b) or b.is_relative_to(a):
                fail('INPUT_ROOT_OVERLAP',root['id'],'Explicit roots must not overlap')
    provenance=data.get('provenance');verified_relation=False
    if provenance:
        evidence=safe(path.parent/provenance['sourceManifest'])
        raw_evidence=read(evidence)
        if sha(raw_evidence)!=provenance.get('sha256'): fail('INPUT_PROVENANCE_CHANGED',str(evidence),'Source receipt differs')
        prior=load(raw_evidence)
        for root in roots:
            if safe(prior.get('sourceRoots',{}).get(root['id'],'/nonexistent'))!=root['path']:
                fail('INPUT_PROVENANCE_MISMATCH',root['id'],'Root absent from declared frozen source relation')
        verified_relation=True
    frame=data.get('configJsonFrame')
    if frame is not None:
        from .assets.json_frame import validate
        validate(frame)
    origins = data.get('fragmentTextureOrigins', {})
    if (not isinstance(origins, dict) or any(
            not re.fullmatch(r'[^:\s/]+:[^:\s/]+', identity) or origin != 'top-left'
            for identity, origin in origins.items())):
        fail('INPUT_TEXTURE_ORIGINS', 'fragmentTextureOrigins',
             'Expected a mapping of effect source IDs (bundle:uuid) to top-left')
    captured=data.get('remoteAssets',[])
    if not isinstance(captured,list) or len(captured)>4096:
        fail('INPUT_REMOTE_SCHEMA','remoteAssets','Expected at most 4096 explicit captured assets')
    roots_by_id={root['id']:root['path'] for root in roots}
    urls=set();paths=set();remote=[]
    from .sources.containers import MAX_FILE
    for item in captured:
        if not isinstance(item,dict) or set(item)-{'url','sourcePath','sha256','kind','logicalKey'}:
            fail('INPUT_REMOTE_SCHEMA','remoteAssets','Expected explicit URL, source identity and optional config key')
        url=item.get('url');source=item.get('sourcePath');digest=item.get('sha256');kind=item.get('kind')
        try: parsed=urlsplit(url) if isinstance(url,str) else None
        except ValueError: parsed=None
        if (not parsed or len(url)>4096 or parsed.scheme not in ('http','https') or not parsed.hostname
                or parsed.username is not None or parsed.password is not None or parsed.fragment
                or not parsed.path.lower().endswith('.bin')):
            fail('INPUT_REMOTE_URL',str(url),'Expected an explicit HTTP(S) binary URL without credentials or fragment')
        if (not isinstance(source,str) or '\\' in source or str(PurePosixPath(source))!=source
                or any(part in ('.','..') for part in PurePosixPath(source).parts)):
            fail('INPUT_REMOTE_PATH',str(source),'Expected a canonical path under a declared input root')
        root_id,sep,relative=source.partition('/')
        if not sep or root_id not in roots_by_id or not relative:
            fail('INPUT_REMOTE_PATH',source,'Captured asset must refer to a declared input root')
        if kind!='cc.BufferAsset' or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            fail('INPUT_REMOTE_SCHEMA',source,'Expected a cc.BufferAsset and a lowercase SHA-256')
        logical=item.get('logicalKey')
        if logical is not None and (not isinstance(logical,str) or not re.fullmatch(r'[\w-]+(?:/[\w-]+)*',logical)):
            fail('INPUT_REMOTE_SCHEMA',source,'Expected a simple logical asset key')
        if url in urls or source in paths:
            fail('INPUT_REMOTE_DUPLICATE',source,'Captured URLs and source paths must be unique')
        urls.add(url);paths.add(source)
        local=inside(roots_by_id[root_id],relative)
        if not local.is_file() or sha(read(local,max_bytes=MAX_FILE))!=digest:
            fail('INPUT_REMOTE_CHANGED',source,'Captured asset is missing or differs from its SHA-256')
        remote.append(dict(url=url,sourcePath=source,sha256=digest,kind=kind,logicalKey=logical,inputRoot=root_id))
    return dict(path=path,sha256=sha(raw),sourceProfile=data['sourceProfile'],inputs=roots,identity=known,maxInputBytes=max_input_bytes,
                configJsonFrame=frame,remoteAssets=remote,fragmentTextureOrigins=origins,
                maxDirectoryBytes=directory_bytes,
                identityStatus='declared' if known.get('appId') and known.get('version') else 'identity_unknown',
                frozenRelationVerified=verified_relation)
