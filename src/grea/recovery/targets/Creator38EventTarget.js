// Creator 3 event targets keep their own callback tables and allow listeners to
// be removed or added while an event is being dispatched.
define("grea/creator38/event-target", function(require,module) {
    module.exports = function(cc) {
        function EventTarget() { this._callbackTable=Object.create(null); this._offCallback=undefined; }
        function cancel(group,index) {
            if(group.invoking) group.items[index]=null;
            else { group.items[index]=group.items[group.items.length-1]; group.items.pop(); }
        }
        EventTarget.prototype.on=function(type,callback,target,once) {
            if(!this.hasEventListener(type,callback,target)) {
                var group=this._callbackTable[type];
                if(!group) group=this._callbackTable[type]={items:[],invoking:false};
                group.items.push({callback:callback || function(){},target:target,once:!!once});
            }
            return callback;
        };
        EventTarget.prototype.once=function(type,callback,target) { return this.on(type,callback,target,true); };
        EventTarget.prototype.hasEventListener=function(type,callback,target) {
            var group=this._callbackTable[type];
            if(!group) return false;
            for(var i=0;i<group.items.length;i++) {
                var item=group.items[i];
                if(item && (!callback || (item.callback===callback && item.target===target))) return true;
            }
            return false;
        };
        EventTarget.prototype.removeAll=function(typeOrTarget) {
            var kind=typeof typeOrTarget,group,i,item;
            if(kind==='string' || kind==='number') {
                group=this._callbackTable[typeOrTarget];
                if(group) {
                    if(group.invoking) for(i=0;i<group.items.length;i++) group.items[i]=null;
                    else delete this._callbackTable[typeOrTarget];
                }
            } else if(typeOrTarget) {
                for(var key in this._callbackTable) {
                    group=this._callbackTable[key];
                    for(i=0;i<group.items.length;i++) {
                        item=group.items[i];
                        if(item && item.target===typeOrTarget) { cancel(group,i); if(!group.invoking)i--; }
                    }
                }
            }
        };
        EventTarget.prototype.targetOff=function(target) { this.removeAll(target); };
        EventTarget.prototype.off=function(type,callback,target) {
            var group=this._callbackTable[type];
            if(group) {
                if(callback) {
                    for(var i=0;i<group.items.length;i++) {
                        var item=group.items[i];
                        if(item && item.callback===callback && item.target===target) { cancel(group,i); break; }
                    }
                } else this.removeAll(type);
            }
            if(this._offCallback!=null) this._offCallback.call(this);
        };
        EventTarget.prototype.emit=function(type,a,b,c,d,e) {
            var group=this._callbackTable[type];
            if(!group) return;
            var outer=!group.invoking; group.invoking=true;
            var items=group.items,length=items.length;
            for(var i=0;i<length;i++) {
                var item=items[i];
                if(item) {
                    var callback=item.callback,target=item.target;
                    if(item.once) this.off(type,callback,target);
                    callback.apply(target || undefined,[a,b,c,d,e]);
                }
            }
            if(outer) {
                group.invoking=false;
                for(var j=items.length-1;j>=0;j--) if(!items[j]) cancel(group,j);
            }
        };
        EventTarget.prototype.clear=function() {
            for(var key in this._callbackTable) {
                var group=this._callbackTable[key];
                for(var i=0;i<group.items.length;i++) group.items[i]=null;
                group.items.length=0; group.invoking=false; delete this._callbackTable[key];
            }
        };
        EventTarget.prototype._registerOffCallback=function(callback) { this._offCallback=callback; };
        cc.EventTarget=EventTarget;
    };
});
require("grea/creator38/event-target");
