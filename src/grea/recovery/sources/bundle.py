"""Explicit 2.4.15 bundle config, compiled-v1 / pack-v1 subset."""
import re
from collections import deque
from pathlib import Path
from .. import __version__
from ..byte_budgets import PACKAGE_FILE
from ..io import safe, inside, read, load, sha, new_output, write_json, finish, diagnostic
from .compiled import asset_key, source_asset_key, safe_source_asset_identity, decode_document, ADAPTERS, fail, at, array, ParseError, CompiledV1, DeclaredSourceIds, budget

PROFILE = 'cocos-2.4.15-bundle'
MAX_BUNDLES = 256
PACK_NODES = 16_000_000  # one pack may hold a whole bundle; each of its assets keeps the budget of a document


def pairs(values, location):
    values = array(values, location)
    if len(values) % 2:
        fail('INVALID_PAIRS', location, 'Expected key/version pairs')
    result = {}
    for key, value in zip(values[::2], values[1::2]):
        if type(key) not in (int, str) or not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', value):
            fail('INVALID_VERSION', location, 'Invalid key or version token')
        tag = (type(key).__name__, key)
        if tag in result:
            fail('DUPLICATE_VERSION', location, str(key))
        result[tag] = value
    return result


class Bundle:
    def __init__(self, config, source_profile=PROFILE, *, source_version=None):
        self.config_path = safe(config)
        self.root = self.config_path.parent
        self.inputs = {}
        self.input_bytes = 0
        self.pack_header_nodes = {}
        self.config = self.json(self.config_path)
        c = self.config
        if not isinstance(c, dict) or not isinstance(c.get('name'), str):
            fail('INVALID_CONFIG', '$', 'Expected named bundle config')
        from .creator_versions import BASELINES, BUNDLE, select
        match = BUNDLE.fullmatch(str(source_profile))
        if not match:
            fail('UNSUPPORTED_PROFILE', source_profile, 'Expected a Creator 2.x or 3.x bundle profile')
        expected = source_version or c.get('engineVersion') or match[1]
        if not isinstance(expected, str):
            fail('UNSUPPORTED_VERSION', '$.engineVersion', 'Expected a Creator version string')
        if c.get('engineVersion', expected) != expected:
            fail('UNSUPPORTED_VERSION', '$.engineVersion', 'Conflicting bundle engine version')
        declared = 'cocos-' + BASELINES[match[1][0]] + '-bundle' if source_version else source_profile
        if source_version is None and match[1].count('.')==2 and expected!=match[1]:
            fail('UNSUPPORTED_VERSION', '$.engineVersion', 'Source bundle and profile disagree')
        route = select([dict(kind='cocos-bundle-config', version=expected)] if expected.count('.')>=2 else [], declared)
        self.cocos3=route['baseline']=='3.8'
        from .creator38_debug_config import normalize
        self.config = c = normalize(c)
        self.source_profile=route['serializationProfile']
        self.source_version=route['sourceVersion']
        self.bases={}
        for kind in ('import','native'):
            base=c.get(kind+'Base',kind)
            if not isinstance(base,str) or not base or '\\' in base or ':' in base:
                fail('UNSUPPORTED_RESOURCE_BASE',kind,'Expected explicit local relative resource base')
            inside(self.root,base)
            self.bases[kind]=base.rstrip('/')
        for field,expected in [('packs',dict),('paths',dict),('types',list),('versions',dict),('deps',list)]:
            if field in c and not isinstance(c[field],expected):
                fail('INVALID_CONFIG','$. '+field,'Unexpected table shape')
        self.keys, self.invalid_keys = [], {}
        for i,v in enumerate(array(c.get('uuids'),'$.uuids')):
            try:
                self.keys.append(asset_key(v,f'$.uuids[{i}]'))
            except ParseError as error:
                # An unrelated malformed identity must not erase the selected slice.
                if not safe_source_asset_identity(v):
                    raise
                self.keys.append(v)
                self.invalid_keys[i] = str(error)
        if len(self.keys) > 50000 or len(set(self.keys)) != len(self.keys):
            fail('INVALID_IDENTITIES', '$.uuids', 'Duplicate IDs or asset budget exceeded')
        self.lookup = {key: i for i, key in enumerate(self.keys)}
        self.declared_ids = DeclaredSourceIds(self.keys)
        self.members = {};self.member_candidates={}
        packs = {pack: [self.pack_member(index, '$.packs.' + pack) for index in array(indices, '$.packs.' + pack)]
                 for pack, indices in c.get('packs', {}).items()}
        if packs:
            self.config = c = dict(c, packs=packs)
        for pack, indices in packs.items():
            if not re.fullmatch(r'[A-Za-z0-9_-]+', pack):
                fail('INVALID_PACK', '$.packs', pack)
            for ordinal, index in enumerate(indices):
                at(self.keys, index, '$.packs.' + pack)
                candidate=(pack,ordinal,len(indices));self.member_candidates.setdefault(index,[]).append(candidate)
                if len(self.member_candidates[index])>16:fail('PACK_VARIANT_BUDGET','$.packs',str(index))
                self.members.setdefault(index,candidate)
        self.versions = {kind: pairs(c.get('versions', {}).get(kind, []), '$.versions.' + kind)
                         for kind in ('import', 'native')}
        redirects = array(c.get('redirect', []),'$.redirect')
        if len(redirects)%2:
            fail('INVALID_REDIRECT','$.redirect','Expected index/dependency pairs')
        self.redirects = {}
        for index,ordinal in zip(redirects[::2],redirects[1::2]):
            if self.cocos3 and isinstance(ordinal,str)and re.fullmatch(r'0|[1-9][0-9]{0,5}',ordinal):ordinal=int(ordinal)
            at(self.keys,index,'$.redirect.index')
            at(c.get('deps',[]),ordinal,'$.redirect.dependency')
            if index in self.redirects:
                fail('DUPLICATE_REDIRECT','$.redirect',str(index))
            self.redirects[index] = c['deps'][ordinal]
        self.cache = {};self.selected_files={}

    def pack_member(self, value, location):
        """Index of a pack member, which a build writes as a number, as its digits or as the identity itself."""
        if not isinstance(value, str):
            return value
        if re.fullmatch(r'0|[1-9][0-9]{0,5}', value):
            return int(value)
        return self.lookup.get(asset_key(value, location), value)

    def provided_tree(self,tree,roots):
        """Resolve only explicit input snapshots, retaining their actual paths.

        No source file is moved or flattened, and two different payloads for an
        exact versioned path remain an error. Common scope preserves provenance.
        """
        tree=safe(tree);original=self.root;bases=dict(self.bases)
        if not original.is_relative_to(tree):fail('BUNDLE_SOURCE_SCOPE',str(original),'Expected captured input tree')
        self.resource_locations={}
        for kind,base in bases.items():
            locations=[inside(original,base)]
            for root in roots:
                root=safe(root)
                if not root.is_relative_to(tree):fail('BUNDLE_SOURCE_SCOPE',str(root),'Expected explicit captured input root')
                location=inside(root,self.config['name']+'/'+base)
                if location.is_dir()and location not in locations:locations.append(location)
            self.resource_locations[kind]=locations
        self.root=tree;self.bases={k:(original/v).relative_to(tree).as_posix()for k,v in bases.items()}
        self.inputs={};self.input_bytes=0;self.cache={};self.pack_header_nodes={};self.selected_files={};self.record(self.config_path)

    def unique_file(self,candidates,location):
        from .containers import fingerprint
        candidates=sorted({safe(p)for p in candidates if p.is_file()})
        if not candidates:fail('MISSING_OR_AMBIGUOUS_FILE',location,'Exactly one configured file is required')
        if len(candidates)==1:return candidates[0]
        if len({fingerprint(p)for p in candidates})!=1:
            fail('CONFLICTING_PROVIDED_RESOURCE',location,'Different bytes claim the same declared versioned resource')
        return candidates[0]

    def record(self, path, max_bytes=32*1024*1024):
        path = safe(path)
        if not path.is_relative_to(self.root):
            fail('UNSAFE_PATH', str(path), 'Source outside bundle')
        raw = read(path,max_bytes=max_bytes)
        key = path.relative_to(self.root).as_posix()
        info = dict(path=key, sha256=sha(raw), bytes=len(raw))
        if key in self.inputs and self.inputs[key] != info:
            fail('SOURCE_CHANGED', key, 'Source changed during inspection')
        if key not in self.inputs:
            self.inputs[key] = info
            self.input_bytes += len(raw)
        limit = getattr(self,'max_input_bytes',128*1024*1024)
        if self.input_bytes > limit:
            fail('BYTE_BUDGET', '$', f'Selected source closure exceeds {limit} bytes')
        return raw

    def json(self, path):
        return load(self.record(path))

    def version(self, kind, index, identity):
        versions = self.versions[kind]
        tags = [('str', identity)] if index is None else [('int', index), ('str', identity)]
        if index is None and self.cocos3 and identity in self.lookup:tags.append(('int',self.lookup[identity]))
        found = {versions[t] for t in tags if t in versions}
        if len(found) > 1:
            fail('AMBIGUOUS_VERSION', '$.versions.' + kind, identity)
        return next(iter(found), None)

    def select(self, kind, identity, version, extension):
        selection=(kind,identity,version,extension)
        if selection in self.selected_files:return self.selected_files[selection]
        stem = identity + ('.' + version if version else '')
        locations=getattr(self,'resource_locations',{}).get(kind,[inside(self.root,self.bases[kind])]);candidates=[]
        for location in locations:
            folder=inside(location,identity[:2])
            found=[folder/(stem+extension)]if extension else sorted(folder.glob(stem+'.*'))
            if not extension and version is None:found=[p for p in found if p.name.count('.')==1]
            candidates.extend(found)
        # Different encodings require an explicit format policy, not hash dedup.
        suffixes={p.suffix for p in candidates if p.is_file()}
        if len(suffixes)>1:fail('MISSING_OR_AMBIGUOUS_FILE',identity,'Multiple formats require declared native selection')
        result=self.unique_file(candidates,identity+('.'+version if version else ''));self.selected_files[selection]=result
        return result

    def native_file(self,entry,version):
        key=entry['key'];value=entry['document']['instances'][entry['document']['root']]if entry.get('document')else{}
        name=value.get('_native')
        data=value.get('data')
        declares_formats=isinstance(data,str) or isinstance(data,dict) and 'fmt' in data
        if entry.get('kind')=='cc.ImageAsset' and (self.source_profile=='cocos-3.4.1-bundle' or
                self.source_profile.startswith('cocos-3.') and declares_formats):
            from .cocos34 import image_formats
            declared=image_formats(value.get('data'),entry['sourceId']);available=[]
            # The published PNG/JPEG fallback holds the authored pixels; ASTC is a lossy GPU encoding of the same image.
            lossless=[e for e in declared if e in ('.png','.jpg','.jpeg')]
            for extension in lossless+[e for e in declared if e=='.astc']:
                try:available.append(self.select('native',key,version,extension))
                except ParseError as error:
                    if error.code!='MISSING_OR_AMBIGUOUS_FILE':raise
            if not available:fail('MISSING_OR_AMBIGUOUS_FILE',entry['sourceId'],'No declared supported image encoding supplied')
            entry['nativeVariantSelection']=dict(policy='authored-encoding-first-available-v1',declared=declared,available=[p.relative_to(self.root).as_posix()for p in available],selected=available[0].relative_to(self.root).as_posix())
            return available[0]
        if name and not name.startswith('.'):
            if Path(name).name!=name:fail('UNSAFE_NATIVE_NAME',entry['sourceId'],'Native basename must not contain directories')
            stem=key+('.'+version if version else '');locations=getattr(self,'resource_locations',{}).get('native',[inside(self.root,self.bases['native'])])
            candidates=[inside(location,key[:2]+'/'+stem+'/'+name)for location in locations]
            if any(p.is_file()for p in candidates):return self.unique_file(candidates,entry['sourceId'])
        extension=name if self.source_profile=='cocos-3.4.1-bundle'and name and name.startswith('.')else None
        return self.select('native',key,version,extension)

    def asset(self, index, _member=None):
        key = at(self.keys, index, '$.selection')
        # 3.4.1 includes its pack container keys in uuids. They identify the
        # envelope already read for members, not an additional compiled object.
        if self.source_profile=='cocos-3.4.1-bundle'and key in self.config.get('packs',{})and index not in self.members and str(index)not in self.config.get('paths',{}):
            return dict(sourceId=self.config['name']+':'+key,key=key,index=index,kind='source-pack-container',document=None,references=[],native=None,packContainer=key)
        source_id = self.config['name'] + ':' + key
        paths = self.config.get('paths', {}).get(str(index))
        kind = at(self.config.get('types', []), paths[1], '$.paths.type') if paths else None
        if paths and (not isinstance(paths,list) or len(paths)<2 or not isinstance(paths[0],str)):
            fail('INVALID_PATH_TABLE','$.paths','Expected [logicalPath,typeIndex]')
        entry = dict(sourceId=source_id, key=key, index=index, kind=kind,
                     logicalPath=paths[0] if paths else None, references=[], native=None)
        if index in self.invalid_keys:
            entry['sourceIdentityEncoding'] = 'config-declared-opaque'
        if index in self.redirects:
            entry.update(kind='redirect', document=None,redirectBundle=self.redirects[index],
                         redirectTarget=self.redirects[index]+':'+key)
            return entry
        candidates=self.member_candidates.get(index,[])
        if _member is None and len(candidates)>1:
            variants=[]
            for candidate in candidates:
                pack=candidate[0];folder=inside(self.root,self.bases['import']+'/'+pack[:2])
                if not any(folder.glob(pack+'.*')):continue
                variants.append(self.asset(index,_member=candidate))
            if not variants:fail('MISSING_PACK_VARIANTS',source_id,'None of the configured pack variants were supplied')
            from ..io import encoded
            signatures={sha(encoded(v['document']))for v in variants}
            if len(signatures)!=1:fail('AMBIGUOUS_PACK_CONTENTS',source_id,'Supplied variants decode to different source objects')
            selected=sorted(variants,key=lambda v:v['importPath'])[0]
            selected['equivalentPackSources']=[dict(importPath=v['importPath'],pack=v['pack'],ordinal=v['packOrdinal'],documentSha256=next(iter(signatures)))for v in variants]
            return selected
        member = _member or self.members.get(index)
        identity, ordinal, count = member if member else (key, None, None)
        version = self.version('import', None if member else index, identity)
        path = self.select('import', identity, version, '.json')
        if path not in self.cache:
            # A pack that cannot be read is refused once, not parsed again for each of its members.
            try:
                self.cache[path] = load(self.record(path, max_bytes=PACKAGE_FILE), max_nodes=PACK_NODES if member else 3_000_000)
            except ParseError as error:
                self.cache[path] = error
        raw = self.cache[path]
        if isinstance(raw, ParseError):
            raise raw
        if member and isinstance(raw, dict) and raw.get('type') == 'cc.Texture2D':
            from .cocos38 import texture_sections
            if self.source_profile=='cocos-3.4.1-bundle':
                from .cocos34 import texture_sections
            sections=texture_sections(raw,ordinal)if self.cocos3 else decode_document(raw, ADAPTERS[2])['sections']
            actual_count=len(raw['data'])if self.cocos3 else len(sections)
            if actual_count != count:
                fail('PACK_MEMBERSHIP_MISMATCH',str(path),'Texture pack count differs from config')
            section = sections[0]if self.cocos3 else sections[ordinal]
            decoded = section if self.cocos3 else dict(root=0,instances=[{'__type__':section['type'],'data':section['data']}])
        elif member:
            if not isinstance(raw,list) or len(raw)!=6 or not isinstance(raw[5],list) or len(raw[5])!=count:
                fail('PACK_MEMBERSHIP_MISMATCH',str(path),'Pack shape/count differs from config')
            # Decode selected section only: unrelated scripts do not expand this scope.
            # The header belongs to the immutable pack and has its own budget; the
            # value/depth budget of a document applies to each section.
            if path not in self.pack_header_nodes:
                self.pack_header_nodes[path] = budget(raw[:5], max_nodes=PACK_NODES)
                if not all(isinstance(value, str) for value in (raw[2] if isinstance(raw[2], list) else ())):
                    fail('INVALID_SHAPE', str(path), 'String table must contain strings')
            section = array(raw[5][ordinal], f'$.sections[{ordinal}]')
            budget(section)
            decoded = CompiledV1(raw[:5] + section, self.declared_ids, checked_strings=True).decode()
        elif self.source_profile == 'cocos-3.4.1-bundle' and isinstance(raw, dict) and 'chunks' in raw:
            from .cocos34 import read_ccon_json

            def read_chunk():
                chunk = self.select('import', identity, version, '.bin')
                return chunk.relative_to(self.root).as_posix(), self.record(chunk)

            ccon = read_ccon_json(raw, read_chunk)
            instances = ccon['document']
            root_type = instances[0].get('__type__') if isinstance(instances[0], dict) else None
            if root_type != 'cc.AnimationClip' or kind not in (None, root_type):
                fail('UNSUPPORTED_CCON_ASSET', source_id, 'Expected a standalone CCON AnimationClip matching the bundle type')
            decoded = dict(root=0, instances=instances)
            entry['ccon'] = dict(version=1, chunk=ccon['chunk'], references=ccon['references'])
        else:
            decoded = decode_document(raw,ADAPTERS[0], declared_source_ids=self.declared_ids)
        entry.update(document=decoded, importPath=path.relative_to(self.root).as_posix(),
                     pack=identity if member else None, packOrdinal=ordinal)
        if kind is None:
            root_object=decoded['instances'][decoded['root']]
            if not isinstance(root_object,dict):
                fail('UNSUPPORTED_ASSET_ROOT',str(path),'Expected typed asset object')
            entry['kind'] = root_object.get('__type__')
        pending = [decoded]
        refs = set()
        if self.source_profile == 'cocos-3.4.1-bundle' and entry['kind'] == 'cc.Texture2D':
            # Creator 3.4 stores mipmap references as UUID strings in a custom
            # payload, outside the compiled dependency table.
            payload = decoded['instances'][decoded['root']].get('data')
            levels = payload.get('mipmaps') if isinstance(payload, dict) else None
            if isinstance(levels, list):
                refs.update(source_asset_key(level, '$.mipmaps', self.declared_ids) for level in levels if isinstance(level, str))
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                if '__uuid__' in value:
                    refs.add(source_asset_key(value['__uuid__'], '$.references', self.declared_ids))
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
        entry['references'] = sorted(refs)
        return entry


def inspect(config, selection, output, dependency_sources=(), evidence_sources=(), *, include_all_bundles=False,
            max_assets=2048, max_bytes=128*1024*1024, resolve_provided=False, source_profile=PROFILE,source_tree=None,provided_roots=(),source_version=None,skipped=()):
    """``skipped``: diagnostics of provided bundles that the caller left out because their index is unreadable."""
    if len(dependency_sources)>=MAX_BUNDLES:
        fail('BUNDLE_BUDGET','$',f'At most {MAX_BUNDLES} explicit bundles')
    primary = Bundle(config,source_profile,source_version=source_version)
    requested_profile, source_profile = source_profile, primary.source_profile
    bundles = {primary.config['name']:primary}
    for path in dependency_sources:
        dep = Bundle(path,requested_profile,source_version=primary.source_version)
        if dep.config['name'] in bundles:
            fail('DUPLICATE_BUNDLE',str(path),'Bundle names must be unique')
        bundles[dep.config['name']] = dep
    if source_tree is not None:
        if source_profile!='cocos-3.4.1-bundle':fail('BUNDLE_SOURCE_PROFILE',source_profile,'Cross-root native resolution is currently validated for 3.4.1')
        for item in bundles.values():item.provided_tree(source_tree,provided_roots)
    # Explicit indices prevent accidentally parsing an entire private game.
    if not selection:
        fail('EMPTY_SELECTION', '$.selection', 'At least one --asset-index is required')
    pending = deque((primary.config['name'],i) for i in selection)
    if include_all_bundles:
        pending += [(name,i) for name,b in bundles.items() if name!=primary.config['name'] for i in range(len(b.keys))]
    provided={}
    for name,b in bundles.items():
        b.max_input_bytes=max_bytes
        for key in b.keys: provided.setdefault(key,[]).append(name)
    # Creator 2.4 sp.Skeleton._getDefaultMaterial requests "2d-spine" even
    # when no material UUID was serialized. Include the exact builtin, if the
    # caller supplied its internal bundle, without inventing a source ref.
    builtin_spine = []
    if source_profile == 'cocos-2.4.15-bundle' and 'internal' in bundles:
        builtin_spine = [int(index) for index, row in bundles['internal'].config.get('paths', {}).items()
                         if isinstance(row, list) and row and row[0] == 'materials/builtin-2d-spine']
    aliases_seen=set()
    seen = set()
    assets, diagnostics = [], [*skipped, *[diagnostic('OPAQUE_SOURCE_ID_PRESERVED', name+f':$.uuids[{i}]',
        'Config-declared safe opaque source identity retained byte-for-byte', name+':'+b.keys[i])
        for name,b in bundles.items() for i in b.invalid_keys]]
    while pending:
        name,index = pending.popleft()
        bundle = bundles[name]
        if sum(b.input_bytes for b in bundles.values())>max_bytes:
            fail('BYTE_BUDGET','$','Combined bundle closure exceeds declared byte budget')
        if (name,index) in seen:
            continue
        seen.add((name,index))
        if len(seen) > max_assets:
            fail('ASSET_BUDGET', '$', 'Selected dependency closure exceeds declared asset budget')
        key = at(bundle.keys, index, '$.selection')
        sid = bundle.config['name'] + ':' + key
        try:
            entry = bundle.asset(index)
        except (ParseError, FileNotFoundError) as error:
            entry = dict(sourceId=sid, key=key, index=index, references=[], document=None, native=None, kind=None)
            diagnostics.append(diagnostic(getattr(error, 'code', 'MISSING_IMPORT'),
                                          getattr(error, 'location', str(config)), str(error), sid))
        entry['bundle'] = name
        if entry.get('redirectTarget'):
            target = bundles.get(entry['redirectBundle'])
            if target is not None and key in target.lookup:
                pending.append((entry['redirectBundle'],target.lookup[key]))
            else:
                diagnostics.append(diagnostic('REDIRECT_UNRESOLVED',sid,'Supply exact dependency bundle config: '+entry['redirectBundle'],sid))
            assets.append(entry)
            continue
        # Native-only texture keys can legitimately have no import document.
        folder = inside(bundle.root,bundle.bases['native']+'/'+key[:2])
        try:
            native_version = bundle.version('native', index, key)
            folder = inside(bundle.root,bundle.bases['native']+'/'+key[:2])
            if native_version is not None or any(folder.glob(key + '.*')):
                native_path=bundle.native_file(entry,native_version)
                bundle.record(native_path,max_bytes=128*1024*1024 if include_all_bundles else 32*1024*1024)
                entry['native'] = native_path.relative_to(bundle.root).as_posix()
                if entry['document'] is None:
                    # Preserve missing-import diagnostic: native existence is not proof of metadata.
                    entry['kind'] = 'native'
        except (ParseError, FileNotFoundError) as error:
            diagnostics.append(diagnostic(getattr(error, 'code', 'MISSING_NATIVE'), str(folder), str(error), sid))
        if entry.get('kind') == 'sp.SkeletonData' and len(builtin_spine) == 1:
            pending.append(('internal', builtin_spine[0]))
        for ref in entry['references']:
            if ref in bundle.lookup:
                pending.append((name,bundle.lookup[ref]))
            elif resolve_provided and len(provided.get(ref,[]))==1:
                target_name=provided[ref][0];alias=name+':'+ref
                pending.append((target_name,bundles[target_name].lookup[ref]))
                if alias not in aliases_seen:
                    aliases_seen.add(alias)
                    assets.append(dict(sourceId=alias,key=ref,index=None,bundle=name,kind='redirect',document=None,native=None,
                                       references=[],redirectTarget=target_name+':'+ref,redirectBundle=target_name,
                                       resolutionEvidence='exact UUID in sole explicitly supplied bundle'))
            else:
                diagnostics.append(diagnostic('EXTERNAL_REFERENCE', entry.get('importPath', '$'),
                                              'Reference absent from selected bundle: ' + ref, sid))
                if resolve_provided:
                    diagnostics[-1]['resolutionReason']='ambiguous_provided_identity' if provided.get(ref) else 'input_not_provided'
                    diagnostics[-1]['reference']=ref
        assets.append(entry)
    # Detect mutation of any observed source before publishing the manifest.
    if sum(b.input_bytes for b in bundles.values()) > max_bytes:
        fail('BYTE_BUDGET', '$', 'Combined bundle closure exceeds declared byte budget')
    inputs = []
    for name,bundle in bundles.items():
        for relative, info in bundle.inputs.items():
            from .containers import fingerprint
            if fingerprint(inside(bundle.root, relative)) != info['sha256']:
                fail('SOURCE_CHANGED', relative, 'Source changed during inspection')
            inputs.append(dict(bundle=name,**info))
    if len(evidence_sources)>8:fail('EVIDENCE_BUDGET','$','At most eight explicit source evidence files')
    evidence=[]
    for path in evidence_sources:
        path=safe(path);raw=read(path)
        evidence.append(dict(path=str(path),sha256=sha(raw),bytes=len(raw)))
    out = new_output(output, [*[b.root for b in bundles.values()],*[safe(p) for p in evidence_sources]])
    report = dict(schemaVersion=1, toolVersion=__version__, sourceProfile=source_profile,
                  sourceVersion=primary.source_version, versionEvidence='bundle or explicit source version; serialization validated',
                  conversionBaseline='3.8' if primary.cocos3 else '2.4',
                  sourceRoot=str(primary.root), sourceRoots={name:str(b.root) for name,b in bundles.items()},
                  bundle=primary.config['name'], selection=selection,evidenceFiles=evidence,
                  inputs=sorted(inputs, key=lambda x: (x['bundle'],x['path'])),
                  assets=sorted(assets, key=lambda x: x['sourceId']), diagnostics=diagnostics)
    if include_all_bundles:
        report['packageSelection']=dict(allProvidedBundles=True,maxAssets=max_assets,maxBytes=max_bytes)
    write_json(out / 'source-manifest.json', report)
    return finish(out, report)
