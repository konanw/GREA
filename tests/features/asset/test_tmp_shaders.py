import io
import json
import tarfile

from grea.recovery.unity.unity_repair_files import Changes
from grea.recovery.unity.unity_tmp_shaders import find_package, replace

OFFICIAL = b'Shader "TextMeshPro/Distance Field" {\nCGINCLUDE\n#include "UnityCG.cginc"\n#include "TMPro.cginc"\nENDCG\n}\n'


def project(root, version="2.0.0"):
    package = root / "Library/PackageCache/com.unity.ugui@1"
    (package / "Package Resources").mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"version": version}))
    files = {"a": ("Shaders/TMP_SDF.shader", OFFICIAL), "b": ("Shaders/TMPro.cginc", b'#include "TMPro_Properties.cginc"\n'),
             "c": ("Shaders/TMPro_Properties.cginc", b"float x;\n"), "d": ("Shaders/Unused.cginc", b"\n")}
    with tarfile.open(package / "Package Resources/TMP Essential Resources.unitypackage", "w:gz") as tar:
        for key, (path, content) in files.items():
            for name, data in (("pathname", ("Assets/TextMesh Pro/" + path).encode()), ("asset", content), ("asset.meta", b"guid: " + key.encode())):
                info = tarfile.TarInfo(f"./{key}/{name}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    shaders = root / "Assets/tmp"
    shaders.mkdir(parents=True)
    (shaders / "tmp_sdf.shader").write_text('Shader "TextMeshPro/Distance Field" { old }')
    (shaders / "tmp_sdf.shader.meta").write_text("guid: kept")
    (shaders / "lost.shader").write_text('Shader "TextMeshPro/Own Variant" { old }')
    (shaders / "game.shader").write_text('Shader "Game/Text" { old }')
    return shaders


def run(root, apply):
    source = root / "project"
    return replace(Changes(source, apply, root / "before"), find_package(source))["counts"]


def test_recovered_shaders_take_the_package_content_and_keep_their_guid(tmp_path):
    shaders = project(tmp_path / "project")
    assert run(tmp_path, False)["replaced"] == 1 and "old" in (shaders / "tmp_sdf.shader").read_text()
    assert run(tmp_path, True) == dict(replaced=1, includesAdded=4, unresolved=1)
    assert (shaders / "tmp_sdf.shader").read_bytes() == OFFICIAL
    assert (shaders / "tmp_sdf.shader.meta").read_text() == "guid: kept"
    assert (shaders / "TMPro_Properties.cginc.meta").read_text() == "guid: c" and not (shaders / "Unused.cginc").exists()
    assert "old" in (shaders / "game.shader").read_text() and "old" in (shaders / "lost.shader").read_text()
    assert "old" in (tmp_path / "before/Assets/tmp/tmp_sdf.shader").read_text()


def test_an_older_package_keeps_the_old_mesh_layout(tmp_path):
    project(tmp_path / "project", "1.0.0")
    assert find_package(tmp_path / "project") is None
