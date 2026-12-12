define("grea/creator38/assets",function(require,module){
    function Downloader(){}
    function Parser(){}
    function linkSingleton(type,instance,members){
        Object.setPrototypeOf(type.prototype,Object.getPrototypeOf(instance));
        Object.setPrototypeOf(instance,type.prototype);
        members.forEach(function(key){
            var descriptor=Object.getOwnPropertyDescriptor(instance,key);
            if(descriptor){
                Object.defineProperty(type.prototype,key,descriptor);
                if(descriptor.configurable)delete instance[key];
            }
        });
        Object.defineProperty(type,"instance",{get:function(){return instance;}});
        return type;
    }
    module.exports={sceneExtension:".scene",id:"38",retries:3,concurrency:15,perFrame:15,
        imageAsset:"cc.ImageAsset",
        installEffects:function(type){
            var effects=Object.create(null),layoutValid=true;
            type.register=function(asset){effects[asset.name]=asset;layoutValid=false;};
            type.getAll=function(){return effects;};
            type.get=function(key){
                if(effects[key])return effects[key];
                for(var name in effects)if(effects[name]._uuid===key)return effects[name];
                return null;
            };
            type.remove=function(value){
                if(typeof value!=="string"){
                    if(value && effects[value.name]===value)delete effects[value.name];
                    return;
                }
                if(effects[value]){delete effects[value];return;}
                for(var name in effects)if(effects[name]._uuid===value){delete effects[name];return;}
            };
            type.isLayoutValid=function(){return layoutValid;};
            type.setLayoutValid=function(){layoutValid=true;};
        },
        finishScene:function(scene,asset){scene.id=asset._uuid;scene.name=asset.name;},
        missing:function(value){return value || null;},
        linkServices:function(cc){
            cc.AssetManager.Downloader=linkSingleton(Downloader,cc.assetManager.downloader,["register","download","handlers"]);
            cc.AssetManager.Parser=linkSingleton(Parser,cc.assetManager.parser,["register","parse"]);
        },
        builtin:{MAIN:"main",INTERNAL:"internal",RESOURCES:"resources",START_SCENE:"start-scene"}};
});
require("grea/creator38/assets");
