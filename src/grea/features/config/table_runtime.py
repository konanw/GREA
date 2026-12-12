"""Build an independent, typed JSON runtime candidate from verified table exports."""
import argparse
import copy
import hashlib
import json
import re
import shutil
from pathlib import Path
from grea.kernel.io import new_output, safe, write_json
from grea.development.configuration_v3 import generate_sources, check_schema
from grea.features.asset.recovered_layout import copy_asset


def runtime_schema(wire, name):
    def value(field):
        typ=field['type']
        if typ=='record':
            props={f['name']:value(f) for f in field['fields']}
            node={'type':'object','properties':props,'required':list(props),'additionalProperties':False}
        elif typ=='fixed32':
            node={'type':'object','properties':{'rawValue':{'type':'string','integerEncoding':'int64'}},'required':['rawValue'],'additionalProperties':False}
        elif typ in ('int64','uint64'):
            node={'type':'string','integerEncoding':typ}
        elif typ=='string32z':node={'type':'string'}
        elif typ.startswith('float'):node={'type':'decimal'}
        else:
            bits=int(re.search(r'\d+',typ)[0]);signed=typ.startswith('int')
            node={'type':'integer','bits':64 if bits==32 and not signed else 32,
                  'minimum':-(2**(bits-1)) if signed else 0,'maximum':2**(bits-1)-1 if signed else 2**bits-1}
        if 'count' in field:node={'type':'array','items':node,'minItems':field['count'],'maxItems':field['count']}
        return node
    if wire.get('format')=='unity-typetree-json':
        row=copy.deepcopy(wire['jsonSchema']['row'])
        definitions=copy.deepcopy(wire['jsonSchema']['definitions'])
    else:
        props={f['name']:value(f) for f in wire['fields']}
        row={'type':'object','properties':props,'required':list(props),'additionalProperties':False}
        definitions={}
    schema=dict(schemaVersion=2,id=name,namespace='Game.Configuration.'+name,rootName='Table',
        root={'type':'object','properties':{'schemaVersion':{'type':'integer','minimum':1,'maximum':1},
          'rows':{'type':'array','items':row}},
          'required':['schemaVersion','rows'],'additionalProperties':False})
    if definitions:schema['definitions']=definitions
    check_schema(schema)
    return schema


def prepare(args):
    source,receipt=safe(args.source),safe(args.receipt)
    catalog_name=getattr(args,'catalog_name','ConfigurationCatalog')
    catalog_namespace=getattr(args,'catalog_namespace','Game.Configuration')
    catalog_asset=getattr(args,'catalog_asset','Assets/Game/Content/Config/Common/TableCatalog.asset')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',catalog_name) or not re.fullmatch(r'Game\.Configuration(?:\.[A-Za-z_][A-Za-z0-9_]*)*',catalog_namespace):raise ValueError('Invalid catalog C# identity')
    if not re.fullmatch(r'Assets/Game/Content/Config/(?:[A-Za-z0-9_]+/)+[A-Za-z0-9_]+\.asset',catalog_asset):raise ValueError('Invalid catalog asset path')
    custom_catalog=catalog_name!='ConfigurationCatalog'
    if custom_catalog != (catalog_namespace!='Game.Configuration'):raise ValueError('Separate catalog requires both a distinct class and namespace')
    if custom_catalog and catalog_asset=='Assets/Game/Content/Config/Common/TableCatalog.asset':raise ValueError('Separate catalog requires a distinct asset path')
    raw=receipt.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=args.expected_receipt:raise ValueError('Table receipt changed')
    doc=json.loads(raw)
    if doc.get('failures') or not 1<=len(doc['records'])<=50000:raise ValueError('Complete bounded table export required')
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+[abfp][0-9]+',args.editor_version):raise ValueError('Exact Editor version required')
    keys=set();targets={}
    for row in doc['records']:
        path=safe(source/row['target'])
        if not row['target'].startswith('Assets/Game/Content/Config/') or not path.is_relative_to(source):raise ValueError('Unexpected JSON configuration path')
        if (path in targets and not row.get('grouped')) or not row.get('runtimeKey') or row['runtimeKey'] in keys:raise ValueError('Duplicate target or missing/duplicate runtime key')
        if path not in targets:targets[path]=(hashlib.sha256(path.read_bytes()).hexdigest(),row['schema'],bool(row.get('grouped')))
        if targets[path]!=(row['sha256'],row['schema'],bool(row.get('grouped'))):raise ValueError('JSON table changed or conflicting group schema')
        keys.add(row['runtimeKey'])
    names={key:re.sub(r'[^A-Za-z0-9_]','',wire.get('sourceType',key)) for key,wire in doc['schemas'].items()}
    if len(set(names.values()))!=len(names) or any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',v) for v in names.values()):raise ValueError('Conflicting or invalid schema type names')
    out=new_output(args.output,[source,receipt]);project=out/'Unity'
    (project/'Packages').mkdir(parents=True);(project/'ProjectSettings').mkdir()
    write_json(project/'Packages/manifest.json',{'dependencies':{'com.unity.nuget.newtonsoft-json':'3.2.2','com.unity.modules.jsonserialize':'1.0.0'}})
    (project/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: '+args.editor_version+'\n', newline="\n")
    scripts=project/'Assets/Game/Scripts/Domain/Configuration';scripts.mkdir(parents=True)
    branches=[];group_branches=[]
    for key,wire in doc['schemas'].items():
        name=names[key];schema=runtime_schema(wire,name);generated=generate_sources(schema)
        folder=scripts/name;folder.mkdir()
        (folder/'ConfigurationDtos.g.cs').write_text(generated['ConfigurationDtos.g.cs'].replace('auto-generated by GreaDevelopment','auto-generated by GREA'), newline="\n")
        (folder/'configuration.schema.json').write_text(generated['configuration.schema.json'], newline="\n")
        shared=generated['ConfigurationJsonRuntime.g.cs'].replace('namespace Game.Configuration.'+name+' {','namespace Game.Configuration {').replace('auto-generated by GreaDevelopment','auto-generated by GREA')
        runtime=scripts/'ConfigurationJsonRuntime.g.cs'
        if runtime.exists() and runtime.read_text()!=shared:raise ValueError('Runtime templates differ')
        runtime.write_text(shared, newline="\n")
        literal=json.dumps(json.dumps(schema,separators=(',',':')),ensure_ascii=True)
        branches.append('case '+json.dumps(key)+': return ConfigurationJsonRuntime.Read<Game.Configuration.'+name+'.Table>(json, '+literal+');')
        group_schema=dict(schema,root={'type':'object','properties':{'schemaVersion':{'type':'integer','minimum':1,'maximum':1},
            'tables':{'type':'dictionary','values':schema['root']}},'required':['schemaVersion','tables'],'additionalProperties':False})
        group_literal=json.dumps(json.dumps(group_schema,separators=(',',':')),ensure_ascii=True)
        group_branches.append('case '+json.dumps(key)+': return ReadGroup<Game.Configuration.'+name+'.Table>(json, '+group_literal+');')
    catalog=Path(__file__).with_name('ConfigurationCatalog.cs.txt').read_text().replace('// __READERS__','\n'.join(branches)).replace('// __GROUP_READERS__','\n'.join(group_branches))
    catalog=catalog.replace('namespace Game.Configuration {','namespace '+catalog_namespace+' {').replace('class ConfigurationCatalog :','class '+catalog_name+' :')
    catalog_path=project/('Assets/Game/Scripts/Services/Configuration/'+catalog_name+'.cs')
    catalog_path.parent.mkdir(parents=True,exist_ok=True);catalog_path.write_text(catalog, newline="\n")
    for row in doc['records']:
        dest=project/row['target']
        if not dest.exists():dest.parent.mkdir(parents=True,exist_ok=True);copy_asset(source/row['target'],dest)
    write_json(out/'runtime-plan.json',dict(schemaVersion=1,records=doc['records'],schemas=names,
        sourceReceiptSha256=args.expected_receipt,project=str(project),native='not_run',catalogName=catalog_name,catalogNamespace=catalog_namespace,catalogAsset=catalog_asset))
    return dict(status='prepared',report=str(out/'runtime-plan.json'),project=str(project),tables=len(doc['records']),native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    p=argparse.ArgumentParser()
    for flag in ('source','receipt','expected-receipt','editor-version','output'):p.add_argument('--'+flag,required=True)
    p.add_argument('--catalog-name',default='ConfigurationCatalog')
    p.add_argument('--catalog-namespace',default='Game.Configuration')
    p.add_argument('--catalog-asset',default='Assets/Game/Content/Config/Common/TableCatalog.asset')
    return Command('config','prepare-table-runtime',(),p,{'command':'config','action':'prepare-table-runtime'},
        'Generate typed JSON readers and a native reference catalog in an isolated Unity project.',
        structured(lambda a:development_result(a,operation=prepare)))
