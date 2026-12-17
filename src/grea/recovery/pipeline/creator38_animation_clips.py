"""Read published Creator 3.8 transform tracks and their CCON RealCurve buffers."""
import json
import math
import re
import struct
from pathlib import Path, PurePosixPath

import msgpack

from grea.recovery.io import sha, write_json


CLIP_INDEX = 'Assets/Game/Editor/Conversion/creator38-clips.json'


def ccon(data):
    if len(data) < 16:
        raise ValueError('truncated CCON')
    magic, version, size, document_size = struct.unpack_from('<4sIII', data)
    end = 16 + document_size
    if magic != b'CCON' or size != len(data) or end > size or version not in (1, 2):
        raise ValueError('invalid CCON header')
    raw = data[16:end]
    document = json.loads(raw) if version == 1 else msgpack.unpackb(raw, raw=False)
    chunks = []
    while end < size:
        start = (end + 7) & ~7
        if start + 4 > size:
            raise ValueError('truncated CCON chunk')
        length, = struct.unpack_from('<I', data, start)
        end = start + 4 + length
        if end > size:
            raise ValueError('invalid CCON chunk size')
        chunks.append(memoryview(data)[start+4:end])
    return document, chunks


def curve_keys(curve, chunks, read):
    if 'bytes' not in curve:
        times, values = curve['_times'], [read(v) for v in curve['_values']]
        if len(times) != len(values) or any(curve.get(k, 1) != 1 for k in ('preExtrapolation','postExtrapolation')):
            raise ValueError('invalid key count or unsupported curve extrapolation')
        return [key(t, v['value'], v.get('interpolationMode', 0), v.get('easingMethod', 0)) for t,v in zip(times,values)]
    ref = curve['bytes']
    offset, length = ref['offset'], ref['length']
    if (ref.get('ctor') != 'Uint8Array' or len(chunks) != 1 or type(offset) is not int or type(length) is not int or min(offset,length) < 0
            or offset+length > len(chunks[0]) or length<6):
        raise ValueError('invalid RealCurve byte range')
    data = chunks[0][offset:offset+length]
    pre, post, count = struct.unpack_from('<BBI',data)
    if (pre, post) != (1, 1) or count > (length-6)//12:
        raise ValueError('unsupported curve extrapolation or count')
    times = struct.unpack_from('<'+'f'*count,data,6)
    pos, keys = 6+4*count, []
    for t in times:
        flags, value = struct.unpack_from('<If',data,pos)
        pos += 8
        # Tangent weights are serialized even on some linear Creator clips.
        # They have no effect unless weighted cubic interpolation is selected.
        if flags & ~0x53:
            raise ValueError('weighted, eased or tangent RealCurve requires another curve mapping')
        mode = 0
        if flags & 2:
            if pos >= length:
                raise ValueError('truncated RealCurve interpolation')
            mode = data[pos]
            pos += 1
        for flag in (0x10, 0x40):
            if flags & flag:
                if pos+4 > length:
                    raise ValueError('truncated RealCurve tangent weight')
                weight, = struct.unpack_from('<f', data, pos)
                pos += 4
                if not math.isfinite(weight):
                    raise ValueError('invalid RealCurve tangent weight')
        keys.append(key(t,value,mode,0))
    if pos != length:
        raise ValueError('unexpected RealCurve bytes')
    return keys


def key(time, value, mode, easing):
    if mode not in (0,1) or easing or not math.isfinite(time) or not math.isfinite(value):
        raise ValueError('unsupported RealCurve key')
    return dict(time=time,value=value,interpolation=('linear','step')[mode])


def decode(document, chunks):
    def read(ref):
        if isinstance(ref, dict) and '__id__' in ref:
            index=ref['__id__']
            if type(index) is not int or not 0 <= index < len(document):
                raise ValueError('invalid clip object reference')
            return document[index]
        return ref
    clip = document[0]
    speed=clip.get('speed',1)
    if (clip.get('__type__') != 'cc.AnimationClip' or not clip.get('_tracks')
            or clip.get('_exoticAnimation') or clip.get('_embeddedPlayers') or clip.get('_events') or clip.get('_auxiliaryCurveEntries')
            or read(clip.get('_additiveSettings') or {}).get('enabled')
            or type(speed) not in (int,float) or not math.isfinite(speed) or speed<=0
            or clip.get('wrapMode',1) not in (0,1,2)):
        raise ValueError('unsupported clip content or playback timing')
    duration = clip['_duration']
    sample = clip.get('sample',60)
    if not math.isfinite(duration) or duration<=0 or not math.isfinite(sample) or sample<=0:
        raise ValueError('invalid source duration or sample rate')
    tracks=[]
    for item in clip['_tracks']:
        track=read(item)
        binding=read(track['_binding'])
        route=[read(x) for x in read(binding['path'])['_paths']]
        properties={'position':'m_LocalPosition.', 'scale':'m_LocalScale.'}
        if binding.get('proxy') or not route or not isinstance(route[-1],str):
            raise ValueError('unsupported animation binding')
        if track.get('__type__')=='cc.animation.VectorTrack' and track.get('_nComponents')==3 and route[-1] in (*properties,'eulerAngles'):
            if not isinstance(track.get('_channels'),list) or len(track['_channels'])<3:
                raise ValueError('incomplete animation vector channels')
            channels=[(axis,channel) for axis,channel in zip('xyz',track['_channels'][:3])]
            if route[-1]=='eulerAngles':
                native_type,native_prefix,value_scale='NativeEulerAnimation','angles.',1
            else:
                native_type,native_prefix,value_scale='Transform',properties[route[-1]],1
            segments=route[:-1]
        elif (track.get('__type__')=='cc.animation.RealTrack' and route[-1]=='opacity' and len(route)>1
              and isinstance(route[-2],dict) and route[-2].get('__type__')=='cc.animation.ComponentPath'
              and route[-2].get('component')=='cc.UIOpacity'):
            channels=[('',track['_channel'])]
            native_type,native_prefix,value_scale='CanvasGroup','m_Alpha',1/255
            segments=route[:-2]
        else:
            raise ValueError('unsupported animation track or binding')
        parts=[]
        for segment in segments:
            if not isinstance(segment,dict) or segment.get('__type__')!='cc.animation.HierarchyPath':
                raise ValueError('unsupported track path')
            parts.append(segment['path'])
        emitted=0
        for axis, channel in channels:
            curve = read(read(channel)['_curve'])
            if curve.get('__type__')!='cc.RealCurve':
                raise ValueError('unsupported channel curve')
            keys=curve_keys(curve,chunks,read)
            if keys:
                times=[k['time'] for k in keys]
                if times[0]<0 or times[-1]>duration+1e-5 or any(b<=a for a,b in zip(times,times[1:])):
                    raise ValueError('invalid source key times')
                if value_scale!=1:
                    if any(not 0<=k['value']<=255 for k in keys):
                        raise ValueError('source opacity outside 0..255')
                    keys=[dict(k,value=k['value']*value_scale) for k in keys]
                tracks.append(dict(path='/'.join(parts),nativeType=native_type,nativeProperty=native_prefix+axis,keys=keys))
                emitted+=1
        if native_type=='NativeEulerAnimation' and emitted!=3:
            raise ValueError('incomplete animated Euler vector')
    if not tracks:
        raise ValueError('clip contains no reproducible transform tracks')
    return dict(name=clip['_name'],duration=duration,sample=sample,speed=speed,speedKnown=True,wrap='loop' if clip.get('wrapMode')==2 else 'normal',
                assetOnly=True,convertible=True,tracks=tracks)


def install(project, assets, rows, spool, configs, *, input_rows=None):
    files={r['path']:r for r in rows}
    found, pending={}, {}

    def publish(sid, document, chunks, source_sha, document_sha=None):
        try:
            if not isinstance(document,list) or not document or not isinstance(document[0],dict) or document[0].get('__type__')!='cc.AnimationClip':
                raise ValueError('invalid source clip document')
            motion=decode(document,chunks)
        except (ValueError,IndexError,KeyError,TypeError,struct.error,msgpack.UnpackException) as exc:
            pending[sid]=str(exc)
            return
        if sid in found:
            raise ValueError('multiple source clip payloads for '+sid)
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', motion['name']).strip('. ')[:80] or 'AnimationClip'
        path = 'Assets/Game/Content/Animations/Creator38/'+sha(sid.encode())[:32]+'/'+name+'.creatorclip'
        motion.update(id=sid,path=path,sourceSha256=source_sha)
        if document_sha:
            motion['sourceDocumentSha256']=document_sha
        write_json(project/motion['path'],motion)
        found[sid]=motion

    # Creator 3.4 can publish a JSON document with a separately captured CCON
    # byte chunk. Resolve that chunk by the inspected input identity, not by
    # the bundle config directory or by guessing a filename.
    for asset in assets:
        if asset.get('kind')!='cc.AnimationClip' or not asset.get('ccon'):
            continue
        sid=asset['sourceId'];payload=asset['ccon'];chunk=payload.get('chunk') or {}
        source_rows=(input_rows or {}).get(sid,{})
        row=source_rows.get('cconChunk')
        if not row or row['sha256']!=chunk.get('sha256'):
            raise ValueError('Creator source clip chunk identity unavailable: '+sid)
        raw=(spool/row['sha256']).read_bytes()
        if sha(raw)!=row['sha256'] or len(raw)!=chunk.get('bytes'):
            raise ValueError('Creator source clip chunk changed: '+sid)
        for ref in payload.get('references') or []:
            offset,length=ref.get('offset'),ref.get('length')
            if type(offset) is not int or type(length) is not int or min(offset,length)<0 or offset+length>len(raw) or sha(raw[offset:offset+length])!=ref.get('sha256'):
                raise ValueError('Creator source clip reference changed: '+sid)
        doc=asset.get('document') or {}
        if doc.get('root')!=0:
            pending[sid]='unsupported clip root identity'
            continue
        document_row=source_rows.get('importPath') or {}
        publish(sid,doc.get('instances'),[memoryview(raw)],row['sha256'],document_row.get('sha256'))

    for config in configs:
        data=config['data']
        root=PurePosixPath(config['ledgerPath']).parent/data.get('importBase','import')
        ids={a['key']:a for a in assets if a.get('bundle')==data['name'] and not a.get('redirectBundle')}
        for path,row in files.items():
            p=PurePosixPath(path)
            if p.suffix not in ('.cconb','.bin') or p.parent.parent!=root:
                continue
            uuid=p.name.split('.')[0]
            if uuid not in ids:
                continue
            raw=(spool/row['sha256']).read_bytes()
            if not raw.startswith(b'CCON'):
                continue
            if sha(raw)!=row['sha256']:
                raise ValueError('source clip bytes changed')
            sid=ids[uuid]['sourceId']
            try:
                document,chunks=ccon(raw)
            except (ValueError,IndexError,KeyError,TypeError,struct.error,msgpack.UnpackException) as exc:
                pending[sid]=str(exc)
                continue
            if not isinstance(document,list) or not document or not isinstance(document[0],dict) or document[0].get('__type__')!='cc.AnimationClip':
                continue
            publish(sid,document,chunks,row['sha256'])
    if found:
        name='Creator38ClipImporter.cs'
        (project/'Assets/Game/Editor/Conversion'/name).write_bytes((Path(__file__).parents[1]/'targets'/name).read_bytes())
        # Native-control plans bind cc.Animation clips by source id through this index.
        write_json(project/CLIP_INDEX,dict(schemaVersion=1,clips=[dict(sourceId=k,path=v['path']) for k,v in sorted(found.items())]))
    return found,pending
