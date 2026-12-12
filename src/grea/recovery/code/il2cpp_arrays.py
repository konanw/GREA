"""Read v29 compiler-initialized array fields for native and WebAssembly recovery."""
import hashlib
import re
import struct
import time


PRIMITIVE_WIDTHS = {'bool': 1, 'byte': 1, 'sbyte': 1, 'char': 2, 'short': 2, 'ushort': 2,
           'int': 4, 'uint': 4, 'float': 4, 'long': 8, 'ulong': 8, 'double': 8}


def _literal(element, raw):
    unsigned = int.from_bytes(raw, 'little')
    if element == 'bool':
        if unsigned > 1:
            raise ValueError('Static array contains a noncanonical boolean')
        return 'true' if unsigned else 'false'
    if element == 'float':
        return f'System.BitConverter.Int32BitsToSingle(unchecked((int)0x{unsigned:08x}u))'
    if element == 'double':
        return f'System.BitConverter.Int64BitsToDouble(unchecked((long)0x{unsigned:016x}UL))'
    if element == 'char':
        return '(char)' + str(unsigned)
    if element in ('sbyte', 'short', 'int', 'long'):
        return str(int.from_bytes(raw, 'little', signed=True)) + ('L' if element == 'long' else '')
    return str(unsigned) + {'uint': 'u', 'ulong': 'UL'}.get(element, '')


def array_items(element,count,blob):
    data = bytes.fromhex(blob['hex'])
    width = PRIMITIVE_WIDTHS[element]
    if len(data) != blob['bytes'] or len(data) != count * width or hashlib.sha256(data).hexdigest() != blob['sha256']:
        raise ValueError('Static array allocation differs from its original field payload')
    return [_literal(element, data[i:i+width]) for i in range(0, len(data), width)]


def field_blob(raw,metadata,registered_type,address,encoded,index,deadline=None):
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
    if not 0 <= index < size//8:
        raise ValueError('Field reference index outside metadata')
    owner_index,relative_field = struct.unpack_from('<ii',raw,offset+index*8)
    owner = registered_type(owner_index)
    if 'typeDefinitionIndex' not in owner:
        raise ValueError('Static blob owner must be a concrete type definition')
    definition = metadata['types'][owner['typeDefinitionIndex']]
    if not 0 <= relative_field < definition['fieldCount']:
        raise ValueError('Relative field index outside owner')
    field_index = definition['fieldStart']+relative_field
    if not 0 <= field_index < len(metadata['fields']):
        raise ValueError('Global field index outside metadata')
    field = metadata['fields'][field_index]
    field_type = registered_type(field['typeIndex'])
    match = re.search(r'(?:^|\.)__StaticArrayInitTypeSize=(\d+)$',field_type['name'])
    if match:
        length = int(match[1])
    elif owner['name'].rsplit('.', 1)[-1] == '<PrivateImplementationDetails>':
        length = field_type.get('initializerStorageBytes', 0)
    else:
        length = 0
    if not 1 <= length <= 65536:
        raise ValueError('Only bounded compiler static-array blobs are supported')
    offset,size = table(7,12)
    if size//12 > 1000000:
        raise ValueError('Field default rows exceed inspection budget')
    default = None
    for row,at in enumerate(range(offset,offset+size,12)):
        if deadline is not None and row % 1024 == 0 and time.monotonic() > deadline:
            raise ValueError('Static metadata read budget exceeded')
        if struct.unpack_from('<i',raw,at)[0] != field_index:
            continue
        if default is not None:
            raise ValueError('Static field default is absent or ambiguous')
        default = struct.unpack_from('<iii',raw,at)
    if default is None:
        raise ValueError('Static field default is absent or ambiguous')
    _,type_index,data_index = default
    default_type = registered_type(type_index)
    if (default_type['name'] != field_type['name']
            or default_type.get('initializerStorageBytes') != field_type.get('initializerStorageBytes')):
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
