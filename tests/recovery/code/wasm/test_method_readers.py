import pytest

from grea.recovery.code.wasm.wasm_method_readers import reader_shape, specializations


INIT = dict(kind='direct', index=3, typeIndex=0)
FORWARD = (
    '01017f 230041106b210220022400 '
    '41112d0000450440 41141003 411141013a00000b '
    '2002410036020c 41142802001004 '
    '20002002410c6a4100 200128021c280200 200128021c280200280204 '
    '24032303110800 2100200241106a240020000f0b'
)
TYPED = (
    '01017f 41112d0000450440 4115100341141003 411141013a00000b '
    '200328021c2802002104 41152802001004 2004410010052104 '
    '41142802001004 200020042001200241001006 '
    '200328021c410110071008 200328021c410110071009 0f0b'
)


def test_reader_shapes_preserve_context_offsets_hidden_parameter_and_type_checks():
    f = reader_shape(bytes.fromhex(FORWARD),1,INIT)
    assert f == dict(kind='forward', methodContext=0, callType=8, default=0, classInitializers=[(20,4)])
    t = reader_shape(bytes.fromhex(TYPED),3,INIT)
    assert t == dict(kind='typed',typeContext=0,classContext=1,lookup=7,isinst=8,cast=9,
                     typeCall=5,target=6,classInitializers=[(21,4),(20,4)])
    assert reader_shape(bytes.fromhex(FORWARD.replace('6a4100','6a4101')),1,INIT)['default'] == 1


@pytest.mark.parametrize('template,arity,before,after',[
    (FORWARD,1,'411141013a','411241013a'),        # different guard store
    (FORWARD,1,'2002410036020c','20024100360210'), # store outside the frame
    (FORWARD,1,'2002410c6a','200241086a'),         # different out address
    (FORWARD,1,'280200280204','280204280204'),     # dispatch target differs from MethodInfo
    (FORWARD,1,'110800','110801'),                 # another table
    (FORWARD,1,'2100200241106a','2100200241206a'), # unbalanced stack
    (TYPED,3,'2000200420012002','2000200420022001'),
    (TYPED,3,'410110071009','410210071009'),       # checked cast with another class
    (TYPED,3,'1009 0f','1009100a 0f'),            # extra effect
])
def test_changed_shared_body_does_not_lift(template,arity,before,after):
    assert template.count(before) == 1
    with pytest.raises(ValueError):
        reader_shape(bytes.fromhex(template.replace(before,after)),arity,INIT)


def test_closed_reference_sharing_and_open_use_have_distinct_provenance():
    args = {
        3:dict(typeKind=28,name='object'), 4:dict(typeKind=18,typeDefinitionIndex=9,name='Asset'),
        5:dict(typeKind=30,methodParameter=True,genericParameterIndex=12),
    }
    def bind(registered=(3,), accepts=lambda a:True):
        return specializations(7,list(args),set(registered),lambda n:(7,[],[args[n]]),
                               lambda a:a['typeKind'] in (18,28),lambda a,b:[dict(kind='shared-reference')],accepts)
    rows = bind()
    assert rows[1]['implementationMethodSpec'] == 3 and rows[1]['methodArguments'] == ['Asset']
    assert rows[2] == dict(methodSpecIndex=5,openMethodParameter=12)
    with pytest.raises(ValueError,match='constraint'):
        bind(accepts=lambda a:False)
    with pytest.raises(ValueError,match='canonical'):
        bind((4,))
    args[4] = dict(typeKind=8,name='int')
    with pytest.raises(ValueError,match='Nonreference'):
        bind()
