import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for the renderer contract")
def test_flexible_mesh_exposes_shared_vertex_and_color_storage():
    script = Path(__file__).resolve().parents[2] / "src/grea/recovery/targets/Creator24Renderer.js"
    result = subprocess.run(
        ["node", "-e", """
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
let install;
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), {
    define(name, register) {
        assert.equal(name, "grea/creator24/renderer");
        const module = {};
        register(null, module);
        install = module.exports;
    },
    require(name) {
        assert.equal(name, "grea/creator24/renderer");
        return install;
    }
});
const cc = {RenderFlow: {}};
for (const name of ["RenderComponent", "Assembler", "Assembler2D", "Material", "MaterialVariant"]) {
    cc[name] = function () {};
}
install(cc, () => {});
const gfx = cc.gfx;
const format = new gfx.VertexFormat([
    {name: gfx.ATTR_POSITION, type: gfx.ATTR_TYPE_FLOAT32, num: 3},
    {name: gfx.ATTR_UV0, type: gfx.ATTR_TYPE_FLOAT32, num: 2},
    {name: gfx.ATTR_COLOR, type: gfx.ATTR_TYPE_UINT8, num: 4, normalize: true}
]);
assert.equal(format.getBytes(), 24);
const data = new cc.RenderData();
data.init(new cc.Assembler());
data.createFlexData(0, 4, 6, format);
assert.equal(data.vDatas[0].length, 24);
assert.equal(data.vDatas[0].buffer, data.uintVDatas[0].buffer);
data.vDatas[0][0] = 3.5;
assert.equal(data.uintVDatas[0][0], 0x40600000);
data.uintVDatas[0][5] = 0xff112233;
assert.equal(data.uintVDatas[0][5], 0xff112233);
data.iDatas[0].set([0, 1, 2, 1, 3, 2]);
assert.deepEqual(Array.from(data.iDatas[0]), [0, 1, 2, 1, 3, 2]);
assert.throws(() => data.createFlexData(0, 65537, 6, format), /Invalid flexible mesh dimensions/);
""", str(script)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
