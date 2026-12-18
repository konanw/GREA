"""Typed JSON from standalone Unity data objects with embedded TypeTrees.

Only explicitly selected source objects are decoded. Original scripts are never
loaded. A complete TypeTree binary roundtrip is required before a row is emitted.
"""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from grea.kernel.io import safe, new_output, write_json
from grea.recovery.layout import LayoutPlanner
from grea.features.asset.pinned_bundles import pinned_bundles
from grea.recovery.unity.unity_source_formats import load as load_unity_source

META={'m_GameObject','m_Script','m_Enabled','m_ObjectHideFlags','m_CorrespondingSourceObject','m_PrefabInstance','m_PrefabAsset'}
INTS={'SInt8':(8,True),'signed char':(8,True),'UInt8':(8,False),'char':(8,False),
      'short':(16,True),'SInt16':(16,True),'unsigned short':(16,False),'UInt16':(16,False),
      'int':(32,True),'SInt32':(32,True),'unsigned int':(32,False),'UInt32':(32,False),
      'long long':(64,True),'SInt64':(64,True),'unsigned long long':(64,False),'UInt64':(64,False)}


def shape(node,root=False):
    return dict(type=node.m_Type,name='' if root else node.m_Name,flags=node.m_MetaFlag,bytes=node.m_ByteSize,
                children=[shape(c) for c in node.m_Children])


def canonical(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()


def array_element(node):
    children=node.m_Children
    if len(children)==1 and children[0].m_Type=='Array':
        a=children[0]
        if len(a.m_Children)!=2 or a.m_Children[0].m_Name!='size' or a.m_Children[1].m_Name!='data':
            raise ValueError('Unsupported TypeTree array layout')
        return a.m_Children[1]
    return None


class TypedData:
    def __init__(self,root):
        self.nodes=[c for c in root.m_Children if c.m_Name not in META]
        self.definitions={};self.cached={}
        props={n.m_Name:self.schema(n) for n in self.nodes}
        if len(props)!=len(self.nodes):raise ValueError('Duplicate source field names')
        self.row=dict(type='object',properties=props,required=list(props),additionalProperties=False)

    def schema(self,node):
        typ=node.m_Type
        if typ.startswith('PPtr<'):raise ValueError('Asset pointers require a native binding adapter: '+node.m_Name)
        if typ in INTS:
            bits,signed=INTS[typ]
            if bits==64:return dict(type='string',integerEncoding='int64' if signed else 'uint64')
            return dict(type='integer',bits=64 if bits==32 and not signed else 32,
                minimum=-(2**(bits-1)) if signed else 0,maximum=2**(bits-(1 if signed else 0))-1)
        if typ=='bool':return dict(type='boolean')
        if typ=='string':return dict(type='string')
        if typ in ('float','double'):return dict(type='decimal')
        element=array_element(node)
        if element is not None:return dict(type='array',items=self.schema(element),maxItems=1000000)
        if not node.m_Children:raise ValueError('Unsupported TypeTree scalar: '+typ)
        # Shape includes original alignment and field order, not just a class name.
        signature=hashlib.sha256(canonical(shape(node,True))).hexdigest()
        if signature not in self.cached:
            name=re.sub('[^A-Za-z0-9_]','_',typ)+'_'+signature[:12]
            self.cached[signature]=name
            props={c.m_Name:self.schema(c) for c in node.m_Children}
            if len(props)!=len(node.m_Children):raise ValueError('Duplicate source field names')
            self.definitions[name]=dict(type='object',properties=props,required=list(props),additionalProperties=False)
        return {'$ref':'#/definitions/'+self.cached[signature]}

    def transform(self,node,value,reverse=False,depth=0):
        if depth>96:raise ValueError('TypeTree data depth exceeds budget')
        typ=node.m_Type
        if typ in INTS:
            bits,signed=INTS[typ]
            if reverse and bits==64:
                if not isinstance(value,str) or not re.fullmatch(r'0|-?[1-9][0-9]*',value):raise ValueError('Invalid integer text')
                value=int(value)
            if type(value)is not int or not (-(2**(bits-1)) if signed else 0)<=value<2**(bits-(1 if signed else 0)):
                raise ValueError('Source integer outside TypeTree range')
            return str(value) if bits==64 and not reverse else value
        if typ=='bool':
            if type(value)is not bool:raise ValueError('Expected source bool')
            return value
        if typ=='string':
            if not isinstance(value,str):raise ValueError('Expected source string')
            return value
        if typ in ('float','double'):
            if type(value) not in (float,int) or not math.isfinite(value):raise ValueError('Nonfinite or invalid source float requires an explicit adapter')
            return value
        element=array_element(node)
        if element is not None:
            if not isinstance(value,list) or len(value)>1000000:raise ValueError('Unsupported or oversized source array')
            return [self.transform(element,v,reverse,depth+1) for v in value]
        if not isinstance(value,dict) or set(value)!={c.m_Name for c in node.m_Children}:raise ValueError('Source structure differs from embedded TypeTree')
        return {c.m_Name:self.transform(c,value[c.m_Name],reverse,depth+1) for c in node.m_Children}

    def encode(self,data):
        return {n.m_Name:self.transform(n,data[n.m_Name]) for n in self.nodes}

    def restore(self,payload,original):
        result=dict(original)
        for n in self.nodes:result[n.m_Name]=self.transform(n,payload[n.m_Name],True)
        return result


def decode(args):
    import UnityPy
    from UnityPy.helpers.TypeTreeHelper import write_typetree
    from UnityPy.streams import EndianBinaryWriter
    manifest,sources=pinned_bundles(args.manifest,args.expected_manifest)
    spec=json.loads(manifest.read_bytes());selection=spec.get('objects',[])
    if not 1<=len(selection)<=10000:raise ValueError('Select 1..10000 exact data objects')
    selected={r['identity']:r for r in selection}
    if len(selected)!=len(selection) or len({r['runtimeKey'] for r in selection})!=len(selection) or any(not r['runtimeKey'] for r in selection):raise ValueError('Duplicate source identity or runtime key')
    for ev in spec.get('evidence',[]):
        p=safe(manifest.parent/ev['path'])
        if hashlib.sha256(p.read_bytes()).hexdigest()!=ev['sha256']:raise ValueError('Source usage evidence changed')
    if not spec.get('evidence'):raise ValueError('Source key/usage evidence is required')
    out=new_output(args.output,[manifest,*(p for p,_ in sources)]);planner=LayoutPlanner('unity')
    records=[];schemas={};failures=[];seen=set();total=0;models={}
    for path,pin in sources:
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=pin['sha256']:raise ValueError('Source bundle changed')
        env=load_unity_source(raw)
        scripts={(o.assets_file.name.lower(),o.path_id):o.read_typetree() for o in env.objects if o.type.name=='MonoScript'}
        for obj in env.objects:
            identity=obj.assets_file.name.lower()+':'+str(obj.path_id)
            if identity not in selected:continue
            if identity in seen:raise ValueError('Repeated selected object identity across bundles')
            seen.add(identity);request=selected[identity]
            try:
                if obj.type.name!='MonoBehaviour' or not obj.serialized_type.node:raise ValueError('Expected embedded TypeTree data object')
                data=obj.read_typetree();raw_object=obj.get_raw_data()
                if data.get('m_GameObject',{}).get('m_PathID')!=0:raise ValueError('Scene/Prefab components are outside data-table scope')
                ptr=data['m_Script']
                if ptr['m_FileID']!=0:raise ValueError('External script type needs explicit schema resolution')
                script=scripts.get((obj.assets_file.name.lower(),ptr['m_PathID']))
                if not script:raise ValueError('Missing exact source MonoScript identity')
                typ='.'.join(filter(None,[script['m_Namespace'],script['m_ClassName']]))
                if typ!=request['sourceType']:raise ValueError('Requested source type differs')
                node=obj.serialized_type.node;sh=hashlib.sha256(canonical(shape(node,True))).hexdigest()
                if sh not in models:models[sh]=TypedData(node)
                model=models[sh];value=dict(schemaVersion=1,rows=[model.encode(data)])
                payload=(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+'\n').encode()
                if len(payload)>64*1024**2 or total+len(payload)>2*1024**3:raise ValueError('Typed JSON output exceeds budget')
                decoded=json.loads(payload)['rows'][0];restored=model.restore(decoded,data)
                writer=EndianBinaryWriter(endian=obj.reader.endian);write_typetree(restored,node,writer,obj.assets_file)
                if writer.bytes!=raw_object:raise ValueError('TypeTree JSON binary roundtrip differs')
                wire=dict(format='unity-typetree-json',sourceType=typ,jsonSchema=dict(row=model.row,definitions=model.definitions))
                if typ in schemas and {k:v for k,v in schemas[typ].items() if k!='evidence'}!=wire:raise ValueError('Conflicting layouts for one source type')
                if typ not in schemas:
                    ev=out/'SourceEvidence'/('TypeTree-'+sh+'.json')
                    write_json(ev,dict(sourceBundleSha256=pin['sha256'],sourceScript=script,typeTreeSha256=sh,typeTree=shape(node),sourceCodeExecuted=False))
                    wire['evidence']=dict(path=str(ev),sha256=hashlib.sha256(ev.read_bytes()).hexdigest());schemas[typ]=wire
                target=planner.path(identity,'config','.json',metadata={'logicalPath':'Config/'+typ.replace('.','/')+'/'+data['m_Name'],'sourceName':data['m_Name']})
                dest=out/target;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(payload);total+=len(payload)
                records.append(dict(identity=identity,name=data['m_Name'],runtimeKey=request['runtimeKey'],schema=typ,rows=1,target=target,sha256=hashlib.sha256(payload).hexdigest(),bytes=len(payload),sourceBundleSha256=pin['sha256'],sourceObjectSha256=hashlib.sha256(raw_object).hexdigest(),typeTreeSha256=sh,binaryRoundtrip=True))
            except (ValueError,RuntimeError,NotImplementedError) as error:failures.append(dict(identity=identity,reason=str(error)))
    failures.extend(dict(identity=i,reason='Selected object not found') for i in sorted(set(selected)-seen))
    report=dict(schemaVersion=1,status='decoded' if not failures else 'partial',sourceManifestSha256=args.expected_manifest,records=records,schemas=schemas,failures=failures,rows=len(records),native='not_run')
    write_json(out/'table-export.json',report)
    return dict(status=report['status'],report=str(out/'table-export.json'),tables=len(records),types=len(schemas),failures=len(failures),native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    p=argparse.ArgumentParser()
    for key in ('manifest','expected-manifest','output'):p.add_argument('--'+key,required=True)
    return Command('config','decode-unity-data',(),p,dict(command='config',action='decode-unity-data'),
        'Decode selected standalone Unity data objects into typed JSON using embedded TypeTrees and exact binary roundtrips.',
        structured(lambda a:development_result(a,operation=decode)))
