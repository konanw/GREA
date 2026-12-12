// Link the original System.register declarations. Setters receive live namespace objects;
// declarations and subscriptions are established before executing a dependency cycle.
define("grea/creator38/modules", function(require,module) {
    module.exports = function(engine) {
        var records=Object.create(null);
        function missing(id){throw new Error('Unresolved Creator module '+id);}
        function record(id){
            if(id==='cc')return {id:id,ns:engine,done:true,linked:true,subscribers:[]};
            return records[id] || missing(id);
        }
        function resolve(id, parent) {
            if(id[0]!=='.' || records[id])return id;
            var index=parent.indexOf(':///'), prefix=index<0?'':parent.slice(0,index+4);
            var parts=parent.slice(prefix.length).split('/');parts.pop();
            id.split('/').forEach(function(part){
                if(part==='..')parts.pop();
                else if(part && part!=='.')parts.push(part);
            });
            return prefix+parts.join('/');
        }
        function declare(r) {
            if(r.linked)return;
            r.linked=true;
            function publish(key,value) {
                var changed=false;
                function set(k,v){if(!Object.prototype.hasOwnProperty.call(r.ns,k) || !Object.is(r.ns[k],v)){r.ns[k]=v;changed=true;}}
                if(typeof key==='object')Object.keys(key).forEach(function(k){set(k,key[k]);});
                else set(key,value);
                if(changed)r.subscribers.slice().forEach(function(setter){setter(r.ns);});
                return value;
            }
            var factory=r.factory;
            var body=factory(publish,{id:r.id,meta:{url:r.id},import:function(id){
                try{return Promise.resolve(execute(record(r.resolve[id] || resolve(id,r.id))));}
                catch(e){return Promise.reject(e);}
            }});
            r.execute=body.execute;
            r.deps.forEach(function(id,index){
                var child=record(id);
                declare(child);
                var setter=body.setters && body.setters[index];
                if(setter){child.subscribers.push(setter);setter(child.ns);}
            });
        }
        function execute(r){
            if(r.failed)throw r.error;
            if(r.pending)return r.pending;
            if(r.done || r.executing)return r.ns;
            declare(r);r.executing=true;
            function fail(error){r.failed=true;r.error=error;throw error;}
            function done(){r.done=true;r.executing=false;return r.ns;}
            function start(){var run=r.execute;var result=run();return result && typeof result.then==='function'?result.then(done,fail):done();}
            try {
                var waits=[];
                r.deps.forEach(function(id){var dep=record(id),result=execute(dep);if(dep.pending && !dep.done)waits.push(result);});
                if(waits.length){r.pending=Promise.all(waits).then(start,fail);return r.pending;}
                var result=start();if(!r.done)r.pending=result;return result;
            }catch(error){return fail(error);}
        }
        return {add:function(id,keys,ids,factory){
            if(records[id] || id==='cc')throw new Error('Duplicate Creator module '+id);
            var resolution=Object.create(null);
            keys.forEach(function(key,i){resolution[key]=ids[i];});
            records[id]={id:id,deps:ids,resolve:resolution,factory:factory,ns:Object.create(null),subscribers:[]};
        },run:function(id){return execute(record(id));}};
    };
});
require("grea/creator38/modules");
