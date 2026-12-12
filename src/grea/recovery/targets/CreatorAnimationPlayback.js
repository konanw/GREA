define("grea/creator-animation",function(require,module){
    module.exports=function(cc,host,installVersion){
        var pending=[],active=new Set();
        var types={PLAY:"play",STOP:"stop",PAUSE:"pause",RESUME:"resume",LASTFRAME:"lastframe",FINISHED:"finished"};
        var wrap={Default:0,Normal:1,Reverse:36,Loop:2,LoopReverse:38,PingPong:22,PingPongReverse:54};
        function notify(state,type){if(state.owner)pending.push([state.owner,type,state]);}
        function playing(c){return Object.keys(c._nameToState).map(function(k){return c._nameToState[k];}).filter(function(s){return s.isPlaying;});}
        function wrapped(state,time,info){
            var start=state._range?state._range.min:0;
            var length=state._range?state._range.max-start:state.duration;
            var offset=time-start, iterations=length?Math.abs(offset)/length:0;
            var stopped=length?iterations>=state.repeatCount:Number.isFinite(state.repeatCount);
            if(stopped && length){
                iterations=state.repeatCount;
                offset=(iterations%1 || 1)*length*(offset>0?1:-1);
            }
            var phase=length?offset%length:0;
            if(offset>0 && phase===0)phase=length;
            if(phase<0)phase+=length;
            var cycles=Math.max(0,Math.ceil(iterations)-1);
            var reverse=((state.wrapMode&32)!==0)!==((state.wrapMode&16)!==0 && cycles%2===1);
            if(reverse)phase=length-phase;
            info=info || {};
            info.time=start+phase;
            info.ratio=state.duration?info.time/state.duration:0;
            info.direction=(reverse?-1:1)*(state.speed<0?-1:1);
            info.stopped=stopped;info.iterations=iterations;
            return info;
        }
        function pose(c,states){
            if(!states.length)return;
            var poses=states.map(function(s){return {clip:s.clip,time:wrapped(s,s.time).time,weight:s.weight};});
            host.pose(c.node,poses);
            if (methods.sampleProperties) methods.sampleProperties(c.node,poses);
        }
        function State(clip,name){
            this.clip=clip;this.name=name || clip.name;this.duration=clip.duration;
            this.speed=clip.speed===undefined?1:clip.speed;this.time=0;this.weight=1;
            this.wrapMode=clip.wrapMode || 1;
            this.delay=0;this.isPlaying=false;this.isPaused=false;this.curveLoaded=true;this.owner=null;
        }
        Object.defineProperty(State.prototype,"wrapMode",{get:function(){return this._wrap;},set:function(v){
            this._wrap=v;this.time=0;this.repeatCount=(v&2)?Infinity:1;
        }});
        Object.defineProperty(State.prototype,"delay",{get:function(){return this._delay;},set:function(v){
            this._delay=v;this._delayTime=v;
        }});
        Object.defineProperty(State.prototype,"ratio",{get:function(){return wrapped(this,this.time).ratio;}});
        State.prototype.getWrappedInfo=function(time,info){return wrapped(this,time,info);};
        State.prototype.setTime=function(t){this._firstFrame=true;this.time=Number(t)||0;};
        State.prototype.sample=function(){if(this.owner)pose(this.owner,[this]);return wrapped(this,this.time);};
        ["on","once","off"].forEach(function(method){
            State.prototype[method]=function(type,listener,target){
                return this.owner?this.owner[method](type,listener,target):null;
            };
        });
        State.prototype.emit=function(type,state){if(this.owner)pending.push([this.owner,type,state]);};
        State.prototype.play=function(){
            if(this.isPlaying){if(this.isPaused)this.resume();return;}
            this.setTime(this._range?this._range.min:0);this._delayTime=this._delay;this.isPlaying=true;this.isPaused=false;
            if(this.owner)active.add(this.owner);notify(this,"play");
        };
        State.prototype.stop=function(){if(this.isPlaying){this.isPlaying=false;this.isPaused=false;notify(this,"stop");}};
        State.prototype.pause=function(){if(this.isPlaying&&!this.isPaused){this.isPaused=true;notify(this,"pause");}};
        State.prototype.resume=function(){if(this.isPlaying&&this.isPaused){this.isPaused=false;notify(this,"resume");}};
        State.prototype.step=function(){this.play();this.pause();this._stepOnce=true;};
        function state(c,clip,name){
            name=name || clip.name;
            var prev=c._nameToState[name];if(prev)prev.stop();
            var s=new State(clip,name);s.owner=c;c._nameToState[name]=s;return s;
        }
        function init(c){
            if(c._didInit)return;
            c._nameToState=Object.create(null);c._didInit=true;
            c._clips.forEach(function(clip){if(clip)state(c,clip);});
            if(c._defaultClip&&!c._nameToState[c._defaultClip.name])state(c,c._defaultClip);
        }
        function remove(c,clip,force){
            if(!clip)return;
            if(c._defaultClip===clip){if(!force)return;c._defaultClip=null;}
            var keys=Object.keys(c._nameToState);
            for(var i=0;i<keys.length;i++){
                var s=c._nameToState[keys[i]];if(s.clip!==clip)continue;
                if(s.isPlaying&&!force)return;
                s.stop();delete c._nameToState[keys[i]];break;
            }
            c._clips=c._clips.filter(function(v){return v!==clip;});
        }
        function attach(c,spec){
            if(c._nameToState)return c;
            host.events(c);c._clips=spec.clips;c._defaultClip=spec.defaultClip;
            c.playOnLoad=spec.playOnLoad;c._didInit=false;c._nameToState=Object.create(null);
            return c;
        }
        function advance(s,dt){
            if(s._delayTime>0){s._delayTime-=dt;if(s._delayTime>0)return false;}
            var old=wrapped(s,s.time);
            if(!s._firstFrame || s._stepOnce)s.time+=dt*s.speed;
            s._firstFrame=false;s._stepOnce=false;
            var next=wrapped(s,s.time);
            if(s.repeatCount>1 && Math.floor(old.iterations)!==Math.floor(next.iterations))notify(s,"lastframe");
            return true;
        }
        function finish(s){
            if(wrapped(s,s.time).stopped){s.stop();notify(s,"finished");}
        }
        State.prototype.update=function(dt){
            if(advance(this,dt)){this.sample();finish(this);}
        };
        function tick(dt){
            Array.from(active).forEach(function(c){
                var states=playing(c);
                if(!states.length){active.delete(c);return;}
                if(!c.node.activeInHierarchy || c._enabled===false)return;
                if(c._advanceFade)c._advanceFade(dt);
                var sampling=[],advanced=[];
                playing(c).forEach(function(s){
                    if(s.isPaused&&!s._stepOnce){if(!(s._delayTime>0))sampling.push(s);return;}
                    if(advance(s,dt)){sampling.push(s);advanced.push(s);}
                });
                pose(c,sampling);
                advanced.forEach(finish);
            });
            var events=pending;pending=[];
            events.forEach(function(e){if(e[0].node.isValid)e[0].emit(e[1],e[1],e[2]);});
        }
        var methods=installVersion(cc.Animation.prototype,{init:init,state:state,playing:playing,remove:remove,pose:pose,State:State});
        cc.AnimationState=State;cc.Animation.EventType=types;cc.AnimationClip.WrapMode=wrap;
        return {attach:attach,tick:tick,start:function(c){methods.start(c);},
            suspend:function(c,paused){methods.suspend(c,paused);},
            destroy:function(c){if(c._didInit)c.stop();active.delete(c);pending=pending.filter(function(e){return e[0]!==c;});}};
    };
});
require("grea/creator-animation");
