define("grea/creator38/animation",function(require,module){
    module.exports=function(p,api){
        var state=api.State.prototype;
        Object.defineProperty(state,"length",{get:function(){return this.duration;}});
        Object.defineProperty(state,"current",{get:function(){return this.getWrappedInfo(this.time).time;}});
        Object.defineProperty(state,"isMotionless",{get:function(){return !this.isPlaying || this.isPaused;}});
        Object.defineProperty(state,"playbackRange",{get:function(){return this._range || {min:0,max:this.duration};},set:function(range){
            if(range.max<range.min)throw new RangeError("Invalid AnimationState playbackRange");
            this._range={min:Math.max(0,range.min),max:Math.min(this.duration,range.max)};
            this.setTime(0);
        }});
        p.getState=function(name){api.init(this);return this._nameToState[name] || null;};
        p.createState=function(clip,name){api.init(this);return api.state(this,clip,name);};
        p.removeState=function(name){api.init(this);var s=this._nameToState[name];if(s){s.stop();delete this._nameToState[name];}};
        Object.defineProperty(p,"clips",{configurable:true,get:function(){return this._clips;},set:function(clips){
            api.init(this);this.stop();this._nameToState=Object.create(null);this._clips=clips;
            var c=this;clips.forEach(function(clip){if(clip)api.state(c,clip);});
            if(clips.indexOf(this._defaultClip)<0)this._defaultClip=null;
        }});
        Object.defineProperty(p,"defaultClip",{configurable:true,get:function(){return this._defaultClip;},set:function(clip){
            this._defaultClip=clip;if(clip&&this._clips.indexOf(clip)<0)this.addClip(clip);
        }});
        p.addClip=function(clip,name){if(this._clips.indexOf(clip)<0)this._clips.push(clip);return this.createState(clip,name);};
        p.removeClip=function(clip,force){api.init(this);api.remove(this,clip,force);};
        p.play=function(name){this._hasBeenPlayed=true;var clip=this._defaultClip;if(name || clip)this.crossFade(name || clip.name,0);};
        p.crossFade=function(name,duration){
            this._hasBeenPlayed=true;var to=this.getState(name);if(!to)return;
            var current=api.playing(this),length=current.length?(duration===undefined?.3:Math.max(0,duration)):0;
            if(!to.isPlaying || length===0){if(to.isPlaying)to.stop();to.play();}
            if(!length){current.forEach(function(s){if(s!==to)s.stop();});to.weight=1;this._advanceFade=null;return;}
            if(current.indexOf(to)<0){to.weight=0;current.push(to);}
            var weights=current.map(function(s){return s.weight;}),elapsed=0;
            this._advanceFade=function(dt){if(this._fadePaused)return;elapsed+=dt;var ratio=Math.min(1,elapsed/length);
                current.forEach(function(s,i){s.weight=weights[i]*(1-ratio)+(s===to?ratio:0);if(ratio===1&&s!==to)s.stop();});
                if(ratio===1)this._advanceFade=null;
            };
        };
        p.pause=function(){this._fadePaused=true;api.playing(this).forEach(function(s){s.pause();});};
        p.resume=function(){this._fadePaused=false;api.playing(this).forEach(function(s){s.resume();});};
        p.stop=function(){this._advanceFade=null;this._fadePaused=false;api.playing(this).forEach(function(s){s.stop();});};
        return {start:function(c){if(c.playOnLoad&&c._defaultClip&&!c._hasBeenPlayed)c.play();},
                suspend:function(c,paused){if(paused)c.pause();else c.resume();}};
    };
});
require("grea/creator38/animation");
