import copy
import pytest
from grea.features.asset.unity_mixer import audit, unity_hash


def fixture():
    guid={'data[0]':1886135749,'data[1]':1078744081,'data[2]':3637545344,'data[3]':2379592388}
    snapshot={'data[0]':3046411472,'data[1]':1321240552,'data[2]':2273002421,'data[3]':2488374636}
    p=lambda value:{'m_FileID':0,'m_PathID':value}
    source=[dict(id='1',kind='AudioMixerController',data=dict(m_Name='AudioMix',m_SuspendThreshold=-80,
        m_EnableSuspend=True,m_UpdateMode=0,m_OutputGroup=p(0),m_MasterGroup=p(2),m_StartSnapshot=p(3),
        m_Snapshots=[p(3)],m_MixerConstant=dict(effects=[],exposedParameterNames=[],groupGUIDs=[guid],
        groups=[dict(mute=False,solo=False,bypassEffects=False,volumeIndex=0,pitchIndex=1)],
        snapshotGUIDs=[snapshot],snapshots=[dict(values=[-3,1],transitionIndices=[])]))),
        dict(id='2',kind='AudioMixerGroupController',data=dict(m_Name='Master',m_GroupID=guid,m_Children=[])),
        dict(id='3',kind='AudioMixerSnapshotController',data=dict(m_Name='Snapshot',m_SnapshotID=snapshot))]
    raw=b'''%YAML 1.1
--- !u!241 &11
AudioMixerController:
  m_Name: AudioMix
  m_SuspendThreshold: -80
  m_EnableSuspend: 1
  m_UpdateMode: 0
  m_OutputGroup: {fileID: 0}
  m_MasterGroup: {fileID: 22}
  m_StartSnapshot: {fileID: 33}
  m_ExposedParameters: []
--- !u!243 &22
AudioMixerGroupController:
  m_Name: Master
  m_AudioMixer: {fileID: 11}
  m_GroupID: 5c52c6071145c40408980d8d4c2b5dd8
  m_Children: []
  m_Effects:
  - {fileID: 44}
  m_Mute: 0
  m_Solo: 0
  m_BypassEffects: 0
  m_Volume: volume
  m_Pitch: pitch
--- !u!245 &33
AudioMixerSnapshotController:
  m_Name: Snapshot
  m_AudioMixer: {fileID: 11}
  m_SnapshotID: 0dc8495b8e780ce45b34b778c6591549
  m_TransitionOverrides: {}
  m_FloatValues:
    volume: -3
    pitch: 1
--- !u!244 &44
AudioMixerEffectController:
  m_EffectName: Attenuation
'''
    return source,raw


def test_source_and_provider_identity_matches_with_remapped_fileids():
    source,raw=fixture()
    result=audit(source,raw)
    assert result['groups'][0]['sourceId']=='2'
    assert result['groups'][0]['fileId']==22
    assert result['snapshots']==1
    assert unity_hash(source[1]['data']['m_GroupID'])=='5c52c6071145c40408980d8d4c2b5dd8'


@pytest.mark.parametrize('before,after,match',[(b'volume: -3',b'volume: 0','volume/pitch'),
    (b'm_Mute: 0',b'm_Mute: 1','flag'),(b'm_MasterGroup: {fileID: 22}',b'm_MasterGroup: {fileID: 44}','master'),
    (b'm_Name: Master',b'm_Name: Renamed','hierarchy/name'),(b'm_EffectName: Attenuation',b'm_EffectName: Echo','effect')])
def test_provider_changes_are_not_silently_accepted(before,after,match):
    source,raw=fixture()
    with pytest.raises(ValueError,match=match):audit(source,raw.replace(before,after))


def test_source_plugin_effects_are_explicitly_unsupported():
    source,raw=fixture();source=copy.deepcopy(source)
    source[0]['data']['m_MixerConstant']['effects']=[dict(type='plugin')]
    with pytest.raises(ValueError,match='Plugin effects'):audit(source,raw)
