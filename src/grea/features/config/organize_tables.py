"""Organize verified table fragments by source type without merging their keys or rows."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
from grea.kernel.io import safe, new_output, write_json
from grea.recovery.layout import LayoutPlanner


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)+'\n').encode('utf-8')


def organize(args):
    manifest=safe(args.manifest);raw=manifest.read_bytes()
    if len(raw)>8*1024**2 or hashlib.sha256(raw).hexdigest()!=args.expected_manifest:
        raise ValueError('Organization manifest changed or exceeds budget')
    spec=json.loads(raw)
    if spec.get('schemaVersion')!=1 or not 1<=len(spec['exports'])<=100:
        raise ValueError('Expected 1..100 pinned exports')
    if not 1<=args.max_file_mib<=32 or not 1<=args.max_keys_per_file<=1024:
        raise ValueError('File budget must be 1..32 MiB and 1..1024 keys')
    pins=[manifest];schemas={};groups=defaultdict(list);ids=set();keys=set();total=0
    for item in spec['exports']:
        source=safe(manifest.parent/item['source']);receipt=safe(manifest.parent/item['receipt'])
        receipt_raw=receipt.read_bytes()
        if len(receipt_raw)>64*1024**2 or hashlib.sha256(receipt_raw).hexdigest()!=item['sha256']:
            raise ValueError('Export receipt changed or exceeds budget')
        doc=json.loads(receipt_raw)
        if doc.get('failures'):raise ValueError('Only successful exports may be organized')
        pins.extend([source,receipt])
        for row in doc['records']:
            if row['identity'] in ids or not row.get('runtimeKey') or row['runtimeKey'] in keys:
                raise ValueError('Duplicate identity or missing/duplicate runtime key')
            ids.add(row['identity']);keys.add(row['runtimeKey'])
            if len(ids)>50000:raise ValueError('Table count exceeds 50000')
            path=safe(source/row['target'])
            if not path.is_relative_to(source):raise ValueError('Table path escapes source')
            size=path.stat().st_size;total+=size
            if size>64*1024**2 or total>8*1024**3:raise ValueError('JSON input budget exceeded')
            if hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:raise ValueError('JSON source changed')
            wire=doc['schemas'][row['schema']];kind=wire['sourceType']
            if kind in schemas:
                previous=dict(schemas[kind]);current=dict(wire)
                previous.pop('evidence',None);current.pop('evidence',None)
                if previous!=current:raise ValueError('Conflicting layouts for source type '+kind)
            else:schemas[kind]=wire
            groups[kind].append((row,path))
    if not ids:raise ValueError('No tables to organize')
    out=new_output(args.output,pins);planner=LayoutPlanner('unity');records=[];files=[]
    limit=args.max_file_mib*1024**2
    for kind,items in sorted(groups.items()):
        items.sort(key=lambda pair:pair[0]['runtimeKey'])
        repeated=len(items)>1;part=0;pending=[];documents={};budget=64
        def flush():
            nonlocal part,pending,documents,budget
            if not pending:return
            part+=1
            logical='Config/'+kind.replace('.','/')+('/Part'+str(part).zfill(4) if repeated else '')
            target=planner.path('table-group:'+kind+':'+str(part),'config','.json',metadata={'logicalPath':logical,'sourceName':kind.split('.')[-1]})
            value={'schemaVersion':1,'tables':documents} if repeated else next(iter(documents.values()))
            payload=encoded(value)
            if len(payload)>64*1024**2 or (len(payload)>limit and len(pending)>1):
                raise ValueError('Grouped JSON exceeds runtime budget: '+kind)
            dest=out/target;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(payload)
            sha=hashlib.sha256(payload).hexdigest()
            files.append(dict(target=target,sha256=sha,schema=kind,keys=len(pending),bytes=len(payload),grouped=repeated,oversizeSingleTable=len(payload)>limit))
            for row in pending:
                records.append(dict(row,sourceJsonSha256=row['sha256'],schema=kind,target=target,sha256=sha,grouped=repeated))
            pending=[];documents={};budget=64
        for row,path in items:
            raw=path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=row['sha256']:raise ValueError('JSON source changed during organization')
            document=json.loads(raw)
            if document.get('schemaVersion')!=1 or len(document['rows'])!=row['rows']:raise ValueError('Invalid source table document')
            # Include indentation introduced by the collection wrapper before allocation.
            addition=len(encoded({row['runtimeKey']:document}))+4*(raw.count(b'\n')+4)+16
            if pending and (budget+addition>limit or len(pending)>=args.max_keys_per_file):flush()
            documents[row['runtimeKey']]=document;pending.append(row);budget+=addition
        flush()
    report=dict(schemaVersion=1,status='organized',schemas=schemas,records=records,files=files,failures=[],
        sourceManifestSha256=args.expected_manifest,sourceTables=len(records),configurationTypes=len(schemas),
        jsonFiles=len(files),rows=sum(r['rows'] for r in records),native='not_run')
    write_json(out/'table-export.json',report)
    return dict(status='organized',report=str(out/'table-export.json'),tables=len(records),types=len(schemas),files=len(files),rows=report['rows'])


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    parser.add_argument('--max-file-mib',type=int,default=4)
    parser.add_argument('--max-keys-per-file',type=int,default=128)
    return Command('config','organize-tables',(),parser,{'command':'config','action':'organize-tables'},
        'Group source table fragments by type in bounded JSON files, retaining every runtime key and row.',
        structured(lambda a:development_result(a,operation=organize)))
