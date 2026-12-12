// Unity supplies the framebuffer dimensions and applies the resulting projection to the source canvas.
define("grea/creator-viewport", function (require, module) {
    module.exports = function (cc, view, creator38, frameWidth, frameHeight, nativeProjection) {
        var frame = cc.size(frameWidth, frameHeight);
        var design = cc.size(frameWidth, frameHeight);
        var viewport = cc.rect(0, 0, frameWidth, frameHeight);
        var visible = cc.rect(0, 0, frameWidth, frameHeight);
        var chosen, configured = false, resizeCallback = null;
        var points = {}, winSize = cc.size(frameWidth, frameHeight);
        function put(object, name, value) {
            Object.defineProperty(object, name, {value:value, writable:true, configurable:true, enumerable:true});
        }
        function point(name, x, y) {
            if (!points[name]) points[name] = cc.v2(x, y);
            points[name].x = x;
            points[name].y = y;
        }
        function publish() {
            winSize.width = points.width = visible.width;
            winSize.height = points.height = visible.height;
            var x = visible.x, y = visible.y, w = visible.width, h = visible.height;
            point('topLeft',x,y+h); point('topRight',x+w,y+h); point('top',x+w/2,y+h);
            point('bottomLeft',x,y); point('bottomRight',x+w,y); point('bottom',x+w/2,y);
            point('center',x+w/2,y+h/2); point('left',x,y+h/2); point('right',x+w,y+h/2);
            nativeProjection(view._scaleX, view._scaleY, viewport.x, viewport.y, viewport.width, viewport.height);
        }
        function Content(mode) { this.mode = mode; }
        Content.prototype.apply = function (v, d) {
            var sx = frame.width / d.width, sy = frame.height / d.height;
            var w = frame.width, h = frame.height;
            if (this.mode === 1 || this.mode === 2) {
                sx = sy = this.mode === 1 ? Math.max(sx,sy) : Math.min(sx,sy);
                w = d.width*sx; h = d.height*sy;
            } else if (this.mode === 3) sx = sy;
            else if (this.mode === 4) sy = sx;
            if (Math.abs(frame.width-w)<2) w=frame.width;
            if (Math.abs(frame.height-h)<2) h=frame.height;
            var x=(frame.width-w)/2, y=(frame.height-h)/2;
            return {scale:[sx,sy], viewport:cc.rect(creator38?Math.round(x):x,creator38?Math.round(y):y,w,h)};
        };
        function Policy(container, content) {
            this._containerStrategy=container; this._contentStrategy=content;
        }
        Policy.prototype.setContainerStrategy = function (value) { if (value && typeof value.apply==='function') this._containerStrategy=value; };
        Policy.prototype.setContentStrategy = function (value) { if (value && typeof value.apply==='function') this._contentStrategy=value; };
        Policy.prototype.preApply = function (v) {
            var a=this._containerStrategy,b=this._contentStrategy;
            if(a && a.preApply) a.preApply(v);
            if(b && b.preApply) b.preApply(v);
        };
        Policy.prototype.postApply = function (v) {
            var a=this._containerStrategy,b=this._contentStrategy;
            if(a && a.postApply) a.postApply(v);
            if(b && b.postApply) b.postApply(v);
        };
        Policy.prototype.apply = function (v,d) {
            if(this._containerStrategy) this._containerStrategy.apply(v,d);
            return this._contentStrategy.apply(v,d);
        };
        Object.defineProperty(Policy.prototype,'canvasSize',{get:function(){return cc.v2(frame.width,frame.height);}});
        var policies=[], names=['EXACT_FIT','NO_BORDER','SHOW_ALL','FIXED_HEIGHT','FIXED_WIDTH'];
        names.forEach(function(name,i){Policy[name]=i; Content[name]=new Content(i); policies[i]=new Policy(null,Content[name]);});
        Policy.UNKNOWN=5;
        put(cc,'ResolutionPolicy',Policy);
        put(cc,'ContentStrategy',Content);
        put(cc,'visibleRect',points);put(cc,'winSize',winSize);
        put(view,'_designResolutionSize',design);put(view,'_viewportRect',viewport);put(view,'_visibleRect',visible);
        put(view,'_frameSize',frame);put(view,'_scaleX',1);put(view,'_scaleY',1);put(view,'_devicePixelRatio',1);put(view,'_isRotated',false);
        function choose(policy) {
            if (policy instanceof Policy) chosen=policy;
            else if (typeof policy==='number' && policies[policy]) chosen=policies[policy];
        }
        function apply(w,h,policy) {
            if (!(w>0 && h>0)) return;
            choose(policy);
            if (!chosen) return;
            chosen.preApply(view);
            design.width=w; design.height=h; configured=true;
            var result=chosen.apply(view,design), rect=result.viewport;
            if(result.scale && result.scale.length===2){view._scaleX=result.scale[0];view._scaleY=result.scale[1];}
            if(rect){viewport.x=rect.x;viewport.y=rect.y;viewport.width=rect.width;viewport.height=rect.height;
                visible.x=visible.y=0;visible.width=rect.width/view._scaleX;visible.height=rect.height/view._scaleY;}
            chosen.postApply(view);publish();view.emit('design-resolution-changed');
        }
        var methods = {
            setDesignResolutionSize:apply, setRealPixelResolution:apply,
            getDesignResolutionSize:function(){return cc.size(design.width,design.height);},
            getResolutionPolicy:function(){return chosen;},
            setResolutionPolicy:function(policy){choose(policy);if(creator38)apply(design.width,design.height,chosen);},
            getFrameSize:function(){return cc.size(frame.width,frame.height);},
            getCanvasSize:function(){return cc.size(frame.width,frame.height);},
            getViewportRect:function(){return viewport;},
            getVisibleSize:function(){return cc.size(visible.width,visible.height);},
            getVisibleSizeInPixel:function(){return cc.size(visible.width*view._scaleX,visible.height*view._scaleY);},
            getVisibleOrigin:function(){return cc.v2(visible.x,visible.y);},
            getVisibleOriginInPixel:function(){return cc.v2(visible.x*view._scaleX,visible.y*view._scaleY);},
            getScaleX:function(){return view._scaleX;},getScaleY:function(){return view._scaleY;},
            getDevicePixelRatio:function(){return view._devicePixelRatio;},
            setResizeCallback:function(fn){if(fn==null || typeof fn==='function')resizeCallback=fn;}
        };
        Object.keys(methods).forEach(function(name){put(view,name,methods[name]);});
        chosen=creator38?policies[2]:null;
        publish();
        return function resize(w,h){
            if(w===frame.width && h===frame.height)return;
            frame.width=w;frame.height=h;
            if(configured)apply(design.width,design.height,chosen);
            else {design.width=visible.width=viewport.width=w;design.height=visible.height=viewport.height=h;publish();}
            view.emit('canvas-resize');
            if(resizeCallback)resizeCallback();
        };
    };
});
require("grea/creator-viewport");
