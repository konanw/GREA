from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.wasm_runtime_delegates import checked_invoke, scalar


LAYOUT=dict(method_code=32,method=20,invoke_impl=12)
ABI=dict(typeIndex=7,typeSignature=dict(params=[127,127,127,127],results=[127]))
ARGS=[(32,0),(40,2,32),(32,1),(32,2),(32,0),(40,2,20),(32,0),(40,2,12)]


@pytest.mark.parametrize('slot',[[],[(36,4),(35,4)]])
def test_forwards_all_arguments_method_and_bound_receiver(slot):
    checked_invoke(ARGS+slot+[(17,7,0),(15,),(11,)],ABI,2,LAYOUT)


@pytest.mark.parametrize('before,tail',[
    (ARGS[0:2]+[(32,2),(32,1)]+ARGS[4:],[(17,7,0),(15,),(11,)]),
    (ARGS[:-1]+[(40,2,16)],[(17,7,0),(15,),(11,)]),
    (ARGS,[(36,4),(35,5),(17,7,0),(15,),(11,)]),
    (ARGS,[(17,8,0),(15,),(11,)]),
    (ARGS,[(17,7,1),(15,),(11,)]),
    (ARGS,[(17,7,0),(26,),(65,0),(15,),(11,)]),
])
def test_rejects_substituted_argument_slot_or_return(before,tail):
    with pytest.raises(ValueError):
        checked_invoke(before+tail,ABI,2,LAYOUT)


def enum_resolver(kind, *, parent_name='Enum', field_name='value__', attrs=0, extra_field=False, **underlying):
    types = [
        dict(namespace='Example', name='Mode', parentTypeIndex=20, genericContainerIndex=-1,
             fieldStart=0, fieldCount=3 if extra_field else 2),
        dict(namespace='System', name=parent_name),
    ]
    fields = [
        dict(name=field_name, typeIndex=21),
        dict(name='Default', typeIndex=22),
        dict(name='Other', typeIndex=23),
    ]
    registered = {
        20: dict(typeKind=18, typeDefinitionIndex=1),
        21: dict(typeKind=kind, address=100, **underlying),
        22: dict(typeKind=17, address=108),
        23: dict(typeKind=8, address=116),
    }
    return SimpleNamespace(metadata=dict(types=types, fields=fields),
                           registered_type=registered.__getitem__,
                           image=SimpleNamespace(word={104: attrs, 112: 0x10, 120: 0}.__getitem__))


@pytest.mark.parametrize('kind,lane', [(4, 127), (7, 127), (8, 127), (9, 127), (10, 126), (11, 126)])
def test_enum_invoke_lane_uses_registered_underlying_type(kind, lane):
    assert scalar(enum_resolver(kind), dict(typeKind=17, typeDefinitionIndex=0)) == [lane]


@pytest.mark.parametrize('kind,invalid', [
    (8, dict(parent_name='ValueType')), (8, dict(field_name='bits')), (8, dict(attrs=0x10)),
    (8, dict(extra_field=True)), (8, dict(byRef=True)), (8, dict(pinned=True)),
    (2, {}), (12, {}), (17, {}),
])
def test_enum_invoke_rejects_unproved_value_layout(kind, invalid):
    with pytest.raises(ValueError, match='runtime delegate contract'):
        scalar(enum_resolver(kind, **invalid), dict(typeKind=17, typeDefinitionIndex=0))
