System.register("entry", ["cc"], function (out) {
    var cc;
    return {
        setters: [function (value) { cc = value; }],
        execute: function () {
            var scene = new cc.Scene("source scene");
            var canvas = new cc.Node("source canvas");
            var button = new cc.Node("source button");
            scene.addChild(canvas);
            canvas.addComponent(cc.UITransform).setContentSize(200, 200);
            canvas.addComponent(cc.Canvas);
            canvas.addChild(button);
            button.addComponent(cc.UITransform).setContentSize(100, 100);
            button.addComponent(cc.Button);
            cc.director.runSceneImmediate(scene);
            out("result", { canvas: canvas, button: button });
        }
    };
});
System.import("entry");
