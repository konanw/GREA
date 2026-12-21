// What a script class that extends cc.Button inherits in Creator 2.4: touch handling and the colour, sprite and scale
// transitions. A plain cc.Button is a Unity Button and does not use any of this.
define("grea/creator24/button",function(require,module){
    module.exports=function(cc){
        var button=cc.Button, proto=button.prototype, event=cc.Node.EventType;
        var NONE=0, COLOR=1, SPRITE=2, SCALE=3;
        function scripted(self){return self.constructor!==button;}
        // Serialized values of properties with a change callback carry the _N$ prefix.
        function stored(self,name){var value=self["_N$"+name];return value===undefined?self[name]:value;}
        function put(name,value){if(!Object.prototype.hasOwnProperty.call(proto,name))
            Object.defineProperty(proto,name,{value:value,writable:true,configurable:true,enumerable:false});}
        // The package's own engine may already have put a few of these on the prototype; a plain button keeps the helpers.
        // Its life cycle is that of the Unity control: the engine's would only register its touch and scale listeners again.
        function method(name,body){
            var cycle=name==="__preload" || name==="onEnable" || name==="onDisable" || name==="update";
            var previous=!cycle && Object.prototype.hasOwnProperty.call(proto,name)?proto[name]:null;
            Object.defineProperty(proto,name,{writable:true,configurable:true,enumerable:false,value:function(a){
                if(scripted(this))return body.call(this,a);
                if(previous)return previous.apply(this,arguments);
            }});
        }
        put("duration",0.1);put("zoomScale",1.2);
        put("normalColor",cc.color(255,255,255,255));put("hoverColor",cc.color(255,255,255,255));
        put("pressedColor",cc.color(211,211,211,255));put("disabledColor",cc.color(124,124,124,255));
        ["normalSprite","pressedSprite","hoverSprite","disabledSprite"].forEach(function(name){put(name,null);});
        put("enableAutoGrayEffect",false);

        method("_getTarget",function(){return stored(this,"target") || this.node;});
        method("_getButtonState",function(){
            return !this.interactable?"disabled":this._pressed?"pressed":this._hovered?"hover":"normal";
        });
        method("_setTargetColor",function(color){
            var target=this._getTarget();
            target.opacity=color.a;target.color=cc.color(color.r,color.g,color.b,255);
        });
        method("_applyTarget",function(){
            var target=this._getTarget();
            this._sprite=target.getComponent(cc.Sprite);
            this._originalScale=cc.v2(target.scaleX,target.scaleY);
        });
        method("_resetState",function(){
            var target=this._getTarget(), kind=stored(this,"transition"), scale=this._originalScale;
            this._pressed=this._hovered=false;
            if(kind===COLOR && this.interactable)this._setTargetColor(stored(this,"normalColor"));
            else if(kind===SCALE && scale)target.setScale(scale.x,scale.y);
            this._transitionFinished=true;
        });
        method("_applyTransition",function(state){
            var target=this._getTarget(), kind=stored(this,"transition"), scale=this._originalScale;
            if(kind===COLOR){
                var next=stored(this,state+"Color");
                if(!(this.duration>0) || state==="disabled"){this._setTargetColor(next);this._transitionFinished=true;return;}
                this._from=cc.color(target.color.r,target.color.g,target.color.b,target.opacity);this._to=next;
            }else if(kind===SPRITE){
                var frame=stored(this,state+"Sprite");
                if(this._sprite && frame)this._sprite.spriteFrame=frame;
                return;
            }else if(kind===SCALE && scale){
                var zoom=state==="pressed"?this.zoomScale:1;
                this._from=cc.v2(target.scaleX,target.scaleY);this._to=cc.v2(scale.x*zoom,scale.y*zoom);
            }else return;
            this._elapsed=0;this._transitionFinished=false;
        });
        method("_updateDisabledState",function(){
            if(!this._sprite || !stored(this,"enableAutoGrayEffect"))return;
            var gray=!this.interactable && !(stored(this,"transition")===SPRITE && stored(this,"disabledSprite"));
            this._sprite.setMaterial(0,cc.Material.getBuiltinMaterial(gray?"2d-gray-sprite":"2d-sprite"));
        });
        method("_updateState",function(){
            this._shownInteractable=this.interactable;
            this._applyTransition(this._getButtonState());this._updateDisabledState();
        });
        method("_onTouchBegan",function(e){
            if(!this.interactable || !this.enabledInHierarchy)return;
            this._pressed=true;this._updateState();e.stopPropagation();
        });
        method("_onTouchMove",function(e){
            if(!this.interactable || !this.enabledInHierarchy || !this._pressed)return;
            var inside=this.node.getBoundingBoxToWorld().contains(e.touch.getLocation());
            if(inside!==(this._inside!==false)){this._inside=inside;this._applyTransition(inside?"pressed":"normal");}
            e.stopPropagation();
        });
        method("_onTouchEnded",function(e){
            if(!this.interactable || !this.enabledInHierarchy)return;
            if(this._pressed){
                cc.Component.EventHandler.emitEvents(this.clickEvents,e);
                this.node.emit("click",this);
            }
            this._pressed=false;this._inside=true;
            if(this.isValid)this._updateState();
            e.stopPropagation();
        });
        method("_onTouchCancel",function(){
            if(!this.interactable || !this.enabledInHierarchy)return;
            this._pressed=false;this._inside=true;this._updateState();
        });
        method("_onMouseMoveIn",function(){
            if(this._pressed || !this.interactable || !this.enabledInHierarchy)return;
            if(stored(this,"transition")===SPRITE && !stored(this,"hoverSprite"))return;
            if(!this._hovered){this._hovered=true;this._updateState();}
        });
        method("_onMouseMoveOut",function(){if(this._hovered){this._hovered=false;this._updateState();}});
        var bindings=[[event.TOUCH_START,"_onTouchBegan"],[event.TOUCH_MOVE,"_onTouchMove"],[event.TOUCH_END,"_onTouchEnded"],
            [event.TOUCH_CANCEL,"_onTouchCancel"],[event.MOUSE_ENTER,"_onMouseMoveIn"],[event.MOUSE_LEAVE,"_onMouseMoveOut"]];
        method("_registerNodeEvent",function(){var self=this;bindings.forEach(function(b){self.node.on(b[0],self[b[1]],self);});});
        method("_unregisterNodeEvent",function(){var self=this;bindings.forEach(function(b){self.node.off(b[0],self[b[1]],self);});});
        method("__preload",function(){this._applyTarget();this._resetState();});
        method("onEnable",function(){this._registerNodeEvent();this._updateState();});
        method("onDisable",function(){this._resetState();this._unregisterNodeEvent();});
        method("update",function(dt){
            // The engine reacts when interactable is assigned; the Unity control behind it reports the value here.
            if(this._shownInteractable!==this.interactable){if(!this.interactable)this._resetState();this._updateState();}
            if(this._transitionFinished!==false)return;
            this._elapsed+=dt;
            var part=this.duration>0?Math.min(this._elapsed/this.duration,1):1, target=this._getTarget();
            function mix(a,b){return a+(b-a)*part;}
            if(stored(this,"transition")===COLOR)this._setTargetColor(cc.color(mix(this._from.r,this._to.r),mix(this._from.g,this._to.g),
                mix(this._from.b,this._to.b),mix(this._from.a,this._to.a)));
            else target.setScale(mix(this._from.x,this._to.x),mix(this._from.y,this._to.y));
            if(part===1)this._transitionFinished=true;
        });
    };
});
require("grea/creator24/button");
