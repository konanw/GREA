import pytest
from grea.recovery.code.wasm.wasm_lookup_tables import LOOKUP_TABLE, literal_selects, rewrite
from grea.recovery.code.wasm.wasm_state_ir import local_webs, lower

INT = dict(identity='int', storage='int', type='int')
P = dict(INT, name='p')
STRING = dict(identity='string', storage='reference', type='string')
LOAD = [(0x20, 0), (0x41, 2), (0x74,), (0x41, 2000), (0x6A,), (0x28, 2, 0)]


def test_bounded_indexed_load_becomes_a_table_read():
    tables = []
    out = rewrite([(0x20, 0), (0x41, 3), (0x4D,), (0x04, LOAD + [(0x21, 1)], [])], tables, local_webs)
    assert out[3] == (0x04, [(0x20, 0), (LOOKUP_TABLE, 0), (0x21, 1)], [])
    assert tables == [dict(address=2000, count=4, dereferenced=False)]
    tables = []
    rewrite([(0x20, 0), (0x41, 3), (0x49,), (0x04, LOAD + [(0x21, 1)], [])], tables, local_webs)
    assert tables[0]['count'] == 3


def test_unbounded_or_differently_indexed_loads_are_left_alone():
    for nodes in (
            [(0x20, 0), (0x41, 3), (0x4B,), (0x04, LOAD + [(0x21, 1)], [])],            # signed test does not bound the index
            [(0x20, 5), (0x41, 3), (0x4D,), (0x04, LOAD + [(0x21, 1)], [])],            # another local was tested
            [(0x20, 0), (0x41, 3), (0x4D,), (0x04, [(0x41, 9), (0x21, 0)] + LOAD + [(0x21, 1)], [])],  # index may have changed
            [(0x20, 0), (0x41, 3), (0x4D,), (0x04, [], LOAD + [(0x21, 1)])],            # the load is on the unbounded arm
            [(0x20, 0), (0x41, 300), (0x4D,), (0x04, LOAD + [(0x21, 1)], [])]):         # more entries than a switch table
        tables = []
        assert rewrite(nodes, tables, local_webs) == nodes and tables == []


def test_a_single_dereference_of_the_selected_pointer_moves_into_both_arms():
    tables = []
    nodes = [(0x20, 0), (0x41, 3), (0x4D,), (0x04, LOAD + [(0x21, 1)], [(0x41, 5000), (0x21, 1)]), (0x20, 1), (0x28, 2, 0), (0x21, 2)]
    out = rewrite(nodes, tables, local_webs)
    assert tables[0]['dereferenced'] is True
    assert out[3] == (0x04, [(0x20, 0), (LOOKUP_TABLE, 0), (0x21, 1)], [(0x41, 5000), (0x28, 2, 0), (0x21, 1)])
    assert out[4:] == [(0x20, 1), (0x21, 2)]
    # The pointer itself is read again later: it stays a table of integers.
    # (Decoded instructions are distinct objects; build the second read so it is one too.)
    tables = []
    out = rewrite(nodes + [tuple([0x20, 1]), (0x21, 3)], tables, local_webs)
    assert tables[0]['dereferenced'] is False and out[5] == (0x28, 2, 0)


def test_reassigned_out_of_range_index_joins_static_field_with_literal_table():
    # Both arms replace the index with an address. The out-of-range arm
    # leaves the enclosing block before the in-range arm reads the index.
    default = [(0x41, 3200), (0x28, 2, 0), (0x28, 2, 92), (0x21, 0), (0x0c, 1)]
    guard = [(0x20, 0), (0x41, 3), (0x4f,)]
    use = [tuple([0x20, 0]), (0x28, 2, 0)]

    def project(guard, default, tail):
        nodes = [(0x02, [*guard, (0x04, default[:], []), *LOAD, tuple([0x21, 0])], []), *use, *tail]
        tables = []
        result = rewrite(nodes, tables, local_webs, {3000, 3004, 3008}, type_info_slots={3200})
        return result, tables

    result, tables = project(guard, default, [])
    assert tables == [dict(address=2000, count=3, dereferenced=True, entryLiterals={3000, 3004, 3008})]
    assert result == [(0x02, [*guard, (0x04, [*default[:3], use[-1], *default[3:]], []),
                              (0x20, 0), (LOOKUP_TABLE, 0), (0x21, 0)], []), use[0]]

    for modified, tail in (
            ([(0x41, 3216), *default[1:]], []),
            ([*default[:4], (0x10, 8), default[4]], []),
            ([*default[:4], (0x0c, 0)], []),
            (default, [(0x1a,), tuple([0x20, 0]), (0x1a,)])):
        result, tables = project(guard, modified, tail)
        assert result[2] == use[-1]
        assert not any(table['dereferenced'] for table in tables)
    assert not project([*guard[:2], (0x4e,)], default, [])[1]


def test_literal_table_with_static_default_uses_registered_field_and_initialized_entries():
    # Guard initializes two literal slots and the default's type-info slot.
    init = '41e4002d000045044041b817100941bc171009418019100941e40041013a00000b'
    branch = '0240200041024f044041801928020028025c21000c010b'
    code = bytes.fromhex('00' + init + branch + '200041027441d00f6a28020021000b20002802000f0b')
    usages = {
        3000: dict(kind='string-literal', text='a'),
        3004: dict(kind='string-literal', text='b'),
        3200: dict(kind='type-info', type=dict(typeDefinitionIndex=7, name='Example.Catalog')),
    }
    default = dict(STRING, target='Fallback', declaringTypeIndex=7, metadataFieldIndex=2)
    options = dict(static=True, object_abi=True, initializer=dict(kind='direct',index=9,typeIndex=0),
                   resolve_usage=usages.__getitem__, static_words=lambda at,n: [3000,3004],
                   static_fields={7:dict(type='Example.Catalog', fields={0:default})})
    result = lower(code, {}, [P], STRING, **options)
    assert 'Example.Catalog.@Fallback' in result['source']
    assert 'new string[] { "a", "b" }' in result['source']
    for changed in (dict(static_fields={}), dict(static_words=lambda at,n: [3000,3200]),
                    dict(static_words=lambda at,n: None)):
        with pytest.raises(ValueError):
            lower(code, {}, [P], STRING, **(options | changed))
    # The second entry appears in a later guard, outside the dominating prelude.
    late_init = '41e8002d000045044041bc17100941e80041013a00000b'
    late = bytes.fromhex('00' + init.replace('41bc171009', '') + branch
                         + '200041027441d00f6a28020021000b20002802000f' + late_init + '0b')
    with pytest.raises(ValueError, match='lookup table entry is not an initialized string literal'):
        lower(late, {}, [P], STRING, **options)


def body(default, tail):
    # local 1 = p <=u 2 ? load32(2000 + (p << 2)) : default;  <tail>
    return bytes.fromhex('01017f' + '200041024d0440' + '2000410274' + '41d00f' + '6a280200' + '2101' + '05' + default + '2101' + '0b' + tail + '0b')


def test_integer_table_lowers_to_an_indexed_constant_array():
    words = lambda address, count: [10, 0xFFFFFFFF, 30] if (address, count) == (2000, 3) else None
    r = lower(body('417f', '2001'), {}, [P], INT, static=True, object_abi=True, static_words=words)
    assert '(new int[] { 10, -1, 30 })[unchecked((int)(@' in r['source'] and '<= unchecked((uint)' in r['source']
    proof, = [e for e in r['stateIR']['operations'] if e['kind'] == 'lookup-table']
    assert (proof['address'], proof['entries'], proof['elements']) == (2000, 3, 'i32') and len(proof['sha256']) == 64
    with pytest.raises(ValueError, match='lookup table lies outside the initial static data'):
        lower(body('417f', '2001'), {}, [P], INT, static=True, object_abi=True, static_words=lambda address, count: None)


def test_out_of_line_switch_only_uses_bounds_common_to_all_exits():
    # The taken branch exits two blocks and jumps straight to the table.
    # The other arm returns without reading it.
    check=[(0x20,0),(0x41,3),(0x49,),(0x0d,1)]
    def candidate(inner, tail):
        block=(0x02,[(0x02,inner,[]),*tail],[])
        tables=[]
        result=rewrite([block,*LOAD],tables,local_webs)
        return result,tables
    rows,tables=candidate(check,[(0x0f,)])
    assert rows[1:]==[(0x20,0),(LOOKUP_TABLE,0)]
    assert tables==[dict(address=2000,count=3,dereferenced=False,boundSource='block-exits')]
    # A second exit with bound 5 widens the span. An unchecked exit, a new
    # assignment after the check, a signed comparison, or a loop invalidates it.
    assert candidate(check,[(0x20,0),(0x41,5),(0x49,),(0x0d,0),(0x0f,)])[1][0]['count']==5
    assert not candidate(check,[])[1]
    assert not candidate(check[:-2]+[(0x48,),(0x0d,1)],[(0x0f,)])[1]
    assert not candidate(check[:-1]+[(0x04,[(0x41,7),(0x21,0),(0x0c,2)],[])],[(0x0f,)])[1]
    assert not candidate([(0x03,check,[])],[(0x0f,)])[1]


def test_guarded_fallthrough_table_requires_an_unsigned_bound_and_no_reentry():
    test = [(0x20, 0), (0x41, 3)]
    for comparison, size in [(0x4F, 3), (0x4B, 4)]:
        for guard in [(0x0D, 0), (0x04, [(0x41, 1), (0x0F,)], [])]:
            records = []
            prefix = test + [(comparison,), guard]
            assert rewrite(prefix + LOAD, records, local_webs) == prefix + [(0x20, 0), (LOOKUP_TABLE, 0)]
            assert records == [dict(address=2000, count=size, dereferenced=False)]
    for guard in [(0x04, [], []), (0x04, [(0x0D, 0), (0x0F,)], []), (0x04, [(0x0F,)], [(0x21, 0)])]:
        nodes = test + [(0x4F,), guard] + LOAD
        assert rewrite(nodes, [], local_webs) == nodes
    nodes = test + [(0x4F,), (0x0D, 0), (0x41, 40), (0x21, 0)] + LOAD
    assert rewrite(nodes, [], local_webs) == nodes


def test_bounded_table_read_can_follow_other_operands():
    # Evaluate 7 + TABLE[p] only on the bounded arm. The table load doesn't
    # consume the 7, which is already on the WASM operand stack.
    code = bytes.fromhex('00200041024904404107200041027441d00f6a2802006a0f0b41000b')
    opts = dict(static=True, object_abi=True)
    result = lower(code, {}, [P], INT, **opts, static_words=lambda at,n: [10,20] if (at,n)==(2000,2) else None)
    assert 'new int[] { 10, 20 }' in result['source']
    assert 'unchecked((int)(7)) +' in result['source']
    with pytest.raises(ValueError, match='lookup table lies outside the initial static data'):
        lower(code, {}, [P], INT, **opts, static_words=lambda at,n: None)


def test_scaled_index_float_table_preserves_raw_bits():
    # If p >=u 2 return 0. Otherwise overwrite p with p << 2 and load f32.
    code = bytes.fromhex('00200041024f044043000000000f0b20004102742100200041d00f6a2a02000b')
    floating = dict(identity='float',storage='float',type='float')
    result = lower(code, {}, [P], floating, static=True, object_abi=True,
                   static_words=lambda at,n: [0x80000000,0x7FC00001] if (at,n)==(2000,2) else None)
    assert 'System.BitConverter.Int32BitsToSingle((new int[] { -2147483648, 2143289345 })' in result['source']
    assert ' >> 2)' in result['source']
    proof, = [e for e in result['stateIR']['operations'] if e['kind']=='lookup-table']
    assert proof['elements'] == 'f32'


def test_nested_table_read_requires_the_original_bound_to_reach_the_load():
    load = [(0x41,7), *LOAD, (0x6a,)]
    check = [(0x20,0),(0x41,3),(0x4b,)]
    guard = check + [(0x0d,0)]
    tables = []
    assert rewrite(guard+load, tables, local_webs) == guard+[(0x41,7),(0x20,0),(LOOKUP_TABLE,0),(0x6a,)]
    assert tables[0]['count'] == 4
    for prefix in (
            check + [(0x04,[(0x0c,0)],[])],  # br 0 only exits the if
            check[:-1] + [(0x4a,), (0x0d,0)],  # signed guard accepts negative indexes
            check + [(0x0d,0), (0x02,[(0x41,9),(0x21,0)],[])],
            check + [(0x0d,0), (0x03,[(0x41,9),(0x21,0)],[])],
            check + [(0x0d,0), (0x03,[(0x120,)],[])],
            check + [(0x0d,0), (0x41,9),(0x21,0)]):
        tables = []
        rewrite(prefix+load, tables, local_webs)
        assert not tables


def test_unsigned_guard_with_nested_exits_proves_the_following_table_index():
    check = [(0x20, 0), (0x41, 3), (0x4f,)]
    # The nested branch exits the outer block. The remaining out-of-range
    # path returns, so only the false arm reaches the table.
    bad_index = [(0x20, 1), (0x0d, 1), (0x41, -1), (0x0f,)]
    nodes = [(0x02, [*check, (0x04, bad_index, []), *LOAD, (0x0f,)], [])]
    tables = []
    result = rewrite(nodes, tables, local_webs)
    assert result[0][1][-3:] == [(0x20, 0), (LOOKUP_TABLE, 0), (0x0f,)]
    assert (tables[0]['address'], tables[0]['count']) == (2000, 3)


@pytest.mark.parametrize('bad_index', [
    [(0x20, 1), (0x0d, 0), (0x41, -1), (0x0f,)],
    [(0x20, 1), (0x04, [(0x0c, 1)], []), (0x41, -1), (0x0f,)],
    [(0x02, [(0x0c, 0)], [])],
    [(0x03, [(0x0c, 0)], []), (0x41, -1), (0x0f,)],
])
def test_out_of_range_paths_that_can_reach_the_load_supply_no_bound(bad_index):
    check = [(0x20, 0), (0x41, 3), (0x4f,)]
    nodes = [(0x02, [*check, (0x04, bad_index, []), *LOAD], [])]
    tables = []
    assert rewrite(nodes, tables, local_webs) == nodes
    assert not tables


@pytest.mark.parametrize('refusal', [None, 'unknown-slot', 'unknown-call', 'extra-use'])
def test_bounded_literal_table_joins_selected_default_only_when_all_pointer_uses_are_reads(refusal):
    slots = {3000, 3004} if refusal != 'unknown-slot' else {3000}
    read, select, assign = (0x28, 2, 0), (0x1b,), (0x21, 1)
    predicate = [(0x20, 0), (0x10, 7)]
    default = [(0x41, 3000), (0x41, 3004), *predicate, select, tuple([0x21, 1])]
    rows = [(0x20, 0), (0x41, 2), (0x49,), (0x04, [*LOAD, assign], default),
            (0x20, 1), read]
    if refusal == 'extra-use':
        rows += [tuple([0x20, 1]), (0x1a,)]
    signature = None if refusal == 'unknown-call' else lambda _: dict(params=[127], results=[127])
    tables = []
    result = rewrite(rows, tables, local_webs, slots, call_signature=signature)
    assert tables[0]['dereferenced'] is (refusal is None)
    if refusal is None:
        assert result[3][2] == [default[0], read, default[1], read, *predicate, select, assign]
        assert result[4:] == [(0x20, 1)]
    else:
        assert result[3][2] == default
        assert result[5] == read


def test_adjacent_table_dereference_requires_initialized_metadata_slots():
    init = '41e4002d000045044041b817100941bc17100941e40041013a00000b'
    code = bytes.fromhex('00'+ init +'2000410249044041071a200041027441d00f6a2802002802000f0b41000b')
    options = dict(static=True, object_abi=True, initializer=dict(kind='direct',index=9,typeIndex=0),
                   static_words=lambda at,n: [3000,3004] if (at,n)==(2000,2) else None)
    result = lower(code, {}, [P], STRING, **options,
                   resolve_usage=lambda at: dict(kind='string-literal',text={3000:'a',3004:'b'}[at]))
    assert 'new string[] { "a", "b" }' in result['source']
    with pytest.raises(ValueError, match='lookup table entry is not an initialized string literal'):
        lower(code, {}, [P], STRING, **dict(options,static_words=lambda at,n: [3000,3100]),
              resolve_usage=lambda at: dict(kind='string-literal',text='a'))


def test_selected_literal_dereference_proves_all_arms_including_nested_selects():
    read = (0x28, 2, 0)
    arms = [(0x41, 3000), (0x41, 3004), (0x41, 3008)]
    cond = [(0x20, 0), (0x41, 2), (0x46,), (0x1B,), (0x20, 0), (0x1B,)]
    slots = {3000, 3004, 3008}
    assert literal_selects(arms+cond+[read], slots) == [a for r in arms for a in (r,read)]+cond
    for rows, known in [(arms+cond+[read], slots-{3004}), (arms+cond+[(0x28,2,4)], slots),
                        (arms+[(0x10,1)]+cond[3:]+[read], slots)]:
        assert literal_selects(rows, known) == rows
    guard = '41e4002d000045044041b817100941bc17100941c017100941e40041013a00000b'
    body = bytes.fromhex('00'+guard+'41b81741bc1741c01720004102461b20001b2802000f0b')
    res = lower(body, {}, [P], STRING, static=True, object_abi=True, initializer=dict(kind='direct',index=9,typeIndex=0),
                resolve_usage=lambda at:dict(kind='string-literal',text={3000:'a',3004:'b',3008:'c'}[at]))
    assert all(('"'+v+'"') in res['source'] for v in 'abc') and res['source'].count(' ? ')==2


def test_literal_select_preserves_nested_field_loads_and_rejects_unproved_arms():
    read = (0x28, 2, 0)
    arms = [(0x41, 128), (0x41, 144)]
    predicate = [(0x20, 0), (0x28, 2, 16), (0x2D, 0, 8), (0x41, 3), (0x46,), (0x1B,)]
    body = arms + predicate + [read]
    assert literal_selects(body, {128, 144}) == [arms[0], read, arms[1], read, *predicate]
    assert literal_selects(body, {128}) == body
    changed = arms + [(0x20, 0), (0x10, 9), *predicate[3:], read]
    assert literal_selects(changed, {128, 144}) == changed


def test_string_table_needs_initialized_literals():
    literals = {3000: 'ch', 3004: 'en', 3008: 'ja', 3012: 'other'}
    usage = lambda address: dict(kind='string-literal', text=literals[address]) if address in literals else (_ for _ in ()).throw(ValueError('not a usage'))
    guard = lambda slots: '41e4002d00004504 40'.replace(' ', '') + ''.join('41' + leb + '1009' for leb in slots) + '41e40041013a00000b'
    slots = dict(a='b817', b='bc17', c='c017', d='c417')            # 3000, 3004, 3008, 3012
    code = lambda initialized: bytes.fromhex('01017f' + guard([slots[k] for k in initialized]) + '200041024d0440' + '2000410274' + '41d00f' + '6a280200' + '2101' + '05' + '41c417' + '2101' + '0b' + '2001280200' + '0b')
    options = dict(static=True, object_abi=True, initializer=dict(kind='direct', index=9, typeIndex=0), resolve_usage=usage,
                   static_words=lambda address, count: [3000, 3004, 3008])
    r = lower(code('abcd'), {}, [P], STRING, **options)
    assert '(new string[] { "ch", "en", "ja" })[unchecked((int)(@' in r['source'] and '"other"' in r['source']
    assert [e['elements'] for e in r['stateIR']['operations'] if e['kind'] == 'lookup-table'] == ['string-literal']
    with pytest.raises(ValueError, match='lookup table entry is not an initialized string literal'):
        lower(code('abd'), {}, [P], STRING, **options)                # one entry is never initialized by the guard
    with pytest.raises(ValueError, match='lookup table entry is not an initialized string literal'):
        lower(code('abcd'), {}, [P], STRING, **dict(options, static_words=lambda address, count: [3000, 3004, 4000]))


def test_literal_address_joins_require_only_initialized_writes_and_direct_reads():
    from grea.recovery.code.wasm.wasm_state_ir import local_webs
    read = (0x28,2,0)
    def body(other=3008, extra=(), no_assignment=False):
        yes = [(0x41,3000),(0x41,3004),(0x20,1),(0x1b,),(0x21,2)]
        no = [(0x41,other),tuple([0x21,2])] if not no_assignment else []
        return [(0x20,0),(0x04,yes,no),tuple([0x20,2]),read,(0x1a,),tuple([0x20,2]),*extra,read]
    slots = {3000,3004,3008}
    src = body()
    out = literal_selects(src,slots,local_webs)
    assert out[1][1] == [(0x41,3000),read,(0x41,3004),read,(0x20,1),(0x1b,),(0x21,2)]
    assert out[1][2]==[(0x41,3008),read,(0x21,2)] and out[2:]==[(0x20,2),(0x1a,),(0x20,2)]
    for original in (body(other=999),body(no_assignment=True),body(extra=[(0x41,4),(0x6a,)])):
        assert literal_selects(original,slots,local_webs)==original


@pytest.mark.parametrize('call', [(0x10, 3), (0x11, 3, 0)])
def test_literal_selection_can_use_a_call_result_without_moving_the_call(call):
    read = (0x28, 2, 0)
    arms = [(0x41, 128), (0x41, 144)]
    operands = [(0x20, 0)] if call[0] == 0x10 else [(0x20, 0), (0x41, 23)]
    predicate = [*operands, call, (0x2d, 0, 8), (0x1b,)]
    rows = [*arms, *predicate, read]
    sig = lambda row: dict(params=[0x7f], results=[0x7f]) if row == call else None
    expected = [arms[0], read, arms[1], read, *predicate]
    assert literal_selects(rows, {128, 144}, call_signature=sig) == expected
    assert literal_selects(rows, {128}, call_signature=sig) == rows
    assert literal_selects(rows, {128, 144}, call_signature=lambda _: None) == rows
    assert literal_selects(rows, {128, 144},
                           call_signature=lambda _: dict(params=[0x7f], results=[0x7f]*2)) == rows


def test_selected_table_bases_require_the_same_bounded_index_and_literal_only_uses():
    read = (0x28, 2, 0)
    select = LOAD[:3] + [(0x41, 2000), (0x41, 3000), (0x20, 1), (0x1b,), (0x6a,), read]
    tail = [(0x20, 2), read]

    def selected(*, comparison=0x4d, extra=(), default=5000):
        tables = []
        nodes = [(0x20, 0), (0x41, 3), (comparison,),
                 (0x04, select+[tuple([0x21, 2])], [(0x41, default), tuple([0x21, 2])]), *extra, *tail]
        return rewrite(nodes, tables, local_webs, {5000}), tables

    output, tables = selected()
    assert output[3] == (0x04, [(0x20, 0), (0x20, 1), (LOOKUP_TABLE, 0), (0x21, 2)],
                         [(0x41, 5000), read, (0x21, 2)])
    assert output[-1] == (0x20, 2)
    assert tables == [dict(address=2000, alternateAddress=3000, count=4, dereferenced=True, scaledIndex=False)]
    assert selected(comparison=0x4c)[1] == []
    assert not selected(default=5001)[1][0]['dereferenced']
    assert not selected(extra=(tuple([0x20, 2]), (0x1a,)))[1][0]['dereferenced']


def test_selected_table_reads_validate_both_initialized_spans():
    from recovery.code.wasm.test_enumerator_loops import encode

    selector = dict(identity='bool', storage='bool', type='bool', name='second')
    nodes = [(0x20, 0), (0x41, 2), (0x49,), (0x04,),
             *LOAD[:3], (0x41, 2000), (0x41, 3000), (0x20, 1),
             (0x1b,), (0x6a,), (0x28, 2, 0), (0x0f,), (0x0b,), (0x41, 0), (0x0b,)]
    code = encode(nodes, 0)
    data = {2000: [11, 22], 3000: [33, 44]}
    options = dict(static=True, object_abi=True, static_words=lambda at, n: data.get(at) if n == 2 else None)
    result = lower(code, {}, [P, selector], INT, **options)
    assert '(@second) ? (new int[] { 11, 22 })' in result['source']
    assert ': (new int[] { 33, 44 })' in result['source']
    proof, = [e for e in result['stateIR']['operations'] if e['kind'] == 'lookup-table']
    assert proof['address'] == 2000 and proof['alternate']['address'] == 3000
    del data[3000]
    with pytest.raises(ValueError, match='lookup table lies outside the initial static data'):
        lower(code, {}, [P, selector], INT, **options)


def test_merged_literal_addresses_require_all_reaching_values_and_load_only_uses():
    from grea.recovery.code.wasm.wasm_metadata_guards import merge_literal_loads
    def code(extra):
        rows=[(32,0),(4,),(65,80),(33,1),(5,),(65,88),(33,1),(11,),*extra,(32,1),(40,2,0),(11,)]
        return [tuple(list(row)) for row in rows]
    init=[dict(address=a,usage=dict(kind='string-literal')) for a in (80,88)]
    original=code([])
    out=merge_literal_loads(original,init)
    assert out.count((40,2,0))==2 and out[-2:]==[(32,1),(11,)]
    assert merge_literal_loads(original,init[:1])==original
    another=code([(32,1),(26,)])
    assert merge_literal_loads(another,init)==another


def test_standalone_class_guards_keep_order_and_require_a_guard_before_discarding_storage():
    from grea.recovery.code.wasm.wasm_metadata_guards import standalone_class_initializers
    types=[dict(typeKind=18,typeDefinitionIndex=ti,name='Test.T'+str(ti)) for ti in (3,4)]
    initialized=[dict(address=a,usage=dict(kind='type-info',type=t)) for a,t in zip((32,40),types)]
    helper={('direct',9,0):dict(allowedTypes=[3,4])}
    def guard(a):return [(0x41,a),(0x28,2,0),(0x10,9)]
    def discard(a):return [(0x41,a),(0x28,2,0),(0x28,2,92),(0x1a,)]
    assert standalone_class_initializers(guard(32)+guard(40)+discard(40),initialized,helper)==types
    for rows in (discard(32)+guard(32),guard(32)+discard(40),guard(32)+[(0x10,10)],guard(36)):
        assert not standalone_class_initializers(rows,initialized,helper)
