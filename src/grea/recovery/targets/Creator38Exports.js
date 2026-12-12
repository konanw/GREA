define("grea/creator38/exports",function(require,module){
    module.exports=function(registration,getWidth,getHeight){
        var api={};
        function Vec2(x,y){if(x && typeof x==='object'){this.x=x.x;this.y=x.y;}else{this.x=x||0;this.y=y||0;}}
        function Vec3(x,y,z){if(x && typeof x==='object'){this.x=x.x;this.y=x.y;this.z=x.z;}else{this.x=x||0;this.y=y||0;this.z=z||0;}}
        function Vec4(x,y,z,w){if(x && typeof x==='object'){this.x=x.x;this.y=x.y;this.z=x.z;this.w=x.w;}else{this.x=x||0;this.y=y||0;this.z=z||0;this.w=w||0;}}
        function Quat(x,y,z,w){if(x && typeof x==='object'){this.x=x.x;this.y=x.y;this.z=x.z;this.w=x.w;}else{this.x=x||0;this.y=y||0;this.z=z||0;this.w=w===undefined?1:w;}}
        function Size(w,h){if(w && typeof w==='object'){this.width=w.width;this.height=w.height;}else{this.width=w||0;this.height=h||0;}}
        Object.defineProperty(Size.prototype,'clone',{value:function(){return new Size(this.width,this.height);},writable:true,configurable:true,enumerable:false});
        function Rect(x,y,w,h){if(x && typeof x==='object'){this.x=x.x;this.y=x.y;this.width=x.width;this.height=x.height;}else{this.x=x||0;this.y=y||0;this.width=w||0;this.height=h||0;}}
        function Mat4(){
            var source=arguments[0];
            for(var i=0;i<16;i++){
                var key="m"+(i<10?"0":"")+i;
                this[key]=source && typeof source==="object" ? source[key] :
                    arguments[i]===undefined ? (i%5===0?1:0) : arguments[i];
            }
        }
        function tweenSpline(bezier, input) {
            var knots = Array.prototype.slice.call(input), points;
            function clone(v) { return new Vec3(v.x, v.y, v.z); }
            function add(a, b) { return new Vec3(a.x + b.x, a.y + b.y, a.z + b.z); }
            function sub(a, b) { return new Vec3(a.x - b.x, a.y - b.y, a.z - b.z); }
            function sample(start, end, current, ratio) {
                var n = points.length;
                var segments = bezier ? (n % 4 === 0 ? n / 4 : 0) : n - 1;
                if (segments < 1) return new Vec3();
                var elapsed = Math.min(1, Math.max(0, ratio)) * segments;
                var index = Math.floor(elapsed), t = elapsed - index;
                if (index >= segments) return clone(points[n - 1]);
                var a, b, c, d, weights;
                if (bezier) {
                    var i = index * 4, s = 1 - t;
                    a = points[i]; b = points[i + 1]; c = points[i + 2]; d = points[i + 3];
                    weights = [s*s*s, 3*t*s*s, 3*t*t*s, t*t*t];
                } else {
                    a = points[Math.max(0, index - 1)]; b = points[index];
                    c = points[index + 1]; d = points[Math.min(n - 1, index + 2)];
                    var t2 = t*t, t3 = t2*t;
                    weights = [(-t3+2*t2-t)/2, (3*t3-5*t2+2)/2, (-3*t3+4*t2+t)/2, (t3-t2)/2];
                }
                function axis(k) { return a[k]*weights[0] + b[k]*weights[1] + c[k]*weights[2] + d[k]*weights[3]; }
                return new Vec3(axis("x"), axis("y"), axis("z"));
            }
            function begin(state) {
                points = [clone(state.start)];
                var count = knots.length;
                var reverseRelative = state.relative && state.reversed;
                var origin = reverseRelative && count ? sub(state.start, knots[count - 1]) : state.start;
                for (var i = reverseRelative ? 1 : 0; i < count; i++) {
                    var point = knots[state.reversed ? count - 1 - i : i];
                    points.push(state.relative ? add(origin, point) : clone(point));
                }
                if (reverseRelative) points.push(clone(state.end));
            }
            function clear() { points = null; }
            return {value: knots.length ? knots[knots.length - 1] : new Vec3(), legacyProgress: false,
                clone: clone, add: add, sub: sub, onStart: begin, onStop: clear, onComplete: clear, progress: sample};
        }
        api.tweenProgress = {
            bezier: function() { return tweenSpline(true, arguments); },
            catmullRom: function() { return tweenSpline(false, arguments); }
        };
        Object.assign(api,{Mat4:Mat4,mat4:function(){var m=Object.create(Mat4.prototype);Mat4.apply(m,arguments);return m;},Vec2:Vec2,Vec3:Vec3,Vec4:Vec4,Quat:Quat,Size:Size,Rect:Rect,Color:registration.Color,
            v2:function(x,y){return new Vec2(x,y);},v3:function(x,y,z){return new Vec3(x,y,z);},
            v4:function(x,y,z,w){return new Vec4(x,y,z,w);},quat:function(x,y,z,w){return new Quat(x,y,z,w);},
            rect:function(x,y,w,h){return new Rect(x,y,w,h);},size:function(w,h){return new Size(w,h);},
            game:registration.game,director:registration.director,Director:registration.Director,Component:registration.Component,js:registration.js,
            Tween:registration.Tween,tween:registration.tween,easing:registration.easing,view:{},screen:{},_decorator:registration._decorator,_RF:registration._RF});
        var frames=registration._RF;
        api._RF={push:function(module,id,script,meta){frames.push(module,id,script);frames.peek().importMeta=meta;},
            pop:function(){frames.pop();},peek:function(){return frames.peek() || undefined;}};
        api.cclegacy=api;api.legacyCC=api;
        api.isDisplayStats=function(){return !!api.profiler && api.profiler.isShowingStats();};
        api.setDisplayStats=function(value){
            if(api.profiler){
                if(value)api.profiler.showStats();else api.profiler.hideStats();
                api.game.config.showFPS=!!value;
            }
        };
        Object.defineProperty(api.screen,'windowSize',{get:function(){return new Size(getWidth(),getHeight());}});
        Object.defineProperty(api.screen,'devicePixelRatio',{get:function(){return 1;}});
        return api;
    };
});
require("grea/creator38/exports");
