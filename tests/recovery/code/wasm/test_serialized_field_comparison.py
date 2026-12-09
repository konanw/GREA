import argparse
import hashlib
import json
import pytest
from grea.recovery.code.wasm.serialized_fields import compare


def request(tmp_path,left,right):
    args={}
    for name,rows in [('before',left),('after',right)]:
        p=tmp_path/(name+'.tsv');p.write_text(''.join('Assets/UI.prefab\t42\t'+r+'\n'for r in rows))
        args[name]=str(p);args['expected_'+name]=hashlib.sha256(p.read_bytes()).hexdigest()
    return argparse.Namespace(**args,output=str(tmp_path/'comparison'))


def test_transient_reference_children_are_not_serialized_field_changes(tmp_path):
    prefix=['m_GameObject\tObjectReference\t'+'a'*32+':3']
    args=request(tmp_path,prefix+['m_GameObject.m_FileID\tInteger\t100','m_Score\tInteger\t5'],prefix+['m_GameObject.m_FileID\tInteger\t900','m_Score\tInteger\t5'])
    result=compare(args)
    assert result['equal'] and result['before']['referenceInternalRows']==1
    assert result['before']['canonicalRows']==2


def test_changed_persistent_reference_remains_a_change(tmp_path):
    args=request(tmp_path,['ref\tObjectReference\t'+'a'*32+':3'],['ref\tObjectReference\t'+'a'*32+':4'])
    assert compare(args)['changedRows']==1


def test_ordinary_fileid_named_field_is_not_ignored(tmp_path):
    args=request(tmp_path,['m_FileID\tInteger\t1'],['m_FileID\tInteger\t2'])
    assert not compare(args)['equal']


def test_struct_child_is_not_mistaken_for_reference_internals(tmp_path):
    args=request(tmp_path,['record\tGeneric\tempty','record.m_FileID\tInteger\t1'],
                 ['record\tGeneric\tempty','record.m_FileID\tInteger\t2'])
    result=compare(args)
    assert not result['equal'] and result['before']['referenceInternalRows']==0


@pytest.mark.parametrize('rows',[
    ['ref\tObjectReference\t1234'],
    ['value\tInteger\t1','value\tInteger\t1'],
    ['z\tInteger\t1','a\tInteger\t1'],
])
def test_ambiguous_reference_or_duplicate_property_rejected(tmp_path,rows):
    with pytest.raises(ValueError):compare(request(tmp_path,rows,rows))
    assert not(tmp_path/'comparison').exists()


def test_enum_restoration_is_reported_without_hiding_schema_changes(tmp_path):
    result=compare(request(tmp_path,['mode\tInteger\t-1'],['mode\tEnum\t-1']))
    assert not result['equal'] and result['changedRows']==1
    assert result['storedValuesPreserved'] and result['integerEnumTypeChanges']==1
    assert result['changedValueOrIdentityRows']==0


@pytest.mark.parametrize('before,after',[
    ('Integer\t1','Enum\t2'),('Float\t1','Enum\t1'),
    ('Integer\t2147483648','Enum\t2147483648'),
])
def test_enum_reporting_does_not_hide_changed_values_or_unsupported_types(tmp_path,before,after):
    result=compare(request(tmp_path,['mode\t'+before],['mode\t'+after]))
    assert not result['storedValuesPreserved'] and result['integerEnumTypeChanges']==0
    assert result['changedValueOrIdentityRows']==1


@pytest.mark.parametrize('value', ['0', '1'])
def test_boolean_carrier_schema_change_preserves_exact_zero_or_one(tmp_path, value):
    result = compare(request(tmp_path, ['UseDiySize\tInteger\t'+value], ['UseDiySize\tBoolean\t'+value]))
    assert not result['equal'] and result['integerBooleanTypeChanges'] == 1
    assert result['storedValuesPreserved'] and result['changedValueOrIdentityRows'] == 0


@pytest.mark.parametrize('before,after', [('2', '1'), ('-1', '1'), ('1', '0'), ('2', '2')])
def test_boolean_coercion_or_invalid_value_is_not_hidden(tmp_path, before, after):
    result = compare(request(tmp_path, ['flag\tInteger\t'+before], ['flag\tBoolean\t'+after]))
    assert result['integerBooleanTypeChanges'] == 0 and result['changedValueOrIdentityRows'] == 1
    assert not result['storedValuesPreserved']
