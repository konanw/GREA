"""Decode bounded source MonoBehaviour layouts pinned to declaration evidence.

This is an explicit metadata-derived layout, never an exact borrowed TypeTree
claim. Every byte must survive decoding and re-encoding before output is usable.
"""
import argparse
import hashlib
import json
import re
from grea.kernel.io import safe, new_output, write_json
from grea.features.asset.pinned_bundles import pinned_bundles
from grea.recovery.unity.unity_source_formats import load as load_unity_source


def layout_node(base,fields):
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode
    if not isinstance(fields,list) or len(fields)>512:raise ValueError('Metadata field budget exceeded')
    flat=[{k:v for k,v in n.items() if k!='m_Children'} for n in base.to_dict_list()]
    strings=[c for c in base.m_Children if c.m_Type=='string' and c.m_Name=='m_Name']
    if len(strings)!=1:raise ValueError('Unknown native MonoBehaviour prefix')
    def node(typ,name,level,size=-1,flags=0):
        return dict(m_Type=typ,m_Name=name,m_Level=level,m_ByteSize=size,m_Version=1,m_MetaFlag=flags)
    def add(field,level,element=False):
        if level>16 or len(flat)>8192:raise ValueError('Metadata layout nesting/node budget exceeded')
        name,kind=field['name'],field['kind']
        if not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',name):raise ValueError('Invalid field name')
        if kind=='string':
            rows=[{k:v for k,v in n.items() if k!='m_Children'} for n in strings[0].to_dict_list()]
            offset=level-rows[0]['m_Level'];rows[0]['m_Name']=name
            for row in rows:row['m_Level']+=offset
            flat.extend(rows)
        elif kind=='pptr':
            flat.extend([node('PPtr<Object>',name,level,12),node('int','m_FileID',level+1,4),node('SInt64','m_PathID',level+1,8)])
        elif kind in ('bool','byte','int','uint','float'):
            typ,size={'bool':('bool',1),'byte':('UInt8',1),'int':('int',4),'uint':('unsigned int',4),'float':('float',4)}[kind]
            flat.append(node(typ,name,level,size,16384 if kind in ('bool','byte') and not element else 0))
        elif kind=='struct':
            flat.append(node(field.get('typeName','SourceData'),name,level))
            if not isinstance(field.get('fields'),list) or len(field['fields'])>512:raise ValueError('Nested field budget exceeded')
            for child in field['fields']:add(child,level+1)
        elif kind=='array':
            flat.extend([node('vector',name,level),node('Array','Array',level+1,flags=16384),node('int','size',level+2,4)])
            add(dict(field['element'],name='data'),level+2,element=True)
        else:raise ValueError('Unsupported metadata layout field: '+kind)
    names=[f['name'] for f in fields]
    if len(names)!=len(set(names)) or set(names)&{n.m_Name for n in base.m_Children}:raise ValueError('Duplicate source field')
    for field in fields:add(field,1)
    return TypeTreeNode.from_list(flat)


def decode(args):
    import UnityPy
    from UnityPy.helpers.Tpk import get_typetree_node
    from grea.recovery.sources.unity_worker import MAX_VALUES, schema_node, type_identity
    from grea.recovery.unity.unity_stripped_layouts import read_verified_layout
    manifest,sources=pinned_bundles(args.manifest,args.expected_manifest);spec=json.loads(manifest.read_bytes())
    layouts=spec.get('layouts',[])
    if not 1<=len(layouts)<=128:raise ValueError('Expected 1..128 declaration layouts')
    models={};pins=[manifest]
    for layout in layouts:
        ev=layout['evidence'];p=safe(manifest.parent/ev['path']);raw=p.read_bytes()
        if len(raw)>1024**2 or hashlib.sha256(raw).hexdigest()!=ev['sha256']:raise ValueError('Declaration evidence changed')
        text=raw.decode();at=0
        for f in layout['fields']:
            literal=f['declaration'];pos=text.find(literal,at)
            if pos<0 or not re.search(r'\b'+re.escape(f['name'])+r'\s*;',literal):raise ValueError('Field order/name lacks declaration evidence')
            at=pos+len(literal)
            match=re.search(r'(?:public|private|protected|internal)\s+([\w.<>\[\]]+)\s+'+re.escape(f['name'])+r'\s*;',literal)
            if not match:raise ValueError('Unsupported field declaration')
            declared=match[1]
            if (f['kind']=='string' and declared!='string') or (f['kind']=='array' and not(declared.endswith('[]') or declared.startswith('List<'))) or (f['kind']=='pptr' and declared in ('string','int','float','bool','double','uint','long')):raise ValueError('Field kind contradicts declaration')
        key=tuple(layout['requiredSchemaIdentity'])
        if key in models:raise ValueError('Duplicate layout identity')
        models[key]=layout;pins.append(p)
    records=[];used=set()
    for path,pin in sources:
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=pin['sha256']:raise ValueError('Source changed')
        env=load_unity_source(raw)
        for obj in env.objects:
            key=type_identity(obj.assets_file,obj.serialized_type)
            if key not in models:continue
            if obj.serialized_type.node:raise ValueError('Embedded layout already exists; do not replace it')
            model=models[key];node=layout_node(get_typetree_node(obj.class_id,obj.version),model['fields'])
            data,_=read_verified_layout(obj,schema_node(node),node,MAX_VALUES)
            script=data['m_Script'];sf=obj.assets_file
            if script['m_FileID']:
                script_file=sf.externals[script['m_FileID']-1].path.rsplit('/',1)[-1].lower()
                matches=[f for f in env.assets if f.name.lower()==script_file]
                if len(matches)!=1:raise ValueError('Source MonoScript file unavailable')
                sf=matches[0]
            script_obj=sf.objects.get(script['m_PathID'])
            if not script_obj or script_obj.type.name!='MonoScript':raise ValueError('Source MonoScript unavailable')
            script_data=script_obj.read_typetree();source_type='.'.join(filter(None,[script_data['m_Namespace'],script_data['m_ClassName']]))
            if source_type!=model['sourceType']:raise ValueError('Declared source class identity differs')
            records.append(dict(file=obj.assets_file.name,pathId=str(obj.path_id),sourceType=model['sourceType'],sourceBundleSha256=pin['sha256'],sourceObjectSha256=hashlib.sha256(obj.get_raw_data()).hexdigest(),schemaEvidence=model['evidence'],layoutOrigin='explicit-source-declarations-with-byte-roundtrip',data=data))
            used.add(key)
    if set(models)!=used:raise ValueError('A selected source layout was not found')
    if len(json.dumps(records).encode())>64*1024**2:raise ValueError('Decoded metadata output budget exceeded')
    out=new_output(args.output,pins+[p for p,_ in sources]);write_json(out/'decoded-layouts.json',dict(schemaVersion=1,sourceManifestSha256=args.expected_manifest,records=records,sourceCodeExecuted=False,native='not_run'))
    return dict(status='decoded',objects=len(records),layouts=len(used),report=str(out/'decoded-layouts.json'),native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    p=argparse.ArgumentParser()
    for f in ['manifest','expected-manifest','output']:p.add_argument('--'+f,required=True)
    return Command('source','decode-mono-layouts',(),p,dict(command='source',action='decode-mono-layouts'),
        'Decode explicit source-declared MonoBehaviour layouts with exact binary roundtrips.',structured(lambda a:development_result(a,operation=decode)))
