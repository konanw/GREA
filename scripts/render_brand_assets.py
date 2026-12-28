#!/usr/bin/env python3
"""Deterministically rasterize ONLY grea's restricted rect/polygon SVG brand sources."""
import argparse
import hashlib
import io
import struct
import zlib
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from PIL import Image,ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from grea.brand_assets import validate_asset,SIZES

ROOT=Path(__file__).resolve().parents[1]


def render(raw,size):
    image=Image.new('RGBA',(size*4,size*4));draw=ImageDraw.Draw(image);scale=size*4/512
    for node in ET.fromstring(raw):
        tag=node.tag.rsplit('}',1)[-1];color=node.attrib['fill']
        if tag=='polygon':
            values=[float(v)*scale for v in node.attrib['points'].replace(',',' ').split()];draw.polygon(list(zip(values[::2],values[1::2])),fill=color)
        elif tag=='rect':
            x,y,w,h=[float(node.get(k,'0'))*scale for k in ('x','y','width','height')];draw.rounded_rectangle((x,y,x+w,y+h),radius=float(node.get('rx','0'))*scale,fill=color)
        else:raise ValueError('Unsupported own SVG primitive')
    return image.resize((size,size),Image.Resampling.LANCZOS)


def reversed_bits(value,count):
    return int(format(value,'0%db'%count)[::-1],2)


def huffman_tables():
    """Fixed DEFLATE codes, least significant bit first: literals, then (code, bits) for every match length."""
    def symbol(value):
        code,count=((0x30+value,8) if value<144 else (0x190+value-144,9) if value<256 else (value-256,7) if value<280 else (0xC0+value-280,8))
        return reversed_bits(code,count),count
    lengths={258:symbol(285)};value,length=257,3
    for extra in (0,0,1,2,3,4,5):
        for _ in range(4):
            for offset in range(1<<extra):
                if length+offset<258:code,count=symbol(value);lengths[length+offset]=(code|offset<<count,count+extra)
            value+=1;length+=1<<extra
    return [symbol(value) for value in range(256)],lengths,symbol(256)


def distance_code(distance):
    if distance<5:return reversed_bits(distance-1,5),5
    extra=(distance-1).bit_length()-2;code=2*extra+2+((distance-1)>>extra&1)
    return reversed_bits(code,5)|((distance-1)&(1<<extra)-1)<<5,5+extra


def deflate(raw,distances):
    """A zlib stream whose bytes depend only on the input. Platform zlib and zlib-ng encode the same data differently.

    One block with fixed codes; matches are looked for only at the given distances, which suits flat drawings."""
    literals,lengths,end=huffman_tables();codes=[(d,*distance_code(d)) for d in distances]
    out=bytearray(b'\x78\x01');pending,filled=0b011,3;at=0  # Final block, fixed codes.
    while at<len(raw):
        best=(0,0,0)
        for distance,code,count in codes:
            size=0
            if distance<=at:
                while size<258 and at+size<len(raw) and raw[at+size]==raw[at+size-distance]:size+=1
            if size>best[0]:best=(size,code,count)
        size,code,count=best
        if size>2:tokens=(lengths[size],(code,count))
        else:size=1;tokens=(literals[raw[at]],)
        for code,count in tokens:pending|=code<<filled;filled+=count
        while filled>7:out.append(pending&255);pending>>=8;filled-=8
        at+=size
    pending|=end[0]<<filled;filled+=end[1]
    out+=pending.to_bytes((filled+7)//8,'little')
    return bytes(out)+struct.pack('>I',zlib.adler32(raw))


def png_bytes(image):
    # Every row stores its difference from the row above, so flat areas become runs of zeros.
    stride=image.width*4;pixels=bytes(stride)+image.tobytes()
    raw=b''.join(b'\2'+bytes((now-above)&255 for now,above in zip(pixels[at:at+stride],pixels[at-stride:at])) for at in range(stride,len(pixels),stride))
    def chunk(name,value):return struct.pack('>I',len(value))+name+value+struct.pack('>I',zlib.crc32(name+value))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',image.width,image.height,8,6,0,0,0))+chunk(b'IDAT',deflate(raw,(1,4,stride+1)))+chunk(b'IEND',b'')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check',action='store_true');parser.add_argument('--preview',type=Path);args=parser.parse_args();assets=ROOT/'plugin/assets';expected={};identity={}
    for name in ('icon','logo_light','logo_dark'):
        raw=(assets/(name+'.svg')).read_bytes();validate_asset('plugin/assets/'+name+'.svg',raw);identity[name+'.svg']=hashlib.sha256(raw).hexdigest()
        for size in SIZES:
            image=render(raw,size);assert image.getextrema()[3]==(0,255);data=png_bytes(image);path=name+'_'+str(size)+'.png';validate_asset('plugin/assets/'+path,data);expected[path]=data;identity[path]=hashlib.sha256(data).hexdigest()
    expected['brand.json']=(json.dumps(dict(schema_version=1,author='GREA contributors',license='MIT',design='Original geometric G with reassembled tiles; no game/vendor trademark assets',renderer='restricted SVG rect/polygon, Pillow 13.0.0, 4x antialias; fixed DEFLATE PNG',files=identity),indent=2,sort_keys=True)+'\n').encode()
    for name,data in expected.items():
        target=assets/name
        if args.check:
            if not target.is_file() or target.read_bytes()!=data:raise ValueError('Brand export drift: '+name)
        else:target.write_bytes(data)
    if args.preview:
        canvas=Image.new('RGB',(820,380),'white');draw=ImageDraw.Draw(canvas)
        for row,(background,variant) in enumerate([('#F1F5F9','logo_light'),('#0B1220','logo_dark')]):
            draw.rectangle((0,row*190,820,(row+1)*190),fill=background)
            for col,size in enumerate(SIZES):
                image=render((assets/(variant+'.svg')).read_bytes(),size);shown=image if size<=128 else image.resize((144,144),Image.Resampling.LANCZOS);canvas.paste(shown,(col*164+12,row*190+12),shown);draw.text((col*164+12,row*190+164),str(size),fill='#64748B')
        args.preview.parent.mkdir(parents=True,exist_ok=True)
        with args.preview.open('xb') as f:canvas.save(f,format='PNG')
    print(json.dumps(dict(status='verified' if args.check else 'rendered',exports=len(expected))))


if __name__=='__main__':main()
