"""Whole-package Cocos use sites and their link decisions, apart from the entry's legacy surface."""
import json
import os
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from grea.host.provider_tools import node_executable
from grea.recovery.io import encoded, inside, sha
from grea.recovery.pipeline import creator_api_families, creator_module_library, creator_member_evidence

ROOT = 'Analysis/Code/Creator'
INDEX = ROOT + '/package-members.json'
SOURCES = Path(__file__).parents[1] / 'sources'


def analyze(script, raw):
    env = {k:v for k,v in os.environ.items() if k not in ('NODE_OPTIONS','NODE_PATH')}
    result = subprocess.run([node_executable(),'--max-old-space-size=2304',str(SOURCES/script)],input=raw,
                            capture_output=True,env=env,timeout=240)
    if result.returncode:
        raise ValueError('Creator static analysis failed: '+result.stderr.decode('utf-8',errors='replace')[:1200])
    return json.loads(result.stdout)


def graph_for(raw, digest):
    data=analyze('cocos-module-graph.cjs',raw)
    if data['sourceSha256'] != digest:
        raise ValueError('Creator graph file identity differs')
    def verify(span):
        if sha(raw[span['start']:span['end']]) != span['sha256']:
            raise ValueError('Creator graph source interval differs')
    for graph in data['tables']:
        graph['sourceSha256']=digest
        verify(graph['evidence'])
        verify(graph['loaderEvidence'])
        for m in graph['modules']:
            verify(m['evidence'])
            verify(m['tupleEvidence'])
            if sha(m['tuple'].encode())!=m['tupleEvidence']['sha256']:
                raise ValueError('Creator factory tuple differs from source')
            for site in m['sites']:
                for point in [site['evidence'],site['valueEvidence'],*site['linkedSources'], *(call['evidence'] for call in site.get('receiverCalls', []))]:
                    verify(point)
            for s in [*m['publications'].values(),*(v['evidence'] for v in m['captures'].values())]:
                verify(s)
    return data['tables']


def assemble(items, entry, host, converted, instances, managed, native, platform, returns, *, native_probe=False):
    inputs={}
    for item in ([entry,*items] if entry else items):
        report=item['report']
        digest=report['source']['sha256']
        raw=item['files'][report['sourcePath']]
        if sha(raw)!=digest:
            raise ValueError('Creator package source identity differs')
        paths=item.get('sourceMembers') or [report['sourcePath']]
        if digest in inputs:
            inputs[digest][1].update(paths)
        else:
            inputs[digest]=(raw,set(paths))
    files, summaries, graphs, total= {}, [], [], defaultdict(lambda: [Counter(),Counter(),{}])
    possible = defaultdict(Counter)
    entry_id=entry['report']['source']['sha256'] if entry else None
    for digest,(raw,paths) in sorted(inputs.items()):
        report=dict(sha256=digest,bytes=len(raw),paths=sorted(paths),entry=digest==entry_id)
        summaries.append(report)
        try:
            doc=analyze('cocos-member-scan.cjs',raw)
        except ValueError as error:
            if not any(i['report']['source']['sha256']==digest and i['report'].get('status')=='parse_failed_source_retained' for i in items):
                raise
            report.update(status='parse_failed',diagnostic=str(error))
            continue
        if doc['sha256']!=digest or doc['bytes']!=len(raw):
            raise ValueError('Creator use-site scan source identity differs')
        shard=ROOT+'/Sources/'+digest+'.json'
        files[shard]=encoded(dict(**doc,paths=sorted(paths),columns=['startByte','endByte','operation','access']))
        report.update(status='scanned',sourceMap=shard,sourceMapSha256=sha(files[shard]),pathsObserved=len(doc['members']),
                      uses=sum(map(len,doc['members'].values())),ambiguousBindings=len(doc['ambiguous']))
        report['nodeReceivers'] = doc.get('nodeReceivers', {})
        report['possibleMemberExpressions'] = len(doc['uncertainMembers'])
        for path,ops in doc['uncertainMembers'].items():
            possible[path][digest] = len(ops)
        for path,ops in doc['members'].items():
            modes,origins,ns=total[path]
            modes.update(r[2] for r in ops)
            origins.update(r[3] for r in ops)
            ns[digest]=len(ops)
        if doc['members'] or doc['uncertainMembers']:
            graphs.extend(graph_for(raw,digest))
    protected=set(converted)|set(managed)|set(native)|set(platform)
    outputs, plans, inits, providers={},[],[],defaultdict(list)
    writers=defaultdict(set)
    for idx, graph in enumerate(graphs):
        for module in graph['modules']:
            for path in [*module['publications'],*(s['path'] for s in module['sites'])]:
                writers[path].add(idx)
    shared_roots={p for p,owners in writers.items() if len(owners)>1}
    conflicts={p for p in writers if p in shared_roots or any(p.startswith(root+'.') for root in shared_roots)}
    for graph in graphs:
        if host:
            result,init,info=creator_module_library.compile_library(graph,host,protected | conflicts)
        else:
            result,init={},''
            info=dict(status='requires_source_host',table=graph['evidence'],sourceSha256=graph['sourceSha256'],
                      compiledFactories=0,publications=creator_module_library.publication_plan(graph,protected | conflicts),
                      modules=[{k:v for k,v in m.items() if k not in ('tuple','sites')} for m in graph['modules']])
            for plan in info['publications'].values():
                plan.update(status='unlinked',reason='requires_source_host')
        info['role']='engine' if graph['engineVersionWrite'] else 'package_extension'
        for p in conflicts.intersection(info['publications']):
            info['publications'][p].update(status='compiled_provider',reason='multiple_source_tables')
        outputs.update(result)
        if init:
            inits.append(init)
        for p,row in info['publications'].items():
            providers[p].append(row)
        plans.append(info)
    graph_path=ROOT+'/module-library.json'
    files[graph_path]=encoded(dict(schemaVersion=1,tables=plans))
    projected={path:row['factory'] for graph in plans if graph['status']=='compiled' for path,row in graph['projectedMembers'].items()}
    # These native operations return a bound Node or null. Only follow the chain
    # while the receiver is known; getComponent and arbitrary script returns stay open.
    node_results = {'cc.find', 'cc.Node.prototype.getParent', 'cc.Node.prototype.getChildByName',
                    'cc.Node.prototype.getChildByUuid', 'cc.Node.prototype.getChildByPath'} & set(native)
    returns = {**returns, **dict.fromkeys(node_results, 'cc.Node.prototype')}
    def classify(path):
        if '[*]' in path:
            return dict(conversion='dynamic_key')
        if path=='cc':
            return dict(conversion='engine_namespace')
        if '()' in path:
            parts=path.split('()')
            normalized=parts[0]
            nullable = False
            for index, suffix in enumerate(parts[1:], 1):
                if normalized not in returns:
                    break
                if index == len(parts) - 1 and not suffix and normalized in node_results:
                    result = dict(classify(normalized), resolvedMember=normalized, resultType='cc.Node', nullableResult=True)
                    if nullable:
                        result['requiresNonNullReceiver'] = True
                    return result
                nullable = nullable or normalized in node_results
                normalized=returns[normalized]+suffix
            else:
                result = dict(classify(normalized), resolvedMember=normalized)
                if nullable:
                    result['requiresNonNullReceiver'] = True
                return result
        inherited=instances.get(path.rpartition('.')[0])
        inherited=inherited+'.prototype.'+path.rpartition('.')[2] if inherited else None
        if path in native:
            return dict(conversion='unity_binding')
        if path in converted or inherited in converted:
            return dict(conversion='source_definition',definition=converted.get(path) or converted[inherited])
        if path in projected:
            return dict(conversion='source_member_projection',factory=projected[path])
        if path in managed:
            return dict(conversion='host_profile')
        if path in platform:
            return dict(conversion='platform_binding')
        base=path.partition('()')[0]
        owner=base
        while owner:
            if owner in providers:
                rows=providers[owner]
                if len(rows)==1:
                    plan=rows[0]
                    status='source_module_lookup' if plan['status']=='linked_namespace' else 'provider_requires_runtime'
                    data=dict(conversion=status,provider=owner,factories=plan['factories'])
                    if plan.get('reason'): data['reason']=plan['reason']
                    if '()' in path: data['throughReturnValue']=True
                    return data
                return dict(conversion='ambiguous_provider',provider=owner)
            owner=owner.rpartition('.')[0]
        return dict(conversion='return_value' if '()' in path else 'no_static_provider')
    members=[]
    for path,(modes,access,locations) in sorted(total.items()):
        members.append(dict(path=path,uses=sum(modes.values()),operations=dict(modes),access=dict(access),
                            sources=locations,**classify(path)))
    counts=Counter(r['conversion'] for r in members)
    stats=dict(path=INDEX,sourceFiles=sum(len(r['paths']) for r in summaries),uniqueSources=len(summaries),
               scannedSources=sum(r['status']=='scanned' for r in summaries),memberExpressions=len(members),
               possibleMemberExpressions=len(possible),possibleReferences=sum(sum(c.values()) for c in possible.values()),
               references=sum(r['uses'] for r in members),byConversion=dict(sorted(counts.items())),
               engineTables=len(plans),engineFactories=sum(len(g['modules']) for g in plans),
               compiledFactories=sum(g.get('compiledFactories',0) for g in plans),projectedMembers=len(projected),
               linkedNamespaces=sorted(p for p,rs in providers.items() if any(r['status']=='linked_namespace' for r in rs)))
    files[creator_api_families.INDEX], stats['apiFamilies'] = creator_api_families.inventory(
        members, possible, summaries, plans, converted, native, managed, platform)
    stats['memberEvidence'] = creator_member_evidence.attach('24', members, summaries, files, lambda digest: inputs[digest][0], native_probe=native_probe)
    files[INDEX]=encoded(dict(schemaVersion=1,summary=stats,sources=summaries,members=members,moduleLibrary=graph_path,
                              moduleLibrarySha256=sha(files[graph_path]),possibleMembers=creator_member_evidence.possible_members(possible),
                              semantics='Each occurrence identifies the original UTF-8 bytes. [*] is a runtime key, () a return value, and .prototype on a constructed receiver denotes an instance. A module lookup identifies a linked provider, not an executed call.'))
    files.update(outputs)
    return files,'\n'.join(inits),stats


def install_inventory(project, drafts):
    files, _, stats = assemble(drafts, None, None, {}, {}, (), (), (), {})
    for path, raw in files.items():
        target = inside(project, path)
        if target.exists() and target.read_bytes() != raw:
            raise ValueError('Creator inventory conflicts with a project file: ' + path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    return stats
