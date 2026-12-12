define("grea/creator24/assets",function(require,module){
    module.exports={sceneExtension:".fire",id:"24",retries:3,concurrency:6,perFrame:6,
        imageAsset:"cc.Texture2D",
        finishScene:function(scene,asset){scene._id=asset._uuid;scene._name=asset._name;},
        missing:function(value){return value;},
        builtin:{MAIN:"main",INTERNAL:"internal",RESOURCES:"resources",START_SCENE:"start-scene"}};
});
require("grea/creator24/assets");
