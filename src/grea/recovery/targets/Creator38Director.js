// Follow the Creator director's asynchronous bundle lookup and scene callbacks.
define("grea/creator38/director", function(require, module) {
    module.exports = function(cc, enter) {
        var director=cc.director, loading="";
        director.runSceneImmediate=function(asset, onUnloaded, onLaunched) {
            var scene=asset && asset.scene ? asset.scene : asset;
            enter(scene, onUnloaded);
            if(typeof onLaunched==="function")onLaunched(null, scene);
            director.emit("director_after_scene_launch", scene);
        };
        director.loadScene=function(name, onLaunched, onUnloaded) {
            if(loading){console.warn("loadScene: Cannot load '"+name+"' while '"+loading+"' is loading.");return false;}
            var bundle=cc.assetManager.bundles.find(function(item){return !!item.getSceneInfo(name);});
            if(!bundle){console.error("loadScene: Scene not found in a loaded bundle: "+name);return false;}
            director.emit("director_before_scene_loading", name);
            loading=name;
            bundle.loadScene(name,function(error, asset){
                loading="";
                if(error){console.error(error);if(typeof onLaunched==="function")onLaunched(error);return;}
                director.runSceneImmediate(asset,onUnloaded,onLaunched);
            });
            return true;
        };
    };
});
require("grea/creator38/director");
