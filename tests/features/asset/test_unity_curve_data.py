import copy
from types import SimpleNamespace as Node
import pytest
from grea.features.asset.unity_curves import curve_check,asset_fields


def curve():
    key=dict(time=0.0,value=0.5,inSlope=0.25,outSlope=0.25,weightedMode=0,inWeight=0.0,outWeight=1/3)
    return dict(m_Curve=[key,dict(key,time=1.0)],m_PreInfinity=2,m_PostInfinity=2,m_RotationOrder=4)


def test_curve_shape_preserves_internal_wrap_and_weight_values():
    value=curve();before=copy.deepcopy(value);curve_check(value);assert value==before
    root=Node(m_Children=[Node(m_Name='m_Name',m_Type='string'),Node(m_Name='curve',m_Type='AnimationCurve'),Node(m_Name='offset',m_Type='float')])
    assert asset_fields(root,dict(m_Name='test',curve=value,offset=0.0))==({'curve':'AnimationCurve','offset':'float'},['curve'])


@pytest.mark.parametrize('mutation', ['nonfinite','duplicate-time','unknown-field','weight-mode'])
def test_unsupported_curve_data_is_not_silently_approximated(mutation):
    value=curve()
    if mutation=='nonfinite':value['m_Curve'][0]['outSlope']=float('inf')
    if mutation=='duplicate-time':value['m_Curve'][1]['time']=0.0
    if mutation=='unknown-field':value['m_Curve'][0]['extra']=1
    if mutation=='weight-mode':value['m_Curve'][0]['weightedMode']=5
    with pytest.raises(ValueError):curve_check(value)


def test_curve_asset_rejects_pointer_and_double_fields():
    for typ in ['PPtr<Material>','double']:
        root=Node(m_Children=[Node(m_Name='unsupported',m_Type=typ)])
        with pytest.raises(ValueError,match='explicit adapter'):asset_fields(root,dict(unsupported=0))
