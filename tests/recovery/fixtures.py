"""Synthetic protocol data; no game resources."""
from pathlib import Path
from PIL import Image
from grea.recovery.io import write_json

FRAME = '00000000-0000-0000-0000-000000000001'
TEXTURE = '00000000-0000-0000-0000-000000000002'
PREFAB = '00000000-0000-0000-0000-000000000003'
FONT = '00000000-0000-0000-0000-000000000004'
LAUNCH_SCENE = '00000000-0000-4000-8000-000000000015'
LAUNCH_URL = 'db://assets/scenes/relay.scene'


def custom(typ, data, deps=()):
    return [1,list(deps),[],[typ],[],[data],[0],[],[0]*len(deps),['texture']*len(deps),list(range(len(deps)))]


def normal(objects):
    classes, masks, values = [], [], []
    for i, obj in enumerate(objects):
        keys = [k for k in obj if k != '__type__']
        classes.append([obj['__type__'], keys, len(keys)+1])
        masks.append([i, *range(len(keys)), len(keys)+1])
        values.append([i, *[obj[k] for k in keys]])
    return [1,[],[],classes,masks,values,[],[],[],[],[]]


def creator34_launch_fixture(root):
    """Published JSON entry with a decoy scene and an explicitly redirected startup."""
    test_scene = '00000000-0000-4000-8000-000000000014'
    test_url = 'db://assets/scenes/test.scene'
    main = root / 'assets/main'
    launch = root / 'assets/start'
    for bundle, identity, title, child in (
            (main, test_scene, 'TestScene', 'Decoy'),
            (launch, LAUNCH_SCENE, 'RelayScene', 'RelayOrigin')):
        path = bundle / 'import' / identity[:2] / (identity + '.a.json')
        path.parent.mkdir(parents=True)
        write_json(path, normal([
            {'__type__': 'cc.SceneAsset', 'scene': {'__id__': 1}},
            {'__type__': 'cc.Scene', '_name': title, '_children': [{'__id__': 2}], '_components': []},
            {'__type__': 'cc.Node', '_name': child, '_parent': {'__id__': 1}, '_children': [],
             '_components': [], '_lpos': {'x': 0, 'y': 132, 'z': 0}},
        ]))
    write_json(main / 'config.sample.json', dict(name='main', uuids=[test_scene, LAUNCH_SCENE],
        scenes={test_url: 0, LAUNCH_URL: 1}, deps=['start'], redirect=[1, 0],
        versions={'import': [0, 'a']}))
    write_json(launch / 'config.sample.json', dict(name='start', uuids=[LAUNCH_SCENE],
        scenes={LAUNCH_URL: 0}, versions={'import': [0, 'a']}))
    settings = root / 'src/settings.sample.json'
    settings.parent.mkdir()
    write_json(settings, dict(CocosEngine='3.4.1', launchScene=LAUNCH_URL))
    return settings


def fixture(root):
    root.mkdir()
    def imported(key, data):
        path=root/'import'/key[:2]/(key+'.a.json'); path.parent.mkdir(parents=True,exist_ok=True);write_json(path,data)
    frame = custom('cc.SpriteFrame', dict(name='panel',rect=[1,1,3,2], originalSize=[7,6],
                   offset=[1,-1],rotated=1, capInsets=[1,0,1,1]), [TEXTURE])
    imported(FRAME,frame)
    imported(TEXTURE,custom('cc.Texture2D','0,9729,9729,33071,33071,0,0,1'))
    node=dict(__type__='cc.Node',_name='测试面板',_parent=None,_children=[],_active=True,
              _components=[{'__id__':2},{'__id__':3}],_contentSize={'width':210,'height':180},
              _anchorPoint={'x':.25,'y':.75},_trs=[0,0,0,0,0,0,1,1,1,1])
    imported(PREFAB,normal([{'__type__':'cc.Prefab','data':{'__id__':1}},node,
        dict(__type__='cc.Sprite',node={'__id__':1},_spriteFrame={'__uuid__':FRAME},_type=1,_sizeMode=0),
        dict(__type__='cc.Label',node={'__id__':1},_string='你好\nGreaRecovery',_fontSize=24,**{'_N$file':{'__uuid__':FONT}})]))
    imported(FONT,custom('cc.TTFFont',{'name':'missing-native-font'}))
    path=root/'native'/TEXTURE[:2]/(TEXTURE+'.b.png');path.parent.mkdir(parents=True)
    image=Image.new('RGBA',(6,6))
    # Target unrotated rows: red green blue / yellow magenta cyan.
    plain=Image.new('RGBA',(3,2));plain.putdata([(255,0,0,255),(0,255,0,255),(0,0,255,255),
                                             (255,255,0,255),(255,0,255,255),(0,255,255,255)])
    image.paste(plain.transpose(Image.Transpose.ROTATE_270),(1,1));image.save(path)
    config=dict(name='synthetic',engineVersion='2.4.15',uuids=[FRAME,TEXTURE,PREFAB,FONT],
                paths={'0':['UI/panel',0],'2':['UI/fixture',1]},types=['cc.SpriteFrame','cc.Prefab'],
                packs={},versions={'import':[0,'a',1,'a',2,'a',3,'a'],'native':[1,'b']})
    write_json(root/'config.json',config)
    return root/'config.json'


def creator_engine():
    """Locate the pinned Creator 3.8.8 TypeScript sources used for SDK contract comparisons."""
    import os
    import unittest
    root = Path(os.environ.get('GREA_TEST_CREATOR_ENGINE') or '/Applications/Cocos/Creator/3.8.8/CocosCreator.app/Contents/Resources/resources/3d/engine')
    if not (root/'cocos').is_dir():
        raise unittest.SkipTest('Set GREA_TEST_CREATOR_ENGINE to the Creator 3.8.8 engine source')
    return root
