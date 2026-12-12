define("grea/creator24/animation",function(require,module){
    module.exports=function(p,api){
        var numericCurves = new WeakMap();
        function numericComponentCurves(clip) {
            if (numericCurves.has(clip)) return numericCurves.get(clip);
            var tracks = [], data = clip.curveData;
            function collect(path, body) {
                var names = path ? path.split("/") : [];
                if (names.some(function(name){return !name || name === "." || name === "..";})) return;
                var components = body && body.comps;
                Object.keys(components || {}).forEach(function(type){
                    var properties = components[type];
                    Object.keys(properties || {}).forEach(function(property){
                        var keys = properties[property];
                        if (property.indexOf(".") !== -1 || !Array.isArray(keys) || !keys.length) return;
                        if (!keys.every(function(key, index){
                            return key && Number.isFinite(key.value) && Number.isFinite(key.frame) &&
                                key.frame >= 0 && key.frame <= clip.duration + 1e-6 &&
                                (!index || key.frame > keys[index - 1].frame) &&
                                (key.curve == null || key.curve === "linear");
                        })) return;
                        tracks.push({names:names,type:type,property:property,keys:keys});
                    });
                });
            }
            if (data) {
                collect("", data);
                Object.keys(data.paths || {}).forEach(function(path){collect(path, data.paths[path]);});
            }
            numericCurves.set(clip, tracks);
            return tracks;
        }
        function sampleNumber(keys, time) {
            if (time <= keys[0].frame) return keys[0].value;
            for (var i=1; i<keys.length; i++) {
                var left=keys[i-1], right=keys[i];
                if (time < right.frame)
                    return left.value + (right.value - left.value) * (time - left.frame) / (right.frame - left.frame);
            }
            return keys[keys.length-1].value;
        }
        function sampleProperties(node, poses) {
            poses.forEach(function(pose){
                numericComponentCurves(pose.clip).forEach(function(track){
                    var target = node;
                    for (var i=0; target && i<track.names.length; i++)
                        target = target.getChildByName(track.names[i]);
                    var component = target && target.getComponent(track.type);
                    if (!component || typeof component[track.property] !== "number") return;
                    var value = sampleNumber(track.keys, pose.time);
                    if (component[track.property] !== value) component[track.property] = value;
                });
            });
        }
        function AnimationAnimator(c){this.animation=c;this.target=c.node;}
        var a=AnimationAnimator.prototype;
        Object.defineProperty(a,"isPlaying",{get:function(){return api.playing(this.animation).length>0;}});
        a.playState=function(s,t){if(!s)return;s.animator=this;s.play();if(typeof t==="number")s.setTime(t);};
        a.stopState=function(s){if(s)s.stop();};
        a.pauseState=function(s){if(s)s.pause();};
        a.resumeState=function(s){if(s)s.resume();};
        a.stopStatesExcept=function(keep){api.playing(this.animation).forEach(function(s){if(s!==keep)s.stop();});};
        a.stop=function(){this.stopStatesExcept(null);};
        a.pause=function(){api.playing(this.animation).forEach(function(s){s.pause();});};
        a.resume=function(){api.playing(this.animation).forEach(function(s){s.resume();});};
        a.sample=function(){api.pose(this.animation,api.playing(this.animation));};
        a.setStateTime=function(s,t){
            if(t!==undefined){if(s){s.setTime(t);s.sample();}}
            else api.playing(this.animation).forEach(function(state){state.setTime(s);state.sample();});
        };
        p._init=function(){if(!this._didInit){api.init(this);this._animator=new AnimationAnimator(this);}};
        Object.defineProperty(p,"defaultClip",{configurable:true,get:function(){return this._defaultClip;},set:function(){}});
        Object.defineProperty(p,"currentClip",{configurable:true,get:function(){return this._currentClip || null;},set:function(v){this._currentClip=v;}});
        p.getClips=function(){return this._clips;};
        p.getAnimationState=function(name){this._init();return this._nameToState[name] || null;};
        p.hasAnimationState=function(name){return !!this.getAnimationState(name);};
        p.playAdditive=function(name,t){
            this._init();
            var s=this.getAnimationState(name || (this._defaultClip&&this._defaultClip.name));
            if(s){this.enabled=true;
                if(s.isPaused)this._animator.resumeState(s);
                else{if(s.isPlaying)s.stop();this._animator.playState(s,t);}
                this._currentClip=s.clip;
            }
            return s;
        };
        p.play=function(name,t){var s=this.playAdditive(name,t);this._animator.stopStatesExcept(s);return s;};
        p.stop=function(name){if(this._didInit){if(name)this._animator.stopState(this._nameToState[name]);else this._animator.stop();}};
        p.pause=function(name){if(this._didInit){if(name)this._animator.pauseState(this._nameToState[name]);else{this.enabled=false;this._animator.pause();}}};
        p.resume=function(name){if(this._didInit){if(name)this._animator.resumeState(this._nameToState[name]);else{this.enabled=true;this._animator.resume();}}};
        p.setCurrentTime=function(t,name){this._init();if(name)this._animator.setStateTime(this.getAnimationState(name),t);else this._animator.setStateTime(t);};
        p.sample=function(name){this._init();if(name){var s=this.getAnimationState(name);if(s)s.sample();}else this._animator.sample();};
        p.addClip=function(clip,name){if(!clip)return;this._init();
            if(this._clips.indexOf(clip)<0)this._clips.push(clip);
            var old=this._nameToState[name || clip.name];
            if(old){if(old.clip===clip)return old;this._clips=this._clips.filter(function(v){return v!==old.clip;});}
            return api.state(this,clip,name);
        };
        p.removeClip=function(clip,force){this._init();api.remove(this,clip,force);};
        return {sampleProperties:sampleProperties,
                start:function(c){if(c.playOnLoad&&c._defaultClip&&!(c._animator&&c._animator.isPlaying))c.play();},
                suspend:function(c,paused){if(c._animator){if(paused)c._animator.pause();else c._animator.resume();}}};
    };
});
require("grea/creator24/animation");
