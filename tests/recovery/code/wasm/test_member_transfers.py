import pytest

from grea.recovery.code.wasm.wasm_frame_zero import disjoint_copy_delegate, proves_member_copy
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_value_abi import member_copy_call
from recovery.code.wasm.test_erased_receiver import run_managed


def test_copy_requires_independent_object_bases_and_preserves_every_byte():
    copy=bytes.fromhex('00 20002001280200360200 20000b')
    assert proves_member_copy(copy,24,8,4)
    assert proves_member_copy(copy,8,8,4)
    for code in (copy.replace(bytes.fromhex('20012802'),bytes.fromhex('20002802')),
                 copy.replace(bytes.fromhex('360200'),bytes.fromhex('360201')),
                 copy[:-3]+bytes.fromhex('200141003a0000 20000b'),
                 copy[:1]+bytes.fromhex('20002001460440 00 0b')+copy[1:]):
        assert not proves_member_copy(code,24,8,4)
    assert not proves_member_copy(copy,24,8,8)


@pytest.mark.parametrize("checked_bases", [(0,), (1,), (0, 1)])
def test_copy_checks_both_unsigned_intervals_for_each_independent_base(checked_bases):
    copy = bytes.fromhex('20002001280200360200')
    shifted_read = bytes.fromhex('20002001280201360200')
    shifted_store = bytes.fromhex('20002001280200360201')

    def helper(good_arm, other_arm):
        for local in reversed(checked_bases):
            # local.get; i32.const 64; i32.lt_u; if; ...; else; ...; end
            branch = bytes.fromhex(f'20 {local:02x} 41c000 49 0440')
            good_arm = branch + good_arm + b'\x05' + other_arm + b'\x0b'
        return b'\x00' + good_arm + bytes.fromhex('20000b')

    assert proves_member_copy(helper(copy, copy), 0, 0, 4)
    assert not proves_member_copy(helper(shifted_read, copy), 0, 0, 4)
    assert not proves_member_copy(helper(copy, shifted_store), 0, 0, 4)


def test_overlap_dispatch_requires_the_original_equal_exit_and_disjoint_forwarder():
    code=bytes.fromhex('01017f 0240 20002001460d00 200020026a2103 200120036b410020024101746b4d '
                       '0440 20002001200210070f 0b 00 0b 20000f0b')
    assert disjoint_copy_delegate(code)==7
    for altered in (code.replace(b'\x4d',b'\x49'),code.replace(b'\x46',b'\x47'),
                    code.replace(bytes.fromhex('20021007'),bytes.fromhex('20011007')),
                    code.replace(bytes.fromhex('20000f0b'),bytes.fromhex('20010f0b'))):
        assert disjoint_copy_delegate(altered) is None


def test_whole_struct_accessors_require_the_correct_direction_size_and_abi():
    get=bytes.fromhex('00 2000200141286a 4120 1007 1a0b')
    put=bytes.fromhex('00 200041286a2001 4120 412a110400 1a0f0b')
    assert member_copy_call(get,40,32,write=False)==('direct',7,0)
    assert member_copy_call(put,40,32,write=True)==('indirect',42,4)
    assert member_copy_call(put,40,32,write=False) is None
    assert member_copy_call(get,40,28,write=False) is None
    assert member_copy_call(get[:-1]+bytes.fromhex('10090b'),40,32,write=False) is None


def test_recovered_assignment_preserves_managed_references_and_self_copies(tmp_path):
    void=dict(type='void',storage='void',identity='void')
    host=dict(name='dst',type='Host',storage='reference',identity='18:4',typeDefinitionIndex=4)
    record=dict(name='value',type='Record',storage='struct',identity='17:5',typeDefinitionIndex=5)
    setter=dict(target='Stored',metadataMethodIndex=17,valueTypeIndex=5)
    getter=dict(target='Read',metadataMethodIndex=16,valueTypeIndex=5)
    def transfer(key,dt,dst,st,src,size):
        if key!=('direct',7,0) or (dt,dst,size)!=(4,8,12):
            return None
        if (st,src)==(4,24):
            return dict(destination=setter,source=getter,bytes=size)
        if (st,src)==(5,None):
            return dict(destination=setter,source=dict(byValueParameter=True),bytes=size)
    def recover(args, code, method=35):
        return lower(bytes.fromhex(code),{},args,void,static=True,object_abi=True,source_method=method,member_transfer=transfer)
    both='00 200041086a 200141186a 410c10071a0b'
    arg='00 200041086a 2001 410c10071a0b'
    copy=recover([host,dict(host,name='src')],both)
    install=recover([host,record],arg)
    assert set(copy['dependenciesNotClaimedRestored'])=={16,17}
    assert set(install['dependenciesNotClaimedRestored'])=={17}
    for changed in (both.replace('4118','4114'),both.replace('410c','4108')):
        with pytest.raises(ValueError):
            recover([host,dict(host,name='src')],changed)
    with pytest.raises(ValueError):
        recover([host,dict(host,name='src')],both,method=17)
    program='''struct Record { public object Tag; public int Low; public int High; }
        class Host {
            public Record Stored {get;set;}
            public Record Read => Stored;
            static void Copy(Host dst, Host src) { COPY }
            static void Install(Host dst, Record value) { INSTALL }
            public static int Main() {
                var src=new Host(); var dst=new Host(); var tag=new object();
                var value=new Record { Tag=tag, Low=-19, High=82 };
                Install(src,value); Copy(dst,src); Copy(dst,dst); value.Low=1;
                return ReferenceEquals(dst.Stored.Tag,tag) && dst.Stored.Low==-19 && dst.Stored.High==82 ? 0:1;
            }
        }'''
    run_managed(tmp_path,program.replace('COPY',copy['source']).replace('INSTALL',install['source']))
