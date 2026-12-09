"""Resolve pinned IL2CPP v29/wasm32 generic usages and compiler array blobs.

Layout reference: Perfare/Il2CppDumper, Il2Cpp/Il2CppClass.cs (v29 fields).
Reads use active data bytes by default. A separately verified source-defined
initial-memory contract can prove omitted zero bytes; unknown imported memory
and runtime-mutated pointers are never inferred.
"""
import argparse
import json
import hashlib
import re
import struct
import time

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import pinned, owner_names
from grea.recovery.code.wasm.wasm_code_sources import _u32, _metadata_v29
from grea.recovery.code.wasm.wasm_code_semantics import _sleb


class DataImage:
    # Distinct static words a generation may read (deterministic); the wall-clock
    # deadline only stops runaway work and must not decide results under load.
    READ_BUDGET = 1_000_000

    def __init__(self):
        self.ranges = []
        self.revision = 0
        self.cache = {}
        self.reads = 0
        self.initial_zero_size = 0
        self.initialization_evidence = None
        self.zero_reads = set()
        self.deadline = time.monotonic()+600

    def add(self, raw):
        self.revision += 1
        self.cache.clear()
        self.initial_zero_size=0;self.initialization_evidence=None;self.zero_reads.clear()
        if len(raw) > 128 * 1024**2 or raw[:8] != b'\0asm\x01\0\0\0':
            raise ValueError('Expected bounded WASM v1 source')
        cursor, seen = 8, False
        while cursor < len(raw):
            kind = raw[cursor]
            length, start = _u32(raw, cursor+1, len(raw))
            end = start+length
            if end > len(raw):
                raise ValueError('Truncated WASM section')
            cursor = end
            if kind != 11:
                continue
            if seen:
                raise ValueError('Duplicate WASM data section')
            seen = True
            count, at = _u32(raw, start, end)
            if count > 100000 or len(self.ranges)+count > 100000:
                raise ValueError('Data segment count exceeds budget')
            for _ in range(count):
                flag, at = _u32(raw, at, end)
                if flag == 2:
                    memory, at = _u32(raw, at, end)
                    if memory != 0:
                        raise ValueError('Only memory zero is supported')
                elif flag != 0:
                    raise ValueError('Only active constant-offset data segments are supported')
                if at >= end or raw[at] != 0x41:
                    raise ValueError('Data offset is not an i32 constant')
                address, at = _sleb(raw, at+1, 5)
                if not -(2**31) <= address < 2**31 or at >= end or raw[at] != 0x0b:
                    raise ValueError('Invalid wasm32 data offset')
                address &= 0xffffffff
                length, at = _u32(raw, at+1, end)
                if at+length > end or address+length > 2**32:
                    raise ValueError('Data payload exceeds source or wasm32 address space')
                self.ranges.append((address, raw[at:at+length]))
                at += length
            if at != end:
                raise ValueError('Trailing data section bytes')

    def word(self, address, signed=False):
        # Cached words cost nothing; the budget bounds distinct static reads.
        if address in self.cache:
            value = self.cache[address]
            return value-2**32 if signed and value >= 2**31 else value
        self.reads += 1
        if self.reads > self.READ_BUDGET or time.monotonic() > self.deadline:
            raise ValueError('Static metadata read budget exceeded')
        if type(address) is not int or not 0 <= address <= 2**32-4:
            raise ValueError('Invalid wasm32 read address')
        # Bytes come from the flattened image: later segments overwrite earlier
        # ones, even when a word straddles segments. Uninitialized bytes stay unknown.
        flat, known = self._flat()
        result = bytearray(4)
        for i, pos in enumerate(range(address, address+4)):
            if pos < len(known) and known[pos]:
                result[i] = flat[pos]
            elif pos < self.initial_zero_size:
                self.zero_reads.add(pos)
            else:raise ValueError('Address is not covered by source data: '+str(pos))
        value = int.from_bytes(result, 'little')
        self.cache[address] = value
        return value-2**32 if signed and value >= 2**31 else value

    def _flat(self):
        # One byte image per segment set (rebuilt when segments change), applied in order.
        if getattr(self, '_flat_revision', None) != (self.revision, len(self.ranges)):
            end = max((start+len(data) for start, data in self.ranges), default=0)
            if end > 512 * 1024**2:raise ValueError('Data image exceeds budget')
            flat = bytearray(end); known = bytearray(end)
            for start, data in self.ranges:
                flat[start:start+len(data)] = data; known[start:start+len(data)] = b'\1'*len(data)
            self._flat_image = (flat, known); self._flat_revision = (self.revision, len(self.ranges))
        return self._flat_image

    def words(self, address, count):
        """Read a bounded contiguous table of unsigned words as one budgeted read."""
        self.reads += 1
        if self.reads > self.READ_BUDGET or time.monotonic() > self.deadline:
            raise ValueError('Static metadata read budget exceeded')
        if type(count) is not int or not 0 < count <= 1 << 20 or type(address) is not int or not 0 <= address <= 2**32-4*count:
            raise ValueError('Invalid wasm32 table read')
        end = address+4*count;buffer = bytearray(4*count);known = bytearray(4*count)
        # Apply ranges in order so later segments overwrite earlier ones, as in word().
        for start, data in self.ranges:
            lo, hi = max(start, address), min(start+len(data), end)
            if lo < hi:
                buffer[lo-address:hi-address] = data[lo-start:hi-start];known[lo-address:hi-address] = b'\1'*(hi-lo)
        for i in range(len(known)):
            if not known[i]:
                if address+i < self.initial_zero_size:self.zero_reads.add(address+i)
                else:raise ValueError('Address is not covered by source data: '+str(address+i))
        import struct
        return list(struct.unpack('<%dI' % count, bytes(buffer)))


class Resolver:
    def __init__(self, image, metadata, registration, raw_metadata=None, *, cache_types=False):
        self.image, self.metadata = image, metadata
        self.raw_metadata, self.registration = raw_metadata, registration
        self.type_visits = 0
        self.type_cache={} if cache_types else None
        self.type_cache_revision=image.revision
        self.names = owner_names(metadata['types'], range(len(metadata['types'])))
        self.inst_count = image.word(registration+8)
        self.inst_table = image.word(registration+12)
        self.spec_count = image.word(registration+32)
        self.spec_table = image.word(registration+36)
        if not 0 <= self.inst_count <= 1000000 or not 0 <= self.spec_count <= 1000000:
            raise ValueError('Generic registration counts exceed bounds')
        if self.inst_count and self.inst_table == 0 or self.spec_count and self.spec_table == 0:
            raise ValueError('Generic registration pointers are null')

    def name(self, index):
        if index not in self.names:
            raise ValueError('Type definition index outside metadata')
        ns, name = self.names[index]
        return ns+'.'+name if ns else name

    def inst(self, index, seen=()):
        if index == -1:
            return []
        if not 0 <= index < self.inst_count:
            raise ValueError('Generic instance index outside registration')
        return self.instance(self.image.word(self.inst_table+index*4), seen)

    def instance(self, address, seen):
        if address == 0:
            raise ValueError('Null generic instance')
        count = self.image.word(address)
        argv = self.image.word(address+4)
        if not 1 <= count <= 64:
            raise ValueError('Generic argument count outside supported range')
        return [self.type(self.image.word(argv+i*4), seen) for i in range(count)]

    def type(self, address, seen=()):
        if self.type_cache is not None and self.type_cache_revision!=self.image.revision:
            self.type_cache.clear();self.type_cache_revision=self.image.revision
        if not seen and self.type_cache is not None and address in self.type_cache:
            import copy
            return copy.deepcopy(self.type_cache[address])
        self.type_visits += 1
        if self.type_visits > 16384:
            raise ValueError('Generic type expansion exceeds budget')
        if address == 0 or address in seen or len(seen) >= 16:
            raise ValueError('Null, cyclic or excessively nested IL2CPP type')
        seen = (*seen, address)
        data = self.image.word(address)
        bits = self.image.word(address+4)
        kind = (bits >> 16) & 255
        primitive = {1:'void',2:'bool',3:'char',4:'sbyte',5:'byte',6:'short',7:'ushort',8:'int',9:'uint',10:'long',11:'ulong',12:'float',13:'double',14:'string',24:'IntPtr',25:'UIntPtr',28:'object'}
        if kind in primitive:
            result = dict(name=primitive[kind])
        elif kind in (17,18):
            result = dict(name=self.name(data),typeDefinitionIndex=data)
        elif kind in (15,16,29):
            element = self.type(data, seen)
            result = dict(name=element['name']+{15:'*',16:'&',29:'[]'}[kind],element=element)
        elif kind == 21:
            base = self.type(self.image.word(data), seen)
            arguments = self.instance(self.image.word(data+4), seen)
            result = dict(name=base['name']+'<'+','.join(a['name']for a in arguments)+'>',definition=base,arguments=arguments)
        elif kind in (19,30) and self.raw_metadata is not None:
            raw=self.raw_metadata
            if len(raw)<8+31*8 or struct.unpack_from('<II',raw,0)!=(0xfab11baf,29):raise ValueError('Expected complete v29 generic parameter metadata')
            po,ps=struct.unpack_from('<II',raw,8+12*8);so,ss=struct.unpack_from('<II',raw,8+2*8);co,cs=struct.unpack_from('<II',raw,8+14*8)
            if ps%16 or cs%16 or po+ps>len(raw)or co+cs>len(raw)or so+ss>len(raw)or data>=ps//16:raise ValueError('Generic parameter outside raw metadata')
            container,ni,_,_,number,flags=struct.unpack_from('<iIhhHH',raw,po+data*16)
            if not 0<=container<cs//16 or ni>=ss:raise ValueError('Generic parameter container/name outside metadata')
            owner,count,method,start=struct.unpack_from('<iiii',raw,co+container*16)
            if method!=int(kind==30)or not 0<=number<count or data!=start+number:raise ValueError('Generic parameter kind/ordinal differs')
            end=raw.find(b'\0',so+ni,so+ss)
            if end<0:raise ValueError('Unterminated generic parameter name')
            name=raw[so+ni:end].decode('utf-8')
            if not re.fullmatch(r'[A-Za-z_]\w*',name):raise ValueError('Unsupported generic parameter name')
            result=dict(name=name,genericParameterIndex=data,genericContainerIndex=container,number=number,methodParameter=kind==30)
        else:
            raise ValueError('Unsupported IL2CPP type kind: '+str(kind))
        result=dict(result,address=address,typeKind=kind,byRef=bool(bits&(1<<29)),pinned=bool(bits&(1<<30)))
        if len(seen)==1 and self.type_cache is not None:
            import copy
            self.type_cache[address]=copy.deepcopy(result)
        return result

    def registered_type(self, index):
        count = self.image.word(self.registration+24)
        table = self.image.word(self.registration+28)
        if count > 1000000 or not 0 <= index < count:
            raise ValueError('IL2CPP type index outside registration')
        if not table:
            raise ValueError('Registered type table pointer is null')
        return self.type(self.image.word(table+index*4))

    def usage(self, address):
        encoded = self.image.word(address)
        kind = encoded >> 29
        index = (encoded & 0x1ffffffe) >> 1
        if encoded & 1 != 1 or kind not in (1,2,3,4,5,6):
            raise ValueError('Expected encoded type, method, static field or string usage, not runtime pointer/other kind')
        if kind in (1,2):
            return dict(kind='type-info' if kind == 1 else 'il2cpp-type',
                        address=address,encoded=encoded,registeredTypeIndex=index,
                        type=self.registered_type(index))
        if kind == 4:
            return self.field_blob(address,encoded,index)
        if kind == 5:
            return self.string_literal(address,encoded,index)
        if kind == 3:
            if index >= len(self.metadata['methods']):raise ValueError('Method definition index outside metadata')
            method=self.metadata['methods'][index]
            if method['genericContainerIndex']>=0 or self.metadata['types'][method['declaringType']]['genericContainerIndex']>=0:
                raise ValueError('Open generic method requires a bound method specification')
            return dict(kind='method-definition',address=address,encoded=encoded,metadataMethodIndex=index,
                        owner=self.name(method['declaringType']),name=method['name'],token=method['token'])
        if index >= self.spec_count:
            raise ValueError('Method specification index outside registration')
        pointer = self.spec_table+index*12
        method_index = self.image.word(pointer, True)
        if not 0 <= method_index < len(self.metadata['methods']):
            raise ValueError('Method definition index outside metadata')
        method = self.metadata['methods'][method_index]
        class_args = self.inst(self.image.word(pointer+4,True))
        method_args = self.inst(self.image.word(pointer+8,True))
        if method_args and method['genericContainerIndex'] < 0:
            raise ValueError('Generic method arguments attached to nongeneric declaration')
        if class_args and self.metadata['types'][method['declaringType']]['genericContainerIndex'] < 0:
            raise ValueError('Generic class arguments attached to nongeneric owner')
        return dict(kind='generic-method',address=address,encoded=encoded,methodSpecIndex=index,metadataMethodIndex=method_index,
                    owner=self.name(method['declaringType']),name=method['name'],token=method['token'],
                    classArguments=class_args,methodArguments=method_args)

    def string_literal(self, address, encoded, index):
        """v29 length/dataIndex entries; not the null-terminated name table."""
        raw = self.raw_metadata
        if raw is None or len(raw) < 24 or struct.unpack_from('<II',raw) != (0xFAB11BAF,29):
            raise ValueError('Raw v29 metadata required for string literals')
        entries, size, data, data_size = struct.unpack_from('<IIII',raw,8)
        if entries < 24 or data < 24 or size % 8 or entries+size > len(raw) or data+data_size > len(raw):
            raise ValueError('String literal tables outside metadata bounds')
        if not 0 <= index < size//8:
            raise ValueError('String literal index outside metadata')
        length, offset = struct.unpack_from('<Ii',raw,entries+index*8)
        if length > 65536 or offset < 0 or offset+length > data_size:
            raise ValueError('String literal payload exceeds bounds or budget')
        payload = raw[data+offset:data+offset+length]
        # Keep malformed byte sequences as explicit gaps, not replacement text.
        text = payload.decode('utf-8')
        return dict(kind='string-literal',address=address,encoded=encoded,stringLiteralIndex=index,
                    dataIndex=offset,bytes=length,sha256=hashlib.sha256(payload).hexdigest(),
                    hex=payload.hex(),text=text)

    def field_blob(self, address, encoded, index):
        raw = self.raw_metadata
        if raw is None:
            raise ValueError('Raw v29 metadata required for field references')
        def table(pair,width):
            if len(raw) < 8+(pair+1)*8:
                raise ValueError('Missing field metadata table header')
            offset,size = struct.unpack_from('<II',raw,8+pair*8)
            if size % width or offset+size > len(raw):
                raise ValueError('Field metadata table outside bounds')
            return offset,size
        offset,size = table(22,8)  # fieldRefs, not the global fields table!
        if index >= size//8:
            raise ValueError('Field reference index outside metadata')
        owner_index,relative_field = struct.unpack_from('<ii',raw,offset+index*8)
        owner = self.registered_type(owner_index)
        if 'typeDefinitionIndex' not in owner:
            raise ValueError('Static blob owner must be a concrete type definition')
        definition = self.metadata['types'][owner['typeDefinitionIndex']]
        if not 0 <= relative_field < definition['fieldCount']:
            raise ValueError('Relative field index outside owner')
        field_index = definition['fieldStart']+relative_field
        if not 0 <= field_index < len(self.metadata['fields']):
            raise ValueError('Global field index outside metadata')
        field = self.metadata['fields'][field_index]
        field_type = self.registered_type(field['typeIndex'])
        match = re.search(r'(?:^|\.)__StaticArrayInitTypeSize=(\d+)$',field_type['name'])
        if not match or not 1 <= int(match[1]) <= 65536:
            raise ValueError('Only bounded compiler static-array blobs are supported')
        length = int(match[1])
        offset,size = table(7,12)
        if size//12 > 1000000:
            raise ValueError('Field default rows exceed inspection budget')
        default = None
        for row,at in enumerate(range(offset,offset+size,12)):
            if row % 1024 == 0 and time.monotonic() > self.image.deadline:
                raise ValueError('Static metadata read budget exceeded')
            if struct.unpack_from('<i',raw,at)[0] != field_index:
                continue
            if default is not None:
                raise ValueError('Static field default is absent or ambiguous')
            default = struct.unpack_from('<iii',raw,at)
        if default is None:
            raise ValueError('Static field default is absent or ambiguous')
        _,type_index,data_index = default
        if self.registered_type(type_index)['name'] != field_type['name']:
            raise ValueError('Static field default type differs')
        offset,size = table(8,1)
        if data_index < 0 or data_index+length > size:
            raise ValueError('Static field payload exceeds default-value data')
        data = raw[offset+data_index:offset+data_index+length]
        digest = hashlib.sha256(data).hexdigest()
        # The compiler embeds a content hash in this synthetic field's name.
        # Requiring it catches a wrong v29 fieldRefs/default table interpretation.
        if not re.fullmatch('[A-Fa-f0-9]{64}',field['name']) or field['name'].lower() != digest:
            raise ValueError('Compiler static-array field SHA256 does not match payload')
        return dict(kind='static-array-blob',address=address,encoded=encoded,fieldRefIndex=index,
                    metadataFieldIndex=field_index,owner=owner['name'],name=field['name'],token=field['token'],
                    fieldType=field_type['name'],defaultDataIndex=data_index,bytes=length,sha256=digest,hex=data.hex())


def inspect(args):
    manifest = safe(args.manifest)
    if manifest.stat().st_size > 1024**2:
        raise ValueError('Metadata inspection request exceeds 1 MiB')
    spec = json.loads(pinned(manifest,args.expected_manifest))
    if spec.get('schemaVersion') != 1 or spec.get('pointerBits') != 32:
        raise ValueError('Expected schemaVersion 1 and explicit pointerBits 32')
    addresses = spec['usageAddresses']
    if not isinstance(addresses,list) or not 1 <= len(addresses) <= 256 or any(type(a)is not int or not 0 <= a <= 2**32-4 for a in addresses) or len(set(addresses)) != len(addresses):
        raise ValueError('Expected 1..256 distinct wasm32 usage addresses')
    registration = spec['metadataRegistrationAddress']
    if type(registration)is not int or not 0 <= registration <= 2**32-40:
        raise ValueError('Invalid explicit metadata registration address')
    segments = spec['segments']
    if not isinstance(segments,list) or not 1 <= len(segments) <= 8:
        raise ValueError('Expected 1..8 ordered source segments')
    inputs = [manifest]
    image = DataImage()
    total = 0
    for segment in segments:
        path = safe(manifest.parent/segment['path'])
        size = path.stat().st_size
        total += size
        if size > 128*1024**2 or total > 256*1024**2:
            raise ValueError('Ordered source segments exceed byte budget')
        image.add(pinned(path,segment['sha256']))
        inputs.append(path)
    path = safe(manifest.parent/spec['metadata']['path'])
    if path.stat().st_size > 128*1024**2:
        raise ValueError('Metadata exceeds byte budget')
    raw_metadata = pinned(path,spec['metadata']['sha256'])
    metadata = _metadata_v29(raw_metadata)
    inputs.append(path)
    resolver = Resolver(image,metadata,registration,raw_metadata)
    records = [resolver.usage(a) for a in addresses]
    out = new_output(args.output,inputs)
    report = dict(schemaVersion=1,source=spec,requestSha256=args.expected_manifest,usages=records,
                  sourceExecuted=False,native='not_run',limitations=['Only v29 wasm32 encoded type-info/type usages, nongeneric method-definition and generic-method usages, UTF8 string literals and SHA256-named compiler static-array field references; registration address supplied explicitly, not discovered or guessed.', 'Reads only covered active-data bytes in caller-specified segment order; uninitialized/imported/runtime memory is not inferred.', 'Resolves static identities and exact blob/string bytes. Array element type/endianness, shared method behavior, dependency implementation and Unity adoption remain to be verified.'])
    write_json(out/'wasm-metadata.json',report)
    return dict(status='inspected',usages=len(records),report=str(out/'wasm-metadata.json'),sourceExecuted=False,projectChanged=False,native='not_run')
