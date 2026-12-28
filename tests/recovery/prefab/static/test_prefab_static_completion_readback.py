import copy,unittest
from grea.recovery.prefab.static.prefab_static_completion_readback import verify_prefab, verify_assets

class StaticCompletionReadbackTests(unittest.TestCase):
    def fixture(self):
        component=dict(sourceId='component-a',node='node-a',type='cc.Animation',clips=['clip-a'],defaultClip=None,enabled=True,playOnLoad=False)
        plan=dict(animations=[dict(id='clip-a@component-a',path='Assets/a.anim',convertible=True)],staticAnimationEvidence=[dict(sourceClipId='clip-a',path='Assets/a.json',sha256='a'*64)])
        slot=dict(sourceClipId='clip-a',order=0,status='native_clip_reference_resolved',nativeClipPath='Assets/a.anim',nativeClipGuid='b'*32,referenceMatches=True,assetHashStatus='verified',metaHashStatus='verified',sourceEvidencePath='Assets/a.json',sourceEvidenceGuid='c'*32,sourceEvidenceHashStatus='verified')
        binding=dict(status='reference_fields_verified',markerDisabled=True,animatorDisabled=True,playbackExecuted=False,sourceEnabled=True,sourcePlayOnLoad=False,sourceClipOrder=['clip-a'],sourceDefaultClipId='',clips=[slot])
        saved=dict(staticAnimationFields=[dict(sourceComponentId='component-a',playbackExecuted=False,binding=binding)])
        return plan,component,saved
    def test_exact_animation_and_wrong_asset_order_hash_rejected(self):
        plan,c,saved=self.fixture();self.assertEqual(verify_prefab(plan,[c],saved,'owner'),[])
        for key,value in [('nativeClipPath','Assets/wrong.anim'),('order',1),('sourceEvidenceHashStatus','mismatch'),('referenceMatches',False)]:
            broken=copy.deepcopy(saved);broken['staticAnimationFields'][0]['binding']['clips'][0][key]=value
            self.assertTrue(verify_prefab(plan,[c],broken,'owner'),key)
    def test_source_missing_static_clip_does_not_pass_with_null_object(self):
        plan,c,saved=self.fixture();plan['animations']=[]
        slot=saved['staticAnimationFields'][0]['binding']['clips'][0];slot['status']='source_evidence_retained';slot['sourceEvidenceGuid']=''
        self.assertTrue(any(x['code']=='STATIC_COMPLETION_NATIVE_MISMATCH'for x in verify_prefab(plan,[c],saved,'owner')))


def test_retained_texture_pixels_and_identity_must_match():
    spec=dict(sourceId='t',retentionKind='texture-asset',rgbaSha256='a'*64,unity=dict(guid='b'*32))
    plan=dict(staticRetainedAssets=dict(assets=[spec]))
    row=dict(sourceId='t',retentionKind='texture-asset',verified=True,persistent=True,guid='b'*32,localFileId=2800000,pixelSha256='a'*64)
    assert not verify_assets(plan,[row])
    for key,value in [('pixelSha256','c'*64),('guid','d'*32),('localFileId',0),('persistent',False)]:
        assert verify_assets(plan,[dict(row,**{key:value})]),key


def test_mask_saved_fields_must_match():
    spec=dict(sourceId='mask',node='node',maskType=2,inverted=False,enabled=True,alphaThreshold=.2,sourceFieldsJson='{}')
    plan=dict(staticMasks=dict(masks=[spec]));components=[dict(sourceId='mask',node='node',type='cc.Mask')]
    row=dict(spec,verified=True)
    assert not verify_prefab(plan,components,dict(staticMaskFields=[row]),'owner')
    for key,value in [('verified',False),('maskType',0),('alphaThreshold',.5),('sourceFieldsJson','{"a":1}')]:
        assert verify_prefab(plan,components,dict(staticMaskFields=[dict(row,**{key:value})]),'owner'),key
