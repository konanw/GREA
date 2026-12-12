define("grea/creator-asset-loading",function(require,module){
    // leases: the host's count of what this cache holds ({hold, letGo}); absent, the cache keeps no count.
    module.exports=function(cc,manager,Bundle,version,isAssetType,openAsset,deferCompletion,leases){
        var single=manager.assets, prepared=new Map(), deps=new Map(), owners=new Map();
        var loader=cc.loader || (cc.loader={}), defaultProgress=null;
        if(version.installEffects && cc.EffectAsset)version.installEffects(cc.EffectAsset);
        Object.defineProperty(loader,"onProgress",{configurable:true,
            get:version.id==="24"?function(){return defaultProgress;}:undefined,
            set:function(callback){defaultProgress=callback;}});
        function parameters(options,progress,done){
            if(typeof options==="function"){done=progress || options;progress=progress?options:null;options=null;}
            else if(done===undefined){done=progress;progress=null;}
            return {options:options || {},progress:progress || defaultProgress,done:done};
        }
        function loadArgs(type,progress,done){
            if(done===undefined){
                var typed=isAssetType(type);
                if(progress){done=progress;if(typed)progress=null;}
                else if(progress===undefined && !typed){done=type;type=null;progress=null;}
                if(progress!==undefined && !typed){progress=type;type=null;}
            }
            return {type:type,progress:progress,done:done};
        }
        function touch(bundle,info){
            var seen=Object.create(null);
            while(info && info.redirect){
                if(seen[bundle.name])throw new Error("Circular bundle redirect for "+info.uuid);
                seen[bundle.name]=true;bundle=manager.getBundle(info.redirect);
                if(!bundle)throw new Error("Redirect bundle is not loaded: "+info.redirect);
                info=bundle.getAssetInfo(info.uuid);
            }
            if(!info || !bundle)throw new Error("Source asset identity was not found");
            return {uuid:info.uuid,config:bundle.config || bundle._config,info:info,bundle:bundle.name,
                    isNative:false,content:null,file:null};
        }
        function locate(request,options){
            var q=typeof request==="string"?{}:request;
            if(!q)throw new Error("Invalid asset request");
            var kind=options.__requestType__ || "uuid",value=request;
            if(typeof request!=="string"){
                var keys=["uuid","path","dir","scene","url"];
                for(var k=0;k<keys.length;k++)if(q[keys[k]]!==undefined){kind=keys[k];value=q[kind];break;}
            }
            var name=q.bundle || options.bundle, b=name?manager.getBundle(name):null;
            var type=q.type || options.type;
            if(kind==="url")return [{url:value,uuid:value,ext:q.ext || options.ext,isNative:true}];
            if(kind==="uuid" && !b && !name)b=manager.bundles.find(function(v){return !!v.getAssetInfo(value);});
            if(!b && !name)b=manager.resources;
            if(!b)throw new Error("Bundle unavailable for "+value+(name?" ("+name+")":""));
            if(kind==="dir")return b.getDirWithPath(value,type).map(function(i){return touch(b,i);});
            var info=kind==="path"?b.getInfoWithPath(value,type):kind==="scene"?b.getSceneInfo(value):b.getAssetInfo(value);
            if(!info)throw new Error("Asset not found in bundle "+b.name+": "+value);
            return [touch(b,info)];
        }
        function readUrl(url,options,done){
            var ext=options.ext || (url.split(/[?#]/)[0].match(/\.[^./]+$/) || [""])[0];
            manager.downloader.download(url,url,ext,options,function(err,file){
                if(err){done(err);return;}
                manager.parser.parse(url,file,ext,options,done);
            });
        }
        function dependency(bundle,uuid){
            var cached=single.get(uuid);
            if(cached)return cached;
            var item=locate({uuid:uuid,bundle:bundle},{})[0];
            var asset=openAsset(item.bundle,item.uuid,false);
            single.add(item.uuid,asset);
            bindAsset(asset,item);
            remember(asset,item.uuid);
            if(leases)leases.hold(asset);
            return asset;
        }
        function bindAsset(asset,item){
            if(version.installEffects && cc.EffectAsset && asset instanceof cc.EffectAsset)cc.EffectAsset.register(asset);
            if(asset.__sourceTexture){
                var texture=function(){return dependency(item.bundle,asset.__sourceTexture);};
                asset.getTexture=texture;
                Object.defineProperty(asset,"texture",{configurable:true,get:texture});
            }
            var frames=asset.__sourceFrames;
            if(frames){
                if(version.id==="38"){
                    var frameMap=Object.create(null);
                    Object.keys(frames).forEach(function(key){Object.defineProperty(frameMap,key,{enumerable:true,configurable:true,
                        get:function(){var value=dependency(item.bundle,frames[key]);Object.defineProperty(frameMap,key,{value:value,writable:true,enumerable:true,configurable:true});return value;},
                        set:function(value){Object.defineProperty(frameMap,key,{value:value,writable:true,enumerable:true,configurable:true});}});});
                    asset.spriteFrames=frameMap;
                    Object.defineProperty(asset,"spriteFrameKeys",{configurable:true,get:function(){return Object.keys(this.spriteFrames);}});
                    asset.getSpriteFrame=function(key){var value=this.spriteFrames[key];if(value && !value.name)value.name=key;return value || null;};
                    asset.getSpriteFrames=function(){var map=this.spriteFrames;return Object.keys(map).map(function(key){return map[key];});};
                    asset.isFrameIn=function(key){return !!this.spriteFrames[key];};
                    asset.getTexture=function(){var keys=Object.keys(this.spriteFrames),frame=keys.length?this.spriteFrames[keys[0]]:null;return frame?frame.texture:null;};
                }else{
                    asset.getSpriteFrame=function(key){return frames[key]?dependency(item.bundle,frames[key]):null;};
                    asset.getSpriteFrames=function(){return Object.keys(frames).map(function(k){return asset.getSpriteFrame(k);});};
                    asset.getTexture=function(){var keys=Object.keys(frames);return keys.length?asset.getSpriteFrame(keys[0]).getTexture():null;};
                }
            }
            var dec=asset.decRef;
            if(dec)asset.decRef=function(autoRelease){
                dec.call(this);
                if(!this.refCount && autoRelease!==false)setTimeout(function(){release(asset,false,new Set());},0);
                return this;
            };
        }
        function remember(asset,id){
            var links=asset.__sourceDependencies || [];
            deps.set(id,links);
            links.forEach(function(child){owners.set(child,(owners.get(child) || 0)+1);});
        }
        function release(asset,force,seen){
            if(!asset)return;
            var id=asset._uuid;
            if(!id || single.get(id)!==asset || seen.has(id))return;
            if(!force && (asset.refCount>0 || owners.get(id)>0))return;
            seen.add(id);single.remove(id);if(leases)leases.letGo(asset);manager._files.remove(id);manager._parsed.remove(id);prepared.delete(id);
            if(version.installEffects && cc.EffectAsset && asset instanceof cc.EffectAsset)cc.EffectAsset.remove(asset);
            asset._objFlags=(asset._objFlags || 0)|1;
            var links=deps.get(id) || [];deps.delete(id);
            links.forEach(function(child){
                var n=(owners.get(child) || 1)-1;
                if(n>0)owners.set(child,n);else owners.delete(child);
                release(single.get(child),false,seen);
            });
        }
        function read(item,preload,options,done){
            var id=item.uuid, cached=single.get(id);
            if(item.isNative){
                if(preload){manager.downloader.download(id,item.url,item.ext || options.ext,options,function(e,f){item.file=f;done(e,item);});}
                else readUrl(item.url,Object.assign({},options,{ext:item.ext || options.ext}),done);
                return;
            }
            var value;
            try {
                if(preload){
                    if(!prepared.has(id))prepared.set(id,openAsset(item.bundle,id,true));
                    item.file=prepared.get(id);value=item;
                }else if(cached && !options.reloadAsset){
                    value=cached;
                }else{
                    value=openAsset(item.bundle,id,false,prepared.get(id));
                    if(!value)throw new Error("Native asset unavailable: "+item.bundle+"/"+id);
                    bindAsset(value,item);
                    if(!value.scene && options.cacheAsset!==false){
                        if(cached)release(cached,true,new Set());
                        single.add(id,value);remember(value,id);if(leases)leases.hold(value);
                    }
                    prepared.delete(id);
                }
            }catch(err){done(err);return;}
            done(null,value);
        }
        function deliver(callback,error,value){
            if(!callback)return;
            var held=[];
            function retain(asset){if(asset instanceof cc.Asset)held.push(asset.addRef());}
            if(Array.isArray(value))value.forEach(retain);else retain(value);
            deferCompletion(function(){
                held.forEach(function(asset){asset.decRef(false);});
                callback(error,value);
            });
        }
        function submit(requests,options,progress,done,preload){
            var args=parameters(options,progress,done);options=args.options;
            setTimeout(function(){
                var items=[];
                try {
                    (Array.isArray(requests)?requests:[requests]).forEach(function(query){
                        items=items.concat(locate(query,options));
                    });
                }catch(error){deliver(args.done,error);return;}
                var results=[],cursor=0;
                function next(){
                    if(cursor===items.length){
                        var array=preload || options.__outputAsArray__ || results.length!==1;
                        deliver(args.done,null,array?results:results[0]);return;
                    }
                    var item=items[cursor];
                    read(item,preload,options,function(err,result){
                        if(err){deliver(args.done,err);return;}
                        results.push(result);cursor++;
                        if(args.progress)args.progress(cursor,items.length,item);
                        if(cursor%16===0)setTimeout(next,0);else next();
                    });
                }
                next();
            },0);
        }
        manager.loadAny=function(req,options,progress,done){submit(req,options,progress,done,false);};
        manager.preloadAny=function(req,options,progress,done){submit(req,options,progress,done,true);};
        manager.loadRemote=function(url,options,done){
            var a=parameters(options,done), complete=a.done || function(){};
            var cached=single.get(url);
            if(cached && !a.options.reloadAsset){deliver(complete,null,cached);return;}
            a.options.__isNative__=true;a.options.preset=a.options.preset || "remote";
            manager.loadAny({url:url},a.options,null,function(err,data){
                if(err){complete(err,null);return;}
                var ext=a.options.ext || (url.split(/[?#]/)[0].match(/\.[^./]+$/) || [""])[0];
                manager.factory.create(url,data,ext,a.options,complete);
            });
        };
        ["load","preload","loadDir","preloadDir"].forEach(function(method){
            var dir=method.endsWith("Dir"),pre=method.indexOf("preload")===0;
            Bundle.prototype[method]=function(path,type,progress,done){
                var a=loadArgs(type,progress,done);
                manager[pre?"preloadAny":"loadAny"](path,{__requestType__:dir?"dir":"path",bundle:this.name,
                    type:a.type,__outputAsArray__:dir || Array.isArray(path)},a.progress,a.done);
            };
        });
        ["loadScene","preloadScene"].forEach(function(method){
            Bundle.prototype[method]=function(name,options,progress,done){
                var a=parameters(options,progress,done),pre=method==="preloadScene";
                a.options.bundle=this.name;if(!pre)a.options.preset=a.options.preset || "scene";
                manager[pre?"preloadAny":"loadAny"]({scene:name},a.options,a.progress,function(err,sceneAsset){
                    if(!a.done)return;
                    if(err || pre){a.done(err);return;}
                    if(!sceneAsset || !sceneAsset.scene){a.done(new Error("Asset is not a scene: "+name));return;}
                    version.finishScene(sceneAsset.scene,sceneAsset);
                    a.done(null,sceneAsset);
                });
            };
        });
        Bundle.prototype.get=function(path,type){
            var info=this.getInfoWithPath(path,type);
            return version.missing(info?single.get(info.uuid):undefined);
        };
        function releaseMembers(bundle,force){
            var assets=[];
            single.forEach(function(asset,id){
                var info=bundle?bundle.getAssetInfo(id):null;
                if(!bundle || (info && !info.redirect))assets.push(asset);
            });
            assets.forEach(function(asset){release(asset,force,new Set());});
        }
        Bundle.prototype.release=function(path,type){manager.releaseAsset(this.get(path,type));};
        Bundle.prototype.releaseAll=function(){releaseMembers(this,true);};
        Bundle.prototype.releaseUnusedAssets=function(){releaseMembers(this,false);};
        manager.releaseAsset=function(asset){release(asset,true,new Set());};
        manager.releaseAll=function(){releaseMembers(null,true);};
        manager.releaseUnusedAssets=function(){releaseMembers(null,false);};
        function resourcePath(path,type){
            var ext=path.match(/(\.[^./?\\]*)(\?.*)?$/);
            return ext && (version.id==="24" || !cc.resources.getInfoWithPath(path,type)) ? path.slice(0,-ext[1].length) : path;
        }
        loader.loadRes=function(path,type,progress,done){
            var a=loadArgs(type,progress,done);
            cc.resources.load(resourcePath(path,a.type),a.type,a.progress,a.done);
        };
        loader.loadResArray=function(paths,type,progress,done){
            var a=loadArgs(type,progress,done);
            paths.forEach(function(path,i){paths[i]=resourcePath(path,a.type);});
            cc.resources.load(paths,a.type,a.progress,a.done);
        };
        loader.loadResDir=function(dir,type,progress,done){
            var a=loadArgs(type,progress,done);
            cc.resources.loadDir(dir,a.type,a.progress,function(err,assets){
                if(a.done)a.done(err,assets,err?[]:cc.resources.getDirWithPath(dir,a.type).map(function(info){return info.path;}));
            });
        };
        loader.getItem=function(id){return single.has(id)?{content:single.get(id)}:null;};
        loader.getRes=function(path,type){return single.has(path)?single.get(path):cc.resources.get(path,type);};
        loader.getResCount=function(){return single.count;};
        loader.releaseRes=function(path,type){cc.resources.release(path,type);};
        loader.releaseAsset=manager.releaseAsset;
        loader.releaseAll=manager.releaseAll;
    };
});
require("grea/creator-asset-loading");
