"""Pinned generated-body evidence expands declaration closure, never adoption."""
import json
from collections import defaultdict
from grea.kernel.io import safe
from grea.recovery.code.wasm.unity_method_overlay import pinned


def from_reports(base,spec,metadata):
    pins=spec.get('methodDependencyReports',[])
    if not isinstance(pins,list)or len(pins)>16:raise ValueError('Bounded method dependency reports required')
    edges=defaultdict(list);seen=set()
    for pin in pins:
        raw=pinned(safe(base/pin['path']),pin['sha256'])
        if len(raw)>128*1024**2:raise ValueError('Method dependency evidence exceeds budget')
        report=json.loads(raw)
        if report.get('source')!={k:spec[k]for k in ('metadata','dump','segments')}:raise ValueError('Method dependency report belongs to another source')
        rows=report.get('matchedMethods',report.get('methods',[]))
        if not isinstance(rows,list)or len(rows)>32768:raise ValueError('Method dependency row budget exceeded')
        for row in rows:
            mi=row['metadataMethodIndex'];owner=row['typeIndex']
            if type(mi)is not int or not 0<=mi<len(metadata['methods'])or metadata['methods'][mi]['declaringType']!=owner:raise ValueError('Method dependency owner identity differs')
            deps=set()
            for i in row.get('dependenciesNotClaimedRestored',[]):
                if type(i)is not int or not 0<=i<len(metadata['methods']):raise ValueError('Callee metadata index differs')
                deps.add(metadata['methods'][i]['declaringType'])
            for init in row.get('stateIR',{}).get('metadataInitializers',[]):
                use=init['usage']
                if use.get('kind')=='type-info'and 'typeDefinitionIndex'in use.get('type',{}):deps.add(use['type']['typeDefinitionIndex'])
            for ti in sorted(deps):
                if type(ti)is not int or not 0<=ti<len(metadata['types']):raise ValueError('Static/callee owner outside metadata')
                key=(owner,ti,mi)
                if key not in seen:edges[owner].append(dict(typeIndex=ti,member='generated-body '+str(mi)));seen.add(key)
    return dict(edges)
