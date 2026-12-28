"""A self-made Creator 2.4.11 mini game through the whole route: package, Unity project, macOS Player, original scripts.

The script inside checks what a game relies on after the conversion and writes one line for each check. Everything here was
made for this test: no part of a published game.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from grea.recovery.io import write_json
from recovery.fixtures import normal

from .test_import_checks_native import component, node

REPOSITORY = Path(__file__).resolve().parents[3]
HOME, NEXT, PANEL, BOARD = ('00000000-0000-4000-8000-0000000000' + number for number in ('71', '72', '73', '74'))
PROBE, ARRIVED, KEY = 'b1c2dD3e4FghijKLmnoPq71', 'b1c2dD3e4FghijKLmnoPq72', 'b1c2dD3e4FghijKLmnoPq73'

SCRIPT = r'''
var __extends=function(d,b){Object.setPrototypeOf(d,b);function T(){this.constructor=d;}T.prototype=b.prototype;d.prototype=new T();};
cc._RF.push(module,"%(key)s","KeyButton");
// A script that extends cc.Button: only the package's own code says what a touch does.
var KeyButton=function(base){__extends(KeyButton,base);function KeyButton(){var t=base!==null&&base.apply(this,arguments)||this;t.pressed=0;return t;}
  KeyButton.prototype.press=function(){this.pressed++;};return KeyButton;}(cc.Button);
KeyButton=function(d,t){for(var i=d.length-1;i>=0;i--)t=d[i](t)||t;return t;}([cc._decorator.ccclass],KeyButton);
cc._RF.pop();
cc._RF.push(module,"%(probe)s","Probe");
var log=[];window.playable=log;
function check(name,value){log.push(name);console.log("PLAYABLE "+name+" "+JSON.stringify(value));}
cc.Class({extends:cc.Component,properties:{row:cc.Layout,words:cc.RichText,slider:cc.Slider,knob:cc.Node,view:cc.Node,panel:cc.Prefab},
  onLoad:function(){check("load",[this.node.name,!!this.panel]);},
  start:function(){
    var self=this, node=this.node, seen=[];
    node.on("named",function(){seen.push("old");});node.on("named",function(){seen.push("older");});node.on("kept",function(){seen.push("kept");});
    node.targetOff("named");node.on("named",function(){seen.push("new");});node.emit("named");node.emit("kept");
    check("targetOff",seen);
    this.slider.progress=1;
    check("slider",[this.knob.x,this.knob.y,this.knob.width,this.knob.height]);
    var view=cc.Camera.findCamera(this.view);
    check("camera",[!!view,view&&view.node.name,cc.Camera.findCamera(node)&&cc.Camera.findCamera(node).node.name]);
    var key=this.knob.parent.parent.getChildByName("Key").getComponent("KeyButton");
    check("derived button",[key instanceof cc.Button,key.interactable,typeof key.zoomScale]);
    var sound=new cc.AudioSource();sound.volume=.5;sound.loop=true;
    check("sound",[sound.volume,sound.loop,sound.isPlaying]);
    var picture=this.view.getComponent(cc.Sprite), shown=[];
    cc.tween(this.view).hide().call(function(){shown.push(picture.enabled);}).delay(.05).show().call(function(){shown.push(picture.enabled);})
      .call(function(){check("tween",shown);self.later();}).start();
  },
  later:function(){
    var self=this, ticks=0, scheduler=cc.director.getScheduler(), target={};
    scheduler.enableForTarget(target);
    scheduler.schedule(function(){ticks++;},target,0,4294967294,0,false);
    this.scheduleOnce(function(){
      scheduler.pauseTarget(target);var before=ticks;
      var first=self.row.node.children[0], line=self.words.node.height;
      self.row.enabled=false;first.x=-77;self.words.string="<outline color=#000000 width=4><color=#ffffff>一行很长很长很长很长很长的字</c>";
      self.scheduleOnce(function(){
        check("layout",[first.x]);
        check("rich text",[self.words.node.height===line,self.words.node.width>300,self.words.node.getComponent(cc.Label).string]);
        check("scheduler",[before>0,ticks===before]);
        var made=cc.instantiate(self.panel);made.parent=self.node;
        check("prefab",[made.name,self.node.getChildByName("Panel")===made,cc.isValid(made)]);
        check("scene",cc.director.getScene().name);
        cc.assetManager.getBundle("main").loadScene("Next",function(error,scene){
          check("next",[!error,!!scene]);
          cc.director.runSceneImmediate(scene,null,function(){check("loaded",cc.director.getScene().name);});
        });
      },.1);
    },.1);
  },
  onDestroy:function(){check("destroyed",cc.isValid(this.node));}
});
cc._RF.pop();
cc._RF.push(module,"%(arrived)s","Arrived");
cc.Class({extends:cc.Component,properties:{cover:cc.Node,volume:cc.Slider,board:cc.Prefab},start:function(){
  var made=cc.instantiate(this.board);made.parent=this.node;made.setSiblingIndex(0);
  this.list=made.getComponent(cc.ScrollView);this.item=this.list.content.children[0];
  check("arrived",[this.node.name,cc.director.getScene().name,log.indexOf("destroyed")>=0]);
  var extra=new cc.Node("Extra"), part=extra.addComponent(cc.Sprite);extra.parent=this.node;extra.destroy();
  // A cover over the whole screen that hears every touch and lets it go on, as games use for touch effects.
  var self=this, heard=[], touched=0, type=cc.Node.EventType;
  this.cover.on(type.TOUCH_START,function(){touched++;});this.cover._touchListener.setSwallowTouches(false);
  this.item.on(type.TOUCH_START,function(){heard.push("start");});this.item.on(type.TOUCH_END,function(){heard.push("end");});
  this.item.on(type.TOUCH_CANCEL,function(){heard.push("cancel");});
  this.scheduleOnce(function(){
    check("pointer",[touched,Math.round(self.volume.progress*10),heard]);
    check("gone",[cc.isValid(part),part.node]);
    check("scrolled",[Math.round(self.list.content.y)]);
  },3);
}});
cc._RF.pop();
'''


# Test only: a finger that taps the slider in its middle and drags the list up, through Unity's own event system.
FINGER = r'''
using System.Collections; using System.Collections.Generic; using UnityEngine; using UnityEngine.EventSystems;
public sealed class Finger : MonoBehaviour {
    [RuntimeInitializeOnLoadMethod] static void Install() { var go = new GameObject("Finger"); DontDestroyOnLoad(go); go.AddComponent<Finger>(); }
    IEnumerator Start() {
        GameObject volume = null, item = null;
        while (!(volume = GameObject.Find("Volume")) || !(item = GameObject.Find("Item"))) yield return null;
        yield return new WaitForSecondsRealtime(.5f);
        var camera = volume.GetComponentInParent<Canvas>().rootCanvas.worldCamera;
        yield return Move(RectTransformUtility.WorldToScreenPoint(camera, volume.transform.position), Vector2.zero);
        yield return Move(RectTransformUtility.WorldToScreenPoint(camera, item.transform.position), new Vector2(0, 60));
        // Below the item the list has nothing of its own to touch.
        yield return Move(RectTransformUtility.WorldToScreenPoint(camera, item.transform.TransformPoint(new Vector3(0, -120))), new Vector2(0, 60));
    }
    IEnumerator Move(Vector2 at, Vector2 by) {
        yield return null; yield return null;
        var e = new PointerEventData(EventSystem.current) { pointerId = -1, position = at, pressPosition = at, button = PointerEventData.InputButton.Left };
        var hits = new List<RaycastResult>(); EventSystem.current.RaycastAll(e, hits);
        e.pointerPressRaycast = e.pointerCurrentRaycast = hits[0];
        var front = ExecuteEvents.GetEventHandler<IPointerDownHandler>(hits[0].gameObject);
        ExecuteEvents.Execute(front, e, ExecuteEvents.pointerDownHandler);
        for (int i = 0; i < 6 && by != Vector2.zero; i++) { yield return null; e.position += by / 6; e.delta = by / 6; ExecuteEvents.Execute(front, e, ExecuteEvents.dragHandler); }
        yield return null;
        ExecuteEvents.Execute(front, e, ExecuteEvents.pointerUpHandler);
    }
}
'''


def package(root):
    root.mkdir(parents=True)
    bundle = root / 'assets/main'

    def imported(key, graph):
        path = bundle / 'import' / key[:2] / (key + '.a.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, normal(graph))

    def scene(name, objects):
        return [{'__type__': 'cc.SceneAsset', 'scene': {'__id__': 1}},
                {'__type__': 'cc.Scene', '_name': name, '_active': False, '_children': [{'__id__': 2}], '_components': []}, *objects]

    imported(HOME, scene('Home', [
        dict(node('Canvas', 1, (3, 4, 5, 6, 8, 19, 22), (9, 10), size=(750, 1334)), _id='canvas-home'),
        node('Main Camera', 2, (), (11,), size=(0, 0)),
        dict(node('View Camera', 2, (), (12,), size=(0, 0)), _groupIndex=0, groupIndex=0),
        dict(node('View', 2, (), (13,), size=(100, 100)), _groupIndex=1, groupIndex=1),
        node('Slider', 2, (7,), (14,), size=(300, 20)),
        dict(node('Knob', 6, (), (15, 16), size=(54, 57)), _trs=[-30, 5, 0, 0, 0, 0, 1, 1, 1, 1]),
        node('Key', 2, (), (17, 18), size=(120, 60), y=-200),
        component('cc.Canvas', 2, _designResolution=dict(width=750, height=1334)),
        component(PROBE, 2, row={'__id__': 25}, words={'__id__': 24}, slider={'__id__': 14}, knob={'__id__': 7}, view={'__id__': 5}, panel={'__uuid__': PANEL}),
        component('cc.Camera', 3, _depth=0, _cullingMask=1),
        component('cc.Camera', 4, _depth=1, _cullingMask=2),
        component('cc.Sprite', 5), component('cc.Slider', 6, handle={'__id__': 16}, progress=.4),
        component('cc.Sprite', 7), component('cc.Button', 7), component('cc.Sprite', 8), component(KEY, 8),
        node('Row', 2, (20, 21), (25,), size=(300, 60), y=200), node('A', 19, (), (), size=(50, 50)), node('B', 19, (), (), size=(50, 50)),
        node('Words', 2, (), (23, 24), size=(100, 60), y=300), component('cc.Label', 22, _string='', _fontSize=30, _lineHeight=40),
        component('cc.RichText', 22, **{'_N$string': '短', '_N$fontSize': 30, '_N$lineHeight': 40}),
        component('cc.Layout', 19, **{'_N$layoutType': 1, '_N$spacingX': 10}),
    ]))
    imported(NEXT, scene('Next', [
        dict(node('Canvas', 1, (3, 7, 8), (4, 5), size=(750, 1334)), _id='canvas-next'), node('Words', 2, (), (6,)),
        component('cc.Canvas', 2, _designResolution=dict(width=750, height=1334)), component(ARRIVED, 2, cover={'__id__': 8}, volume={'__id__': 9}, board={'__uuid__': BOARD}),
        component('cc.Label', 3, _string='到了', _fontSize=60, _lineHeight=70, _isSystemFontUsed=True),
        node('Volume', 2, (10,), (9,), size=(400, 40), y=300), node('Cover', 2, (), (), size=(750, 1334)), component('cc.Slider', 7, handle={'__id__': 11}, progress=.1),
        node('Grip', 7, (), (11,), size=(40, 40)), component('cc.Button', 10),
    ]))
    imported(PANEL, [{'__type__': 'cc.Prefab', 'data': {'__id__': 1}}, node('Panel', None, (), (2,)), component('cc.Sprite', 1)])
    imported(BOARD, [
        {'__type__': 'cc.Prefab', 'data': {'__id__': 1}}, node('Board', None, (2,), (5,), size=(300, 200), y=-200),
        node('View', 1, (3,), (6,), size=(300, 200)), dict(node('Content', 2, (4,), (), size=(300, 400)), _trs=[0, -100, 0, 0, 0, 0, 1, 1, 1, 1]),
        node('Item', 3, (), (), size=(300, 100), y=100),
        component('cc.ScrollView', 1, vertical=True, horizontal=False, inertia=False, **{'_N$content': {'__id__': 3}, 'content': {'__id__': 3}}),
        component('cc.Mask', 2, _type=0),
    ])
    keys = [HOME, NEXT, PANEL, BOARD]
    write_json(bundle / 'config.json', dict(name='main', engineVersion='2.4.11', uuids=keys, types=['cc.Prefab'], packs={},
        paths={'2': ['Panel', 0], '3': ['Board', 0]}, scenes={'db://assets/Home.fire': 0, 'db://assets/Next.fire': 1},
        versions={'import': [part for i in range(len(keys)) for part in (i, 'a')]}))
    body = SCRIPT % dict(probe=PROBE, arrived=ARRIVED, key=KEY)
    (root / 'game.js').write_text('define("assets/main/index.js",function(require,module,exports){' + body + '});'
        'define("src/settings.js",function(){window._CCSettings={launchScene:"db://assets/Home.fire"};});\n'
        'define("game.js",function(require){});require("game.js");')
    return root


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_NATIVE_TESTS') != '1' or sys.platform != 'darwin',
                    reason='set GREA_RUN_UNITY_NATIVE_TESTS=1 on macOS with Unity installed')
def test_the_original_scripts_run_in_a_player(tmp_path):
    def grea(*arguments):
        done = subprocess.run([sys.executable, '-m', 'grea.cli', *map(str, arguments)], cwd=REPOSITORY, capture_output=True, text=True, timeout=900)
        assert done.stdout.startswith('{'), done.stdout[:2000] + done.stderr[-2000:]
        return json.loads(done.stdout)

    converted = grea('workflow', 'to-project', '--source', package(tmp_path / 'game'), '--output', tmp_path / 'project')
    assert converted['status'] == 'ok', converted
    project = next((tmp_path / 'project').glob('steps/*-import/attempt-*/output/UnityProject'))
    (project / 'Assets/Finger.cs').write_text(FINGER)
    played = grea('workflow', 'to-player', '--project', project, '--output', tmp_path / 'player',
                  '--prepare-method', 'Grea.CreatorAssetBuild.BuildContentForActiveTarget')
    log = '\n'.join(p.read_text(errors='replace') for p in (tmp_path / 'player').rglob('*.log'))
    lines = dict(re.findall(r'^PLAYABLE ([a-zA-Z ]+?) ((?:\[|"|true$|false$).*)$', log, re.M))
    assert {name: json.loads(value) for name, value in lines.items()} == {
        'load': ['Canvas', True], 'targetOff': ['new', 'kept'], 'slider': [150, 0, 54, 57],
        'camera': [True, 'View Camera', 'Main Camera'], 'derived button': [True, True, 'number'], 'sound': [.5, True, False], 'tween': [False, True],
        'layout': [-77], 'rich text': [True, True, ''], 'scheduler': [True, True], 'prefab': ['Panel', True, True], 'scene': 'Home', 'next': [True, True], 'destroyed': True,
        'loaded': 'Next', 'arrived': ['Canvas', 'Next', True],
        'pointer': [3, 5, ['start', 'cancel']], 'gone': [False, None], 'scrolled': [0]}
    assert played['status'] == 'ok', played
