"""Compile both LTS tween surfaces and sample real action-manager time."""
import json
from pathlib import Path

import pytest

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check


EXPORTS = Path(__file__).resolve().parents[4] / 'src/grea/recovery/targets/Creator38Exports.js'


@pytest.mark.parametrize('modern', [False, True], ids=['creator24', 'creator38'])
def test_nested_tweens_and_position_curves(tmp_path, modern):
    source = tmp_path / 'path.js'
    source.write_text(EXPORTS.read_text() + '''
    define("paths.js",function(require,module) {
        module.exports=function(modern) {
            var api=modern?require("grea/creator38/exports")(cc,function(){return 1;},function(){return 1;}):cc;
            var manager=cc.director.getActionManager(), start=api.v3(1,2,9);
            var root={position:start,n:0},other={n:20},order=[];
            var path=api.tween(), c1=api.v3(1,10,9), c2=api.v3(9,10,9), end=api.v3(9,2,9);
            if(modern) path.to(1,{position:api.tweenProgress.bezier(c1,c2,end)},{easing:'quadIn'});
            else path.bezierTo(1,c1,c2,end,{easing:'quadIn'});
            var side=api.tween(other).to(.25,{n:4}).call(function(){order.push('side');});
            api.tween(root).parallel(path,api.tween().sequence(api.tween().delay(.25),side))
                .call(function(){order.push('next');}).start();
            manager.update(0);manager.update(.5);
            var mid=[root.position.x,root.position.y,root.position.z,root.n,other.n,order.join(',')];
            manager.update(.5);
            var finish=[root.position.x, root.position.y,order.join(',')];
            var rel=api.tween(root);
            if(modern) rel.by(1,{position:api.tweenProgress.bezier(api.v3(0,8,0),api.v3(8,8,0),api.v3(8,0,0))});
            else rel.bezierBy(1,api.v2(0,8),api.v2(8,8),api.v2(8,0));
            rel.start();manager.update(0);manager.update(.5);
            var relative=[root.position.x,root.position.y,root.position.z];manager.update(.5);
            var cat=[];
            if(modern){
                api.tween(root).to(1,{position:api.tweenProgress.catmullRom(api.v3(21,2,10),api.v3(25,2,11))}).start();
                manager.update(0);manager.update(.5);cat=[root.position.x,root.position.z];manager.update(.5);
            }
            var cancel=api.tween(root);
            cancel.parallel(api.tween().delay(.25).call(function(){cancel.stop();}),
                api.tween().delay(.5).call(function(){order.push('cancelled');})).start();
            manager.update(0);manager.update(1);
            var loop={n:0},seen=0;
            api.tween(loop).by(.25,{n:2}).call(function(){seen++;}).union().repeat(3).start();
            manager.update(0);manager.update(.625);var loops=[loop.n,seen];manager.update(.125);
            var motion=api.tween(loop).repeatForever(api.tween().by(.25,{n:2})).start();
            manager.update(0);manager.update(.375);motion.stop();manager.update(1);loops.push(loop.n,seen);
            var receiver={n:1},nested={n:5},events=[];
            var child=api.tween(nested).by(1,{n:4}).call(function(){events.push('child');});
            var parent=api.tween(receiver).delay(.5);
            var chained=parent.then(child)===parent;
            child.call(function(){events.push('added later');});
            if (!modern) {
                var raw={clone:function(){events.push('clone');return {
                    getDuration:function(){return .5;},startWithTarget:function(t){events.push(t===receiver);},
                    update:function(){},stop:function(){events.push('stop');}
                };}};
                parent.then(raw);
            }
            parent.call(function(){events.push('parent');}).start();
            manager.update(0);manager.update(1);
            var sample=[receiver.n,nested.n];manager.update(1);
            return [typeof path.bezierTo,mid,finish,relative,cat,order.join(','),loops,
                    [chained,sample,receiver.n,nested.n,events]];
        };
    });''')
    draft = prepare(source, host_profile='cocos-2.4-registration')
    host = draft['report']['hostProfile']
    register = '\n'.join(f'V.DefineModule({json.dumps(row["packageId"])}, {row["targetClass"]}.Create());'
                         for row in host['rootFactories'])
    cs = f'''using {host['namespace']}; using V = {host['namespace']}.{host['valueAdapter']};
    public static class CurveCheck {{ public static object Run() {{
        var host = {host['targetClass']}.InstallForSource();
        {'host.UseModernTweenOptions();' if modern else ''}
        {register}
        return V.CallFunction((object)V.RequireModule("paths.js",null),V.Undefined,{str(modern).lower()});
    }} }}'''
    actual = compile_check(tmp_path, {**draft['files'], 'CurveCheck.cs': cs.encode()}, host['namespace'], 'CurveCheck.Run()')
    assert actual == ['undefined' if modern else 'function',
                      [2.25, 6.5, 9, 0 if modern else 4, 4 if modern else 20, 'side'],
                      [9, 2, 'side,next'], [13, 8, 9], [21, 10] if modern else [], 'side,next', [5, 2, 9, 3],
                      [True, [1, 7], 1, 9, ['child', 'parent']] if modern else
                      [True, [3, 5], 5, 5, ['clone', 'child', True, 'stop', 'parent']]]


@pytest.mark.parametrize('modern', [False, True], ids=['creator24', 'creator38'])
def test_instant_tween_actions_reach_the_target(tmp_path, modern):
    source = tmp_path / 'acts.js'
    source.write_text('''define("acts.js",function(require,module) {
        module.exports=function(modern) {
            var parts=[{enabled:true},{enabled:true}], left=[], seen=[];
            var node={n:0,scaleX:2,opacity:200,getComponentsInChildren:function(){return parts;},removeFromParent:function(clean){left.push(clean);}};
            var manager=cc.director.getActionManager(), look=function(){seen.push([parts[0].enabled,parts[1].enabled]);};
            cc.tween(node).hide().call(look).show().call(look).removeSelf().start();
            manager.update(0);manager.update(1);
            var base=cc.tween(node).by(1,{n:3}), other={n:10};
            base.clone(other).start();
            manager.update(0);manager.update(1);
            var curve=[];
            if(!modern){
                cc.tween(node).flipX().blink(1,2).start();
                manager.update(0);manager.update(.1);curve.push(node.scaleX,node.opacity);
                manager.update(.3);curve.push(node.opacity);manager.update(1);curve.push(node.opacity);
            }
            return [seen,left,node.n,other.n,curve,typeof cc.Tween.prototype.flipX];
        };
    });''')
    draft = prepare(source, host_profile='cocos-2.4-registration')
    host = draft['report']['hostProfile']
    register = '\n'.join(f'V.DefineModule({json.dumps(row["packageId"])}, {row["targetClass"]}.Create());'
                         for row in host['rootFactories'])
    cs = f'''using {host['namespace']}; using V = {host['namespace']}.{host['valueAdapter']};
    public static class ActCheck {{ public static object Run() {{
        var host = {host['targetClass']}.InstallForSource();
        {'host.UseModernTweenOptions();' if modern else ''}
        {register}
        return V.CallFunction((object)V.RequireModule("acts.js",null),V.Undefined,{str(modern).lower()});
    }} }}'''
    actual = compile_check(tmp_path, {**draft['files'], 'ActCheck.cs': cs.encode()}, host['namespace'], 'ActCheck.Run()')
    assert actual == [[[False, False], [True, True]], [True], 0, 13, [] if modern else [-2, 0, 255, 200],
                      'undefined' if modern else 'function']
