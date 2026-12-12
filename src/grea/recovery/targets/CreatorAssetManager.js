define("grea/creator-assets",function(require,module){
    module.exports=function(cc,manager,downloader,types,version,manifest,readConfig,resolveType,runScript,decodeImage,installLoading,openAsset,openImage,deferCompletion,openRemoteBuffer,leases){
        deferCompletion=deferCompletion || function(fn){setTimeout(fn,0);};
        function Cache(map) {
            this._map=map || Object.create(null);
            this._count=Object.keys(this._map).length;
        }
        Cache.prototype.add=function(k,v){if(!(k in this._map))this._count++;this._map[k]=v;return v;};
        Cache.prototype.get=function(k){return this._map[k];};
        Cache.prototype.has=function(k){return k in this._map;};
        Cache.prototype.remove=function(k){var v=this._map[k];if(k in this._map){delete this._map[k];this._count--;}return v;};
        Cache.prototype.clear=function(){if(this._count){this._map=Object.create(null);this._count=0;}};
        Cache.prototype.forEach=function(fn){for(var k in this._map)fn(this._map[k],k);};
        Cache.prototype.find=function(fn){for(var k in this._map)if(fn(this._map[k],k))return this._map[k];return null;};
        Cache.prototype.destroy=function(){this._map=null;};
        function getter(obj,key,fn){Object.defineProperty(obj,key,{configurable:true,get:fn});}
        getter(Cache.prototype,"count",function(){return this._count;});
        if(version.id==="38")getter(Cache.prototype,"map",function(){return this._map;});
        var bundles=new Cache(), files=new Cache(), downloading=new Cache(), handlers=Object.create(null);
        var waiting=[], active=0, issued=0, scheduled=false;
        var typeObjects=Object.create(null);
        function ctor(name){
            if(!name)return undefined;
            if(!(name in typeObjects))typeObjects[name]=resolveType(name);
            return typeObjects[name];
        }
        function matches(info,type){return !type || info.ctor===type || !!(info.ctor && type.prototype && info.ctor.prototype instanceof type);}
        function normalize(path){return path && path.slice(0,2)==="./"?path.slice(2):path && path[0]==="/"?path.slice(1):path;}
        function Bundle(){this._config={name:"",base:"",deps:[],paths:new Cache(),assetInfos:new Cache(),scenes:new Cache()};}
        getter(Bundle.prototype,"name",function(){return this._config.name;});
        getter(Bundle.prototype,"base",function(){return this._config.base;});
        getter(Bundle.prototype,"deps",function(){return this._config.deps;});
        if(version.id==="38")getter(Bundle.prototype,"config",function(){return this._config;});
        Bundle.prototype.init=function(options){
            var c=this._config, ids=options.uuids || [], paths=options.paths || {}, scenes=options.scenes || {};
            c.name=options.name || "";c.base=options.base || "";c.deps=options.deps || [];
            c.importBase=options.importBase || "";c.nativeBase=options.nativeBase || "";
            c.assetInfos.clear();c.paths.clear();c.scenes.clear();
            var byKey=Object.create(null);
            for(var i=0;i<ids.length;i++){
                var id=ids[i], decoded=decodeId(id);
                byKey[id]=decoded;byKey[i]=decoded;c.assetInfos.add(decoded,{uuid:decoded});
            }
            function lookup(k){return c.assetInfos.get(byKey[k] || k);}
            for(var key in paths){
                var data=paths[key], entry=lookup(key);
                if(!entry)continue;
                entry.path=data[0];entry.ctor=ctor(typeof data[1]==="number"?options.types[data[1]]:data[1]);
                var group=c.paths.get(entry.path);
                if(!group)c.paths.add(entry.path,[entry]);
                else if(data.length===3)group.push(entry);
                else group.unshift(entry);
            }
            for(var url in scenes){
                var scene=lookup(scenes[url]);if(scene){scene.url=url;c.scenes.add(url,scene);}
            }
            var packs=options.packs || {}, extensionMap=options.extensionMap || {};
            for(var packId in packs){
                var packed=packs[packId].map(function(k){return byKey[k] || k;});
                var pack={uuid:packId,packs:packed,ext:".json"};
                var cconb=extensionMap[".cconb"];
                if(cconb && cconb.indexOf(packId)!==-1)pack.ext=".cconb";
                c.assetInfos.add(packId,pack);
                packed.forEach(function(id){var info=c.assetInfos.get(id);if(info){
                    if(!info.packs)info.packs=[pack];else if(packed.length===1)info.packs.unshift(pack);else info.packs.push(pack);
                }});
            }
            function pairs(list,apply){if(list)for(var j=0;j<list.length;j+=2){var info=lookup(list[j]);if(info)apply(info,list[j+1]);}}
            var versions=options.versions || {};
            pairs(versions.import,function(info,v){info.ver=v;});
            pairs(versions.native,function(info,v){info.nativeVer=v;});
            pairs(options.redirect,function(info,v){info.redirect=typeof v==="number"?c.deps[v]:v;});
            Object.keys(extensionMap).forEach(function(ext){extensionMap[ext].forEach(function(key){var info=lookup(key);if(info)info.extension=ext;});});
            bundles.add(c.name,this);
        };
        function decodeId(id){
            var parts=id.split("@"), s=parts[0];
            if(s.length!==22)return id;
            var b64="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/",hex="0123456789abcdef",raw=s.slice(0,2);
            for(var i=2;i<22;i+=2){
                var a=b64.indexOf(s[i]),b=b64.indexOf(s[i+1]);if(a<0 || b<0)return id;
                raw+=hex[a>>2]+hex[((a&3)<<2)|(b>>4)]+hex[b&15];
            }
            parts[0]=raw.slice(0,8)+"-"+raw.slice(8,12)+"-"+raw.slice(12,16)+"-"+raw.slice(16,20)+"-"+raw.slice(20);
            return parts.join("@");
        }
        Bundle.prototype.getAssetInfo=function(id){return version.missing(this._config.assetInfos.get(id));};
        Bundle.prototype.getInfoWithPath=function(path,type){
            var group=path && this._config.paths.get(normalize(path));
            if(group)for(var i=0;i<group.length;i++)if(matches(group[i],type))return group[i];
            return null;
        };
        Bundle.prototype.getDirWithPath=function(path,type,out){
            var result=out || [];path=normalize(path || "");
            if(path.slice(-1)==="/")path=path.slice(0,-1);
            this._config.paths.forEach(function(group,key){
                if(!path || key===path || key.indexOf(path+"/")===0)
                    group.forEach(function(info){if(matches(info,type))result.push(info);});
            });
            return result;
        };
        Bundle.prototype.getSceneInfo=function(name){
            if(!name.endsWith(version.sceneExtension))name+=version.sceneExtension;
            if(name[0]!=="/" && name.indexOf("db://")!==0)name="/"+name;
            return this._config.scenes.find(function(info,url){return url.endsWith(name);});
        };
        Bundle.prototype.get=function(path,type){
            var info=this.getInfoWithPath(path,type);return info?manager.assets.get(info.uuid) || null:null;
        };
        Bundle.prototype._destroy=function(){var c=this._config;c.paths.destroy();c.scenes.destroy();c.assetInfos.destroy();};

        types.Cache=Cache;types.Bundle=Bundle;types.BuiltinBundleName=version.builtin;
        manager.bundles=bundles;manager.assets=new Cache();manager._files=files;
        manager.getBundle=function(name){return version.missing(bundles.get(name));};
        manager.removeBundle=function(bundle){bundle._destroy();bundles.remove(bundle.name);};
        getter(manager,"main",function(){return manager.getBundle("main");});
        getter(manager,"resources",function(){return manager.getBundle("resources");});
        if(version.id==="24")getter(manager,"internal",function(){return manager.getBundle("internal");});
        var resources=version.id==="38"?new Bundle():null;
        getter(cc,"resources",function(){return resources || manager.getBundle("resources");});
        function install(data){
            var existing=bundles.get(data.name);if(existing)return existing;
            var bundle=resources && data.name==="resources"?resources:new Bundle();
            bundle.init(data);return bundle;
        }
        function basename(s){return s.replace(/[?#].*$/,"").replace(/\/$/,"").split("/").pop();}
        function configFor(url,options,done){
            var address=url.replace(/[?#].*$/,"").replace(/\/$/,""), name=basename(address);
            var item=manifest.configs[name], required=options.version || downloader.bundleVers[name];
            if(!item || (address!==name && address!==item.base.replace(/\/$/,"")) ||
                    (required && required!==item.version)){
                done(new Error("Bundle configuration unavailable in source package: "+url));return;
            }
            if(item.script===null){done(new Error("Bundle entry unavailable in source package: "+name));return;}
            function ready(){var data=JSON.parse(readConfig(item.resource));data.base=item.base;done(null,data);}
            var result=item.script?runScript(item.script):null;
            if(result && typeof result.then==="function")result.then(ready,done);else ready();
        }
        handlers.bundle=configFor;
        handlers.default=function(url,options,done){done(new Error("No local download handler for "+url));};
        downloader._downloaders=handlers;
        if(version.id==="38")getter(downloader,"handlers",function(){return handlers;});
        downloader.maxRetryCount=version.retries;downloader.retryInterval=2000;downloader.maxConcurrency=version.concurrency;
        downloader.maxRequestsPerFrame=version.perFrame;downloader.limited=true;downloader.appendTimeStamp=false;
        downloader.bundleVers=manifest.versions;
        function register(table,type,handler){
            if(typeof type!=="object"){table[type]=handler;return;}
            for(var ext in type){
                var owner=type, descriptor=Object.getOwnPropertyDescriptor(owner,ext);
                while(!descriptor){
                    owner=Object.getPrototypeOf(owner);
                    descriptor=Object.getOwnPropertyDescriptor(owner,ext);
                }
                Object.defineProperty(table,ext,descriptor);
            }
        };
        downloader.register=function(type,handler){register(handlers,type,handler);};
        downloader.downloadDomImage=function(url,options,done){
            if(typeof options==="function")done=options;
            var listeners={load:[],error:[]};
            var image={src:url,width:0,height:0,naturalWidth:0,naturalHeight:0,complete:false,
                addEventListener:function(type,fn){var items=listeners[type];if(items && items.indexOf(fn)<0)items.push(fn);},
                removeEventListener:function(type,fn){var items=listeners[type],i=items?items.indexOf(fn):-1;if(i>=0)items.splice(i,1);}};
            setTimeout(function(){
                var error=null, address=url.replace(/[?#].*$/,"").replace(/^\.\//,"");
                try{decodeImage(image,url,manifest.images[address]);}
                catch(e){error=e;}
                image.complete=true;
                if(done){if(error)done(error);else done(null,image);}
                var type=error?"error":"load";
                listeners[type].slice().forEach(function(fn){fn.call(image,{type:type,target:image});});
            },0);
            return image;
        };
        [".png",".jpg",".jpeg",".image"].forEach(function(ext){handlers[ext]=downloader.downloadDomImage;});

        var parsers=Object.create(null), producers=Object.create(null), parsing=new Cache(), creating=new Cache(), parsed=new Cache();
        if(openImage)[".png",".jpg",".jpeg"].forEach(function(ext){
            handlers[ext]=downloader.downloadDomImage;
            producers[ext]=function(id,data,options,end){end(null,openImage(version.imageAsset,id,data));};
        });
        if(openRemoteBuffer){
            handlers[".bin"]=function(url,options,done){
                var key=(manifest.remoteBuffers || {})[url];
                if(!key){done(new Error("Captured remote buffer unavailable: "+url));return;}
                try{done(null,openRemoteBuffer(url,key));}catch(error){done(error);}
            };
            producers[".bin"]=function(id,data,options,done){done(null,data);};
        }
        manager._parsed=parsed;
        manager.parser=manager.parser || {};
        manager.factory=manager.factory || {};
        manager.parser.register=function(type,fn){register(parsers,type,fn);};
        manager.factory.register=function(type,fn){register(producers,type,fn);};
        function isInstance(value,type){var cls=ctor(type);return typeof cls==="function" && value instanceof cls;}
        function dispatch(pending,id,done,start,finish){
            var callbacks=pending.get(id);
            if(callbacks){callbacks.push(done);return;}
            pending.add(id,[done]);
            var completed=false;
            function end(err,result){
                if(completed)return;completed=true;
                var listeners=pending.remove(id);
                finish(err,result);
                listeners.forEach(function(fn){fn(err,result);});
            }
            try{start(end);}catch(error){if(completed)throw error;end(error);}
        }
        manager.parser.parse=function(id,file,type,options,done){
            var cached=parsed.get(id), fn=parsers[type];
            if(cached){done(null,cached);return;}
            if(!fn){done(null,file);return;}
            dispatch(parsing,id,done,function(end){fn(file,options,end);},function(err,data){
                if(err)files.remove(id);
                else if(!isInstance(data,"cc.SceneAsset") && !isInstance(data,"cc.Scene"))parsed.add(id,data);
            });
        };
        producers.bundle=function(id,config,options,end){end(null,install(config));};
        manager.factory.create=function(id,data,type,options,done){
            options=options || {};
            var cached=manager.assets.get(id);
            if(cached && (version.id==="24" || !options.reloadAsset)){done(null,cached);return;}
            var fn=producers[type] || producers.default;
            if(!fn){done(new Error("No recovered asset factory for "+type));return;}
            dispatch(creating,id,done,function(end){fn(id,data,options,end);},function(err,asset){
                if(!err && isInstance(asset,"cc.Asset")){
                    asset._uuid=id;
                    if(version.id==="24" || options.cacheAsset!==false)manager.assets.add(id,asset);
                }
            });
        };
        function schedule(){
            if(scheduled)return;
            scheduled=true;setTimeout(function(){scheduled=false;issued=0;pump();},0);
        }
        function pump(){
            waiting.sort(function(a,b){return b.priority-a.priority;});
            while(waiting.length){
                var request=waiting[0];
                if(downloader.limited && (active>=request.concurrency || issued>=request.frame)){
                    if(active<request.concurrency)schedule();return;
                }
                waiting.shift();active++;issued++;schedule();
                request.invoke();
            }
        }
        downloader.download=function(id,url,type,options,done){
            var cached=files.get(id);
            if(cached){done(null,cached);return;}
            options=options || {};
            var priority=options.priority || 0, pending=downloading.get(id);
            if(pending){pending.callbacks.push(done);pending.priority=Math.max(priority,pending.priority);return;}
            var handler=handlers[type] || handlers.default;
            var tries=options.maxRetryCount===undefined?downloader.maxRetryCount:options.maxRetryCount;
            var request={priority:priority,callbacks:[done],concurrency:options.maxConcurrency===undefined?downloader.maxConcurrency:options.maxConcurrency,
                         frame:options.maxRequestsPerFrame===undefined?downloader.maxRequestsPerFrame:options.maxRequestsPerFrame};
            downloading.add(id,request);
            request.invoke=function(){
                var complete=false;
                function finish(err,data){
                    if(complete)return;complete=true;active--;
                    if(err && tries>0){tries--;setTimeout(function(){waiting.push(request);pump();},downloader.retryInterval);}
                    else {
                        downloading.remove(id);if(!err)files.add(id,data);
                        request.callbacks.forEach(function(cb){cb(err,data);});
                    }
                    if(waiting.length)schedule();
                }
                var address=downloader.appendTimeStamp?url+(url.indexOf("?")<0?"?":"&")+"_t="+Date.now():url;
                try{handler(address,options,finish);}catch(error){if(complete)throw error;finish(error);}
            };
            waiting.push(request);pump();
        };
        manager.loadBundle=function(url,options,done){
            if(typeof options==="function"){done=options;options=null;}
            options=options || {};
            var name=basename(url), bundle=bundles.get(name);
            function deliver(err,value){if(done)deferCompletion(function(){done(err,value);});}
            if(bundle){deliver(null,bundle);return;}
            options.ext="bundle";options.preset=options.preset || "bundle";options.__isNative__=true;
            downloader.download(url,url,"bundle",options,function(err,data){
                if(err){deliver(err,null);return;}
                if(!data || !data.name){deliver(new Error("Downloaded bundle has no configuration: "+url),null);return;}
                manager.factory.create(url,data,"bundle",options,deliver);
            });
        };
        if(installLoading)installLoading(cc,manager,Bundle,version,function(type){
            if(typeof type!=="function")return false;
            if(type===ctor("cc.Asset") || type.prototype instanceof ctor("cc.Asset"))return true;
            return Object.keys(typeObjects).some(function(name){return typeObjects[name]===type;});
        },openAsset,deferCompletion,leases);
        manifest.preload.forEach(function(name){
            var item=manifest.configs[name];
            if(item){if(version.id==="24" && item.script && item.script!==manifest.startup)runScript(item.script);var data=JSON.parse(readConfig(item.resource));data.base=item.base;install(data);}
        });
    };
});
require("grea/creator-assets");
