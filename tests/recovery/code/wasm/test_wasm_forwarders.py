import pytest

from grea.recovery.code.wasm.wasm_forwarders import Dispatch, bound_analysis, recognize


def leb(value):
    out=[]
    while True:
        byte=value&127; value>>=7
        done=(value==0 and not byte&64) or (value==-1 and byte&64)
        out.append(byte if done else byte|128)
        if done:return bytes(out)


def c(value):return b'\x41'+leb(value)
def call(index):return b'\x10'+bytes([index])
P=c(100)+b'\x28\x02\x00\x28\x02\x5c\x28\x02\x00'
INIT=b'\0'+c(300)+b'\x2d\0\0\x45\x04\x40'+c(100)+call(9)+c(200)+call(9)+c(300)+c(1)+b'\x3a\0\0\x0b'
INVOKE=c(7)+c(200)+b'\x28\x02\0'+P+b'\x20\0\x20\1'+call(10)
VOID=INIT+P+b'\x04\x40'+INVOKE+b'\x0b\x0b'
OPTIONS=dict(provider_address=100,interface_address=200,metadata_addresses={100,200},initializers=[Dispatch('direct',9,1,False)],dispatches=[Dispatch('direct',10,2,False)])


def test_exact_dispatch_and_arguments():
    r=recognize(VOID,**OPTIONS)
    assert (r['slot'],r['argumentIndices'],r['shape'],r['fallback'])==(7,[0,1],'void-guard',None)


@pytest.mark.parametrize('body',[
    VOID.replace(b'\x20\0\x20\1',b'\x20\1\x20\0'),
    VOID.replace(call(10),call(11)),
    VOID.replace(c(200)+b'\x28',c(201)+b'\x28'),
    VOID[:-1]+c(4)+b'\x1a\x0b',
    VOID[:-2]+b'\x05'+c(0)+call(10)+b'\x0b\x0b',
    b'\x01\x01\x7f'+VOID[1:],
])
def test_different_argument_target_callback_or_side_effect_rejected(body):
    assert recognize(body,**OPTIONS) is None


def test_all_truncations_and_unsupported_bytes_remain_manual():
    for i in range(len(VOID)):
        assert recognize(VOID[:i],**OPTIONS) is None
    assert recognize(b'\0'+b'\xff'*4096,**OPTIONS) is None
    assert recognize(b'\0\x41\x80',**OPTIONS) is None


def test_numeric_return_is_not_inferred_from_name():
    code=INIT+P+b'\x04\x40'+INVOKE+b'\x21\0\x05'+c(0)+b'\x21\0\x0b\x20\0\x0f\x0b'
    options=dict(OPTIONS,dispatches=[Dispatch('direct',10,2,True)])
    assert recognize(code,**options)['fallback']==[(65,0)]
    assert recognize(code.replace(c(0)+b'\x21',c(1)+b'\x21'),**options) is None


def test_literal_fallback_keeps_raw_metadata_load():
    code=INIT+P+b'\x45\x04\x40'+c(200)+b'\x28\x02\0\x0f\x0b'+INVOKE+b'\x0f\x0b'
    options=dict(OPTIONS,dispatches=[Dispatch('direct',10,2,True)])
    assert recognize(code,**options)['fallback']==[(65,200),(40,2,0)]
    assert recognize(code.replace(c(200)+b'\x28',c(201)+b'\x28',1),**options) is None


def test_indirect_call_requires_exact_type_and_table():
    code=VOID.replace(call(10),c(123)+b'\x11\x06\0')
    options=dict(OPTIONS,dispatches=[Dispatch('indirect',123,2,False,6)])
    assert recognize(code,**options)['dispatch']['kind']=='indirect'
    assert recognize(code.replace(b'\x11\x06\0',b'\x11\x07\0'),**options) is None
    assert recognize(code.replace(b'\x11\x06\0',b'\x11\x06\1'),**options) is None


def binding():
    return dict(moduleSha256='a'*64,providerAddress=100,interfaceAddress=200,metadataAddresses=[100,200],
        initializers=[dict(kind='direct',index=9,parameters=1,returns=False,typeIndex=0)],
        dispatches=[dict(kind='direct',index=10,parameters=2,returns=False,typeIndex=0)])


def test_bound_batch_preserves_unsupported_methods():
    result=bound_analysis(binding(),'a'*64,{1:VOID,2:b'\0\x0b'})
    assert result[1]['slot']==7 and result[2] is None


@pytest.mark.parametrize('key,value',[
    ('moduleSha256','b'*64),('providerAddress',True),('interfaceAddress',-1),
    ('metadataAddresses',[100,100]),('dispatches',[]),('initializers',[{}]),
])
def test_bad_bindings_rejected(key,value):
    b=binding();b[key]=value
    with pytest.raises(ValueError):bound_analysis(b,'a'*64,{1:VOID})


def test_initializer_side_effects_and_extra_contract_keys_rejected():
    b=binding();b['initializers'][0]['returns']=True
    with pytest.raises(ValueError):bound_analysis(b,'a'*64,{1:VOID})
    b=binding();b['automaticProof']=True
    with pytest.raises(ValueError):bound_analysis(b,'a'*64,{1:VOID})
