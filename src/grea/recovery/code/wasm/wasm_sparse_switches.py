"""Bind bounded LLVM switch reads to the ordered WASM data image."""

from bisect import bisect_right
from functools import lru_cache
from hashlib import sha256
import re

from .wasm_code_sources import _u32
from .wasm_lookup_tables import MAX_ENTRIES
from .wasm_memory_image import memory_contract
from .wasm_record_structures import instructions


def _pattern(values):
    return re.compile(b'|'.join(re.escape(value) for value in sorted(values, key=len, reverse=True)))


def _encodings(value):
    """Numeric immediates for a wasm32 address, including nonminimal signed/unsigned LEBs."""
    prefix = bytearray()
    n = value
    while n >= 128:
        prefix.append((n & 127) | 128)
        n >>= 7
    yield bytes(prefix) + bytes([n])
    prefix.append(n | 128)
    while len(prefix) < 10:
        yield bytes(prefix) + b'\0'
        prefix.append(128)


def _guard(rows, at, address, count):
    if at < 7 or rows[at+1:at+3] != [(0x6a,), (0x28,2,0)]:
        return False
    index, limit, comparison, branch, used, shift, scale, base = rows[at-7:at+1]
    return (index[0] == 0x20 and index == used and branch == (0x04,)
            and (limit,comparison) in (((0x41,count-1),(0x4d,)), ((0x41,count),(0x49,)))
            and shift == (0x41,2) and scale == (0x74,) and base == (0x41,address))


def _source_reads(modules, binaries, address, count):
    # Allow for an unaligned overlapping eight-byte access just below the table.
    low, end = max(0,address-7), address+count*4
    packed = {x.to_bytes(4,'little') for x in range(low,end)}
    encodings = {b for x in range(low,end) for b in _encodings(x)}
    pattern = _pattern(packed | encodings)
    witnesses = []
    for sha, raw in binaries.items():
        # Global initializers and element offsets can materialize an address before any function runs.
        cursor = 8
        while cursor < len(raw):
            kind = raw[cursor]
            length, at = _u32(raw,cursor+1,len(raw))
            cursor = at+length
            if kind in (6,9) and pattern.search(raw,at,cursor):
                return None
        for i, body in modules[sha].items():
            start, size = body['offset'], body['bytes']
            if not pattern.search(raw,start,start+size):
                continue
            try:
                rows, _ = instructions(raw[start:start+size],state_constants=True,typed_locals=True,object_abi=True)
            except (ValueError, IndexError):
                return None
            sites = []
            for at, row in enumerate(rows):
                op = row[0]
                if 0x28 <= op <= 0x3e and low <= row[2] < end:
                    return None
                if op not in (0x41,0x42,0x43,0x44):
                    continue
                bits = row[1] & 0xffffffff
                if op in (0x42,0x44) and low <= (row[1] >> 32) & 0xffffffff < end:
                    return None
                if low <= bits < end:
                    if not _guard(rows,at,address,count):
                        return None
                    sites.append(at)
            if sites:
                witnesses.append(dict(segmentSha256=sha,functionIndex=i,sha256=body['sha256'],instructions=sites))
    # Independent bounded readers must agree about the base, element width and last valid index.
    return witnesses if len(witnesses) >= 2 else None


def numeric_registration_bytes(image, registration, type_count, type_table, definition_count):
    """Recognize accidental unaligned address spellings across IL2CPP integer registration fields."""
    @lru_cache(maxsize=1)
    def type_addresses():
        return sorted(set(image.words(type_table,type_count)))

    def scalar(position):
        count, table = image.word(registration+16), image.word(registration+20)
        if table and count <= 1_000_000 and table <= position < table+16*count:
            # Il2CppGenericMethodFunctionsDefinitions consists of four int32 indices.
            return True
        addresses = type_addresses()
        at = bisect_right(addresses,position)-1
        if at < 0:
            return False
        base = addresses[at]
        if not base or base % 4 or position-base >= 8:
            return False
        if position-base >= 4:
            return True  # Il2CppType attributes, kind and flags.
        return (image.word(base+4) >> 16 & 255 in (17,18)
                and image.word(base) < definition_count)  # Class/valuetype data is a definition index.
    return lambda offset: all(scalar(i) for i in range(offset,offset+4))


def closed_memory_stores(image, modules, binaries):
    """Return every possible store interval of a self-contained module.

    A file-backed initial image proves omitted bytes are zero only at instantiation.
    Disjoint bounded store intervals can coexist with a fixed table. Imported or
    exported memory and unparsed bodies still need independent effects proof.
    """
    init = image.initialization_evidence
    if not init or init['bindings'] or set(binaries) != {init['definitionSegmentSha256']}:
        return None
    sha, raw = next(iter(binaries.items()))
    contract = memory_contract(raw)
    if contract['imported'] or contract['exports']:
        return None

    from .wasm_code_sources import _scan_wasm
    from .wasm_memory_writes import body_writes
    types,imports={},{}
    _scan_wasm(raw,type_signatures=types,function_imports=imports)
    functions={i:body['typeSignature'] for i,body in modules[sha].items()}
    functions.update((i,entry['signature']) for i,entry in imports.items())
    bounds=contract['defined'][0]
    pages=(bounds['minimum'],bounds['maximum'] if bounds['maximum'] is not None else 65536)
    capacities=tuple(p*65536 for p in pages)
    spans=set()
    for body in modules[sha].values():
        start,size=body['offset'],body['bytes']
        try:
            for _,_,write in body_writes(raw[start:start+size],body['typeSignature'],functions,types,memory=capacities):
                if write.length.high:
                    spans.add(write.bounds)
        except (ValueError,IndexError):
            return None
    return spans


def initial_lookup(image, modules, binaries, address, count, scalar_bytes):
    """Describe only the initial values and original uses, independently of later writes."""
    if (not image.initialization_evidence or not 2 <= count <= MAX_ENTRIES or address < 8 or address%4
            or address+4*count > image.initial_zero_size):
        return None
    data, known = image._flat()
    end = address+4*count
    masks = [known[i:i+4] for i in range(address,end,4)]
    # Only a hole inside the initialized data area. Refuse all-BSS, partial words,
    # holes extending beyond the area and tables with no explicitly nonzero entry.
    if (end > len(data) or not any(data[address:end])
            or known.rfind(b'\1',max(0,address-4*count),address+1)<0
            or known.find(b'\1',end-1,min(len(data),end+4*count))<0
            or not all(len(mask)==4 and mask in (b'\0'*4,b'\1'*4) for mask in masks)):
        return None
    omitted = [i for i,mask in enumerate(masks) if not mask[0]]
    if not omitted or len(omitted)==count:
        return None
    footprint = _pattern({x.to_bytes(4,'little') for x in range(max(0,address-7),end)})
    # Check every alignment. An actual pointer in a packed structure also publishes the address.
    at = 0
    while match := footprint.search(data,at):
        if not scalar_bytes(match.start()):
            return None
        at = match.start()+1
    witnesses = _source_reads(modules,binaries,address,count)
    if witnesses:
        writes = []
        for (start,payload),(segment,index,offset) in zip(image.ranges,image.range_sources,strict=True):
            lo,hi = max(start,address),min(start+len(payload),end)
            if lo<hi:
                writes.append(dict(segmentSha256=segment,dataSegmentIndex=index,address=lo,
                                   length=hi-lo,sourceOffset=offset+lo-start,
                                   sha256=sha256(payload[lo-start:hi-start]).hexdigest()))
        definition = image.initialization_evidence['definitionSegmentSha256']
        return dict(words=image.words(address,count),source=dict(
            memoryDefinition=definition,
            loaderSha256=image.initialization_evidence['reviewedEvidence']['sha256'],
            zeroWordIndices=omitted, activeDataWrites=writes,
            completeAtDefinitionInstantiation=all(w['segmentSha256']==definition for w in writes),
            boundedReaders=witnesses))
    return None


def lookup(image, modules, binaries, address, count, scalar_bytes, *, stores=None):
    if not 2 <= count <= MAX_ENTRIES or address < 8 or address % 4:
        return None
    spans = closed_memory_stores(image, modules, binaries) if stores is None else stores()
    if spans is None or any(lo < address + 4*count and address < hi for lo, hi in spans):
        return None
    # Explicit bytes may span multiple active segments. DataImage applies
    # their precedence in instantiation order, including partial overwrites.
    try:
        return image.words(address,count,explicit_only=True)
    except ValueError:
        return initial_lookup(image, modules, binaries, address, count, scalar_bytes)
