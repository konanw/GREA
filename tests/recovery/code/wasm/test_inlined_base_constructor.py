import struct
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.wasm_inlined_base_constructor import bound_stores, discard_inlined_base, lift


BASE = bytes.fromhex('00200020013602082000200236020c0b')
GUARD = bytes.fromhex('41102d000045044041201001411041013a00000b')
HANDLE = bytes.fromhex('41202802001a')


def collapse(code, *, allow_initializers=True, initialized=True):
    def usage(address):
        return dict(kind='generic-method' if initialized else 'method-definition',metadataMethodIndex=3)

    def bind(original):
        assert original['metadataMethodIndex'] == 3
        return dict(metadataMethodIndex=3), bound_stores(BASE,2)

    return discard_inlined_base(code,initializer=dict(kind='direct',index=1),
                                usage=usage,alias=None,bind=bind,allow_initializers=allow_initializers,
                                owned_fields={16:dict(storage='int',type='int',target='Count')})


def test_exact_generic_base_keeps_owned_initializers_and_suffix():
    initializer = bytes.fromhex('20004107360210')
    suffix = bytes.fromhex('200020023602140b')
    reduced, binding, fields = collapse(b'\0'+GUARD+initializer+HANDLE+BASE[1:-1]+suffix)
    assert reduced == b'\0'+GUARD+suffix
    assert binding['metadataMethodIndex'] == 3
    assert fields['fieldInitializers'] == [dict(name='Count',expression='unchecked((int)0x00000007u)')]
    assert collapse(b'\0'+GUARD+HANDLE+BASE[1:])[0] is None


@pytest.mark.parametrize('code,options',[
    (b'\0'+HANDLE+BASE[1:], {}),
    (b'\0'+GUARD+HANDLE+BASE[1:], dict(initialized=False)),
    (b'\0'+HANDLE+BASE[1:-1]+GUARD+b'\x0b', {}),
    (b'\0'+GUARD+HANDLE+BASE[1:].replace(b'\x36\x02\x0c',b'\x36\x02\x10'), {}),
    (b'\0'+GUARD+HANDLE+BASE[1:].replace(b'\x20\x01',b'\x20\x02'), {}),
    (b'\0'+GUARD+bytes.fromhex('20004107360210')+HANDLE+BASE[1:], dict(allow_initializers=False)),
    (b'\0'+GUARD+bytes.fromhex('1002')+HANDLE+BASE[1:], {}),
])
def test_mismatched_base_or_effectful_prefix_stays_unrecovered(code,options):
    with pytest.raises(ValueError):
        collapse(code,**options)


@pytest.mark.parametrize('body',[
    bytes.fromhex('00200020033602080b'),  # hidden MethodInfo
    bytes.fromhex('00200120013602080b'),  # foreign receiver
    bytes.fromhex('00200020013602000b'),  # object header
    bytes.fromhex('0020002001360208200020023602080b'),  # overlapping stores
])
def test_registered_base_with_non_parameter_effect_is_rejected(body):
    with pytest.raises(ValueError):
        bound_stores(body,2)


@pytest.mark.parametrize('mismatch',[None,'parent','parameter','inaccessible','implementation'])
def test_initializer_requires_original_closed_base_identity_and_signature(mismatch):
    element = dict(typeKind=18,typeDefinitionIndex=2,name='Example.Item')
    parent = dict(typeKind=21,definition=dict(typeKind=18,typeDefinitionIndex=1),
                  arguments=[element],name='Example.Parent<Example.Item>')
    integer = dict(typeKind=8,name='int')
    generic = dict(typeKind=19,genericParameterIndex=0,genericContainerIndex=0)
    usage = dict(kind='generic-method',metadataMethodIndex=1,methodSpecIndex=2,methodArguments=[],
                 classArguments=[dict(element,typeDefinitionIndex=3)] if mismatch=='parent' else [element])
    method = dict(index=0,declaringType=0,name='.ctor',flags=6,parameterStart=0,parameterCount=2)
    base = dict(method,index=1,declaringType=1,parameterStart=2,genericContainerIndex=-1)
    context = SimpleNamespace(
        md=dict(types=[dict(genericContainerIndex=-1,parentTypeIndex=0,methodStart=0,methodCount=1)],
                methods=[method,base]),
        raw=b''.join(struct.pack('<III',0,0,index) for index in [1,2,1,1 if mismatch=='parameter' else 3]),
        pstart=0,resolver=SimpleNamespace(registered_type=[parent,integer,element,generic].__getitem__,
                                        usage=lambda address:usage),
        method_accessible=lambda *args:mismatch!='inaccessible',
        substitute=lambda td,closed:closed[0][0] if td is generic else td,
        active_context_implementation=lambda usage,abi:None if mismatch=='implementation' else {(2,5,'base',6):[]},
        modules={'base':{6:dict(offset=0,bytes=len(BASE),sha256='baseHash')}},
        module_bytes={'base':BASE},delegates={'child':dict(initializer=dict(kind='direct',index=1))},
        initializer_alias=lambda *args:None)
    parameters = [dict(type='int',storage='int',name='id'),dict(type='Example.Item',storage='reference',name='item')]
    args = context,method,'child',b'\0'+GUARD+HANDLE+BASE[1:],{},parameters,{'identity':'void'}
    if mismatch:
        with pytest.raises(ValueError,match='unique exact constructor body'):
            lift(*args)
    else:
        fragment = lift(*args)
        assert fragment['implicitBaseCall']
        assert fragment['baseConstructor']['initializer'] == ' : base((int)(@id), (Example.Item)(@item))'
        assert fragment['dependenciesNotClaimedRestored']==[1]
