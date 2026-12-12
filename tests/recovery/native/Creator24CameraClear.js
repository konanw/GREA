// Invoke after the Creator 2.4 source host has started in a graphics-capable Player.
function verifyCreator24CameraClear(engine) {
    var node = new engine.Node('capture camera');
    var empty = new engine.Node('empty subtree');
    var camera = node.addComponent(engine.Camera);
    var target = new engine.RenderTexture();
    var flags = engine.Camera.ClearFlags;

    function expectPixel(expected) {
        camera.render(empty);
        var actual = target.readPixels(undefined, 2, 2, 1, 1);
        for (var i = 0; i < 4; i++) {
            if (actual[i] !== expected[i]) {
                throw Error('Camera RGBA ' + Array.from(actual) + ', expected ' + expected);
            }
        }
    }

    try {
        var color = camera.backgroundColor;
        if (color.r !== 0 || color.g !== 0 || color.b !== 0 || color.a !== 255 ||
            camera.clearFlags !== (flags.DEPTH | flags.STENCIL)) {
            throw Error('Unexpected new Camera defaults');
        }
        target.initWithSize(8, 8, engine.RenderTexture.DepthStencilFormat.RB_FMT_D24S8);
        camera.targetTexture = target;
        camera.clearFlags |= flags.COLOR;
        expectPixel([0, 0, 0, 255]);
        camera.backgroundColor = engine.color(0, 0, 0, 0);
        expectPixel([0, 0, 0, 0]);
        camera.backgroundColor = engine.color(32, 64, 128, 255);
        expectPixel([32, 64, 128, 255]);
        camera.clearFlags = flags.DEPTH;
        camera.backgroundColor = engine.color(0, 0, 0, 255);
        expectPixel([32, 64, 128, 255]);
    } finally {
        camera.targetTexture = null;
        target.destroy();
        empty.destroy();
        node.destroy();
    }
}
