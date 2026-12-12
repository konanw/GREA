function scenario(EventTarget) {
    var first=new EventTarget(),other=new EventTarget(),target={name:'receiver'},log=[];
    function callback(a,b) { log.push(this.name+':'+a+':'+b); }
    var returnOn=first.on('value',callback,target);
    first.on('value',callback,target);
    var returnOnce=first.once('value',function(a){log.push('once:'+a);});
    other.emit('value',1,2);
    first.emit('value',1,2); first.emit('value',3,4);
    var existing=first.hasEventListener('value',callback,target);
    first.off('value',callback);
    var stillTargeted=first.hasEventListener('value',callback,target);
    first.targetOff(target);
    var removed=first.hasEventListener('value');
    function late(){log.push('late');}
    function cancelled(){log.push('cancelled');}
    first.on('mutation',function(){log.push('first');first.off('mutation',cancelled);first.on('mutation',late);});
    first.on('mutation',cancelled);
    first.emit('mutation'); first.emit('mutation');
    var offCount=0;first._registerOffCallback(function(){offCount++;});
    function nested(){log.push('nested');first.emit('nested');}
    var returned=first.once('nested',nested); first.emit('nested');
    first.on(9,function(){log.push('number');});first.removeAll(9);first.emit(9);
    first.on('clear',callback,target);first.clear();
    return [returnOn===callback,typeof returnOnce,returned===nested,existing,stillTargeted,removed,
        first.hasEventListener('clear'),other.hasEventListener('value'),offCount,log];
}
