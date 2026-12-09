"""Independent fixed-width wire vectors from source metadata, not emitted C#."""
import base64
import hashlib
import struct

WIDTHS = {'byte':1, 'short':2, 'ushort':2, 'int':4, 'uint':4,
          'long':8, 'ulong':8, 'float':4}
SIGNED = {'short','int','long'}


def vectors(owner, fields):
    """Four bit boundaries and two field-distinct deterministic vectors.

    Floating point values are finite raw IEEE bits, including negative zero.
    Python struct supplies the independent big-endian wire oracle.
    """
    if not 1 <= len(fields) <= 256 or any(f['kind'] not in WIDTHS for f in fields):
        raise ValueError('Numeric record vector fields outside supported profile')
    result=[]
    for variant in range(6):
        values=[]; wire=bytearray()
        for field in fields:
            kind=field['kind'];width=WIDTHS[kind];bits=width*8
            if variant < 4:
                value=([0, 0x80000000, 0x3fc00000, 0xbe000000][variant] if kind=='float'
                       else [0, (1<<bits)-1, 1<<(bits-1), (1<<(bits-1))-1][variant])
            else:
                digest=hashlib.sha256((owner+'\0'+field['name']+'\0'+str(variant)).encode()).digest()
                value=int.from_bytes(digest[:width],'big')
                if kind=='float':value=(value & 0x807fffff) | 0x3f000000
            values.append(value.to_bytes(width,'big').hex())
            wire.extend(struct.pack('>'+{1:'B',2:'H',4:'I',8:'Q'}[width],value))
        result.append(dict(bits=values,wire=base64.b64encode(wire).decode()))
    return result
