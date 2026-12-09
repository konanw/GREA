"""Prepare bounded Unity conformance checks for complete numeric record types."""
import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned, native_signature
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
from grea.recovery.code.wasm.record_vectors import WIDTHS, vectors
from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver


def prepare(args):
    manifest=safe(args.manifest)
    def read_pin(base,row,limit):
        p=safe(base/row['path'])
        if p.stat().st_size>limit:raise ValueError('Validation input exceeds budget')
        return p,pinned(p,row['sha256'])
    if manifest.stat().st_size>8*1024**2:raise ValueError('Validation request exceeds budget')
    spec=json.loads(pinned(manifest,args.expected_manifest))
    ids=spec.get('typeIndices',[])
    if spec.get('schemaVersion')!=1 or not isinstance(ids,list) or not 1<=len(ids)<=8192 or any(type(i)is not int or i<0 for i in ids) or len(set(ids))!=len(ids):
        raise ValueError('Select 1..8192 distinct numeric source types')
    rp,raw=read_pin(manifest.parent,spec['recordReport'],128*1024**2);report=json.loads(raw)
    op,raw=read_pin(manifest.parent,spec['overlay'],64*1024**2);overlay=json.loads(raw)
    rq,raw=read_pin(rp.parent,report['request'],8*1024**2);request=json.loads(raw)
    segments=request.get('segments',[])
    if (not isinstance(segments,list) or not 1<=len(segments)<=8
            or sum(safe(rq.parent/r['path']).stat().st_size for r in segments)>256*1024**2):
        raise ValueError('Ordered validation source segments exceed budget')
    # Report request paths are absolute or relative to the report directory.
    for key in ('metadata','dump'):
        if overlay[key]['sha256']!=request[key]['sha256']:raise ValueError('Overlay source differs from generation request')
    if [r['sha256']for r in overlay['segments']]!=[r['sha256']for r in request['segments']]:raise ValueError('Ordered source segments differ')
    _,raw=read_pin(rq.parent,request['metadata'],128*1024**2);meta=_metadata_v29(raw)
    read_pin(rq.parent,request['dump'],128*1024**2)
    image=DataImage()
    for segment in request['segments']:
        _,data=read_pin(rq.parent,segment,128*1024**2);image.add(data)
    resolver=Resolver(image,meta,request['metadataRegistrationAddress'],raw)
    profile=spec['bufferProfile']
    if profile.get('format')!='fixed-width-big-endian-v1':raise ValueError('Unsupported numeric wire profile')
    for key in ('success','writeInsufficient','readInsufficient','nullArgument'):
        if type(profile.get(key))is not int or not -(2**31)<=profile[key]<2**31:raise ValueError('Explicit source error codes required')
    if profile['success']!=0 or profile['writeInsufficient']==0 or profile['nullArgument']==0:raise ValueError('Unsupported numeric buffer result semantics')
    _,review=read_pin(manifest.parent,profile['reviewedEvidence'],1024**2)
    if not review.strip():raise ValueError('Independent buffer semantic review required')
    # Explicit profile: reads zero out values before failure and never advance on
    # insufficient width. Nonzero read errors stop; source zero errors continue.
    if profile.get('insufficientReadOut')!='zero' or profile.get('insufficientAdvance') is not False:
        raise ValueError('Unsupported partial numeric buffer semantics')
    for direction in ('reader','writer'):
        row=profile[direction];contract=request['contracts']['readBuffer'if direction=='reader'else'writeBuffer']
        if row['type']!=contract['type'] or not all(isinstance(row.get(k),str)and row[k]for k in ('assembly','position','seek')):
            raise ValueError('Buffer contract identity or entry points differ')
    support=profile.get('supportFiles',[])
    if not isinstance(support,list) or not 1<=len(support)<=64:raise ValueError('Pinned adopted buffer support sources required')
    for row in support:read_pin(manifest.parent,row,4*1024**2)
    selections={r['typeIndex']:r for r in request['types']};scripts={r['typeIndex']:r for r in overlay['scripts']};methods=defaultdict(list)
    for m in report['methods']:methods[m['typeIndex']].append(m)
    rows=[];blocked=[];signatures=[];protected=[];total_fields=0
    for ti in ids:
        if ti not in scripts or ti not in selections or ti>=len(meta['types']):raise ValueError('Requested type is not a generated source selection')
        script=scripts[ti];selection=selections[ti];source=safe(op.parent/script['translation'])
        if hashlib.sha256(source.read_bytes()).hexdigest()!=script['after']:raise ValueError('Generated source drift')
        pinned(safe(op.parent/script['metaTranslation']),script['metaSha256'])
        ms=methods[ti];owner=meta['types'][ti];name=(owner['namespace']+'.'if owner['namespace']else'')+owner['name']
        if name!=script['type'] or name!=selection['type'] or len(ms)!=len(script['methods']) or len(ms)!=owner['methodCount']:raise ValueError('Incomplete source member identity')
        by_id={m['metadataMethodIndex']:m for m in ms}
        if len(by_id)!=len(ms) or any(any(by_id.get(m['metadataMethodIndex'],{}).get(k)!=v for k,v in m.items())for m in script['methods']):raise ValueError('Report and overlay method identities differ')
        try:
            expected={'.ctor':'empty-constructor','create':'void-noop','print':'constant','pack':'field-codec','unpack':'field-codec'}
            if len(ms)!=5:raise ValueError('Only complete five-member numeric records supported')
            named={meta['methods'][m['metadataMethodIndex']]['name']:m for m in ms}
            if set(named)!=set(expected) or any(named[n]['kind']!=k for n,k in expected.items()):raise ValueError('Record contains non-numeric or unsupported behavior')
            fields=[];resolver.type_visits=0
            for f in meta['fields'][owner['fieldStart']:owner['fieldStart']+owner['fieldCount']]:
                t=resolver.registered_type(f['typeIndex']);kind=t['name']
                if kind not in WIDTHS or t['byRef']:raise ValueError('Only scalar numeric source fields supported')
                fields.append(dict(name=f['name'],kind=kind,width=WIDTHS[kind]))
            if not 1<=len(fields)<=256:raise ValueError('Numeric fields outside validation budget')
            # The expected layout is raw metadata order. Do not derive expected
            # bytes from the generator's operations or recovered pack output.
            for key,direction in [('pack','write'),('unpack','read')]:
                ops=named[key]['operations']
                if [(m['field'],m['fieldType'],m['direction'])for m in ops]!=[(f['name'],f['kind'],direction)for f in fields]:raise ValueError('Wire order differs from independent metadata field order')
            total_fields+=len(fields)
            if total_fields>131072:raise ValueError('Total numeric validation fields exceed budget')
            row=dict(type=name,assembly=selection['targetAssembly'],typeIndex=ti,methods=5,fields=fields,vectors=vectors(name,fields),printResult=named['print']['constant'],methodIndices=[m['metadataMethodIndex']for m in ms])
            rows.append(row);signatures.extend(native_signature(script,m)for m in script['methods']);protected.append(dict(asset=script['asset'],sha256=script['after'],metaSha256=script['metaSha256']))
        except ValueError as error:blocked.append(dict(type=name,typeIndex=ti,reason=str(error)))
    output=new_output(args.output,[manifest,rp,op,rq])
    plan=dict(schemaVersion=1,profile=profile,types=rows)
    write_json(output/'vectors.json',plan);write_json(output/'expected-method-signatures.json',dict(methods=signatures))
    template=Path(__file__).parents[3]/'recovery/targets/unity_source/GreaRecordValidation.cs'
    (output/template.name).write_bytes(template.read_bytes())
    result=dict(schemaVersion=1,status='partial'if blocked else'prepared',selectedTypes=len(ids),preparedTypes=len(rows),preparedMethods=len(signatures),blockedTypes=blocked,request=dict(path=str(manifest),sha256=args.expected_manifest),sourceReport=spec['recordReport'],protectedScripts=protected,sourceExecuted=False,projectChanged=False,native='not_run',profileReview='caller-reviewed buffer semantics; metadata-ordered numeric records only',limitations=['Independent Python struct wire vectors; source metadata field order is required, not inferred from generated C#. No strings,arrays,nested records or custom methods in this validation profile.', 'Six vectors per type, every truncated byte capacity, null storage, field states,version endpoints and nonzero offsets. Native receipts distinguish type failures; preparing tests is not running tests.', 'Verify pinned adopted buffer sources and generated scripts in the selected project before execution. Run the emitted validator in Unity Play Mode; compile, behavior validation and adoption remain separate.'])
    write_json(output/'record-validation.json',result)
    return {k:result[k]for k in ('status','preparedTypes','preparedMethods','sourceExecuted','projectChanged','native')}|dict(report=str(output/'record-validation.json'))
