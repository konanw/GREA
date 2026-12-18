"""Pictures drawn for the art tests while they run, and small Unity projects that hold them. Nothing comes from a game."""

import hashlib
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw

SCENE = "Assets/Main.unity"


def draw(name, size=(96, 96)):
    """A picture of its own for every name: overlapping shapes on a clear background, with soft edges."""
    rng = random.Random("art sample " + name)
    width, height = size[0] * 2, size[1] * 2
    image = Image.new("RGBA", (width, height))
    pen = ImageDraw.Draw(image)
    colour = lambda: (*(rng.randrange(20, 250) for _ in range(3)), 255)
    pen.rounded_rectangle((width * .06, height * .06, width * .94, height * .94), min(width, height) // 6, colour())
    for _ in range(9):
        x, y = rng.uniform(.1, .7) * width, rng.uniform(.1, .7) * height
        box = (x, y, x + rng.uniform(.12, .25) * width, y + rng.uniform(.12, .25) * height)
        rng.choice((pen.ellipse, pen.rectangle))(box, colour())
    pen.line([(rng.uniform(.1, .9) * width, rng.uniform(.1, .9) * height) for _ in range(4)], colour(), max(2, width // 24))
    return image.resize(size, Image.LANCZOS)


def guid(path):
    return hashlib.md5(path.encode()).hexdigest()


def put(root, path, content, meta=""):
    """Write one asset with its .meta file: a picture, text or bytes."""
    target = Path(root) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, Image.Image):
        content.save(target)
    elif isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8", newline="\n")
    if path.startswith("Assets/"):
        (target.parent / (target.name + ".meta")).write_text(f"fileFormatVersion: 2\nguid: {guid(path)}\n{meta}", encoding="utf-8", newline="\n")
    return target


def prefab(*pictures, size=(64, 64), sliced=False, extra=""):
    """Text of an interface Prefab with one Image per picture path."""
    image = "fe87c0e1cc204ed48ad3b37840f39efc"
    rows = ["%YAML 1.1", "%TAG !u! tag:unity3d.com,2011:", "--- !u!1 &10", "GameObject:", "  m_Name: Root", "--- !u!224 &11", "RectTransform:",
            "  m_GameObject: {fileID: 10}", "  m_Father: {fileID: 0}", "  m_AnchorMin: {x: 0, y: 0}", "  m_AnchorMax: {x: 1, y: 1}", "  m_SizeDelta: {x: 0, y: 0}"]
    for index, path in enumerate(pictures):
        ident = 100 + index * 10
        rows += [f"--- !u!1 &{ident}", "GameObject:", f"  m_Name: Picture{index}", f"--- !u!224 &{ident + 1}", "RectTransform:",
                 f"  m_GameObject: {{fileID: {ident}}}", "  m_Father: {fileID: 11}", "  m_AnchorMin: {x: 0.5, y: 0.5}", "  m_AnchorMax: {x: 0.5, y: 0.5}",
                 f"  m_SizeDelta: {{x: {size[0]}, y: {size[1]}}}", f"--- !u!114 &{ident + 2}", "MonoBehaviour:", f"  m_GameObject: {{fileID: {ident}}}",
                 f"  m_Script: {{fileID: 11500000, guid: {image}, type: 3}}", f"  m_Sprite: {{fileID: 21300000, guid: {guid(path)}, type: 3}}",
                 f"  m_Type: {int(sliced)}"]
    return "\n".join(rows) + "\n" + extra


# The four forms a build gives a picture, one folder each, and a bundle served from outside the package.
FORMS = {"Plain": (96, 96), "Astc": (96, 96), "Small": (160, 128), "Atlas": (80, 80), "Remote": (96, 96)}

PREPARE = """using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEditor.U2D;
using UnityEngine;

public class ArtSampleImport : AssetPostprocessor
{
    void OnPreprocessTexture()
    {
        var importer = (TextureImporter)assetImporter;
        var form = Path.GetFileName(Path.GetDirectoryName(assetPath));
        importer.textureType = TextureImporterType.Sprite;
        importer.spriteImportMode = SpriteImportMode.Single;
        importer.mipmapEnabled = false;
        importer.alphaIsTransparency = true;
        var web = new TextureImporterPlatformSettings { name = "WebGL", overridden = true, maxTextureSize = 2048, format = TextureImporterFormat.RGBA32 };
        if (form == "Astc" || form == "Small" || form == "Remote") web.format = TextureImporterFormat.ASTC_6x6;
        if (form == "Small") web.maxTextureSize = 64;
        importer.SetPlatformTextureSettings(web);
    }
}

public static class ArtSample
{
    public static void Prepare()
    {
        EditorSettings.spritePackerMode = SpritePackerMode.SpriteAtlasV2;
        const string atlasPath = "Assets/Pack.spriteatlasv2";
        var atlas = new SpriteAtlasAsset();
        atlas.Add(new Object[] { AssetDatabase.LoadAssetAtPath<Object>("Assets/Art/Atlas") });
        SpriteAtlasAsset.Save(atlas, atlasPath);
        AssetDatabase.ImportAsset(atlasPath);
        var importer = (SpriteAtlasImporter)AssetImporter.GetAtPath(atlasPath);
        importer.includeInBuild = true;
        var web = importer.GetPlatformSettings("WebGL");
        web.overridden = true;
        web.format = TextureImporterFormat.ASTC_6x6;
        importer.SetPlatformSettings(web);
        importer.SaveAndReimport();
        var scene = EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
        foreach (var guid in AssetDatabase.FindAssets("t:Sprite", new[] { "Assets/Art" }))
        {
            var path = AssetDatabase.GUIDToAssetPath(guid);
            if (path.Contains("/Remote/")) continue;
            var node = new GameObject(Path.GetFileNameWithoutExtension(path));
            node.AddComponent<SpriteRenderer>().sprite = AssetDatabase.LoadAssetAtPath<Sprite>(path);
        }
        EditorSceneManager.SaveScene(scene, "Assets/Main.unity");
        Directory.CreateDirectory("ServerData");
        var names = Directory.GetFiles("Assets/Art/Remote", "*.png");
        for (int i = 0; i < names.Length; i++) names[i] = names[i].Replace('\\\\', '/');
        if (BuildPipeline.BuildAssetBundles("ServerData", new[] { new AssetBundleBuild { assetBundleName = "remote", assetNames = names } },
            BuildAssetBundleOptions.ChunkBasedCompression, BuildTarget.WebGL) == null) throw new System.Exception("no bundle");
    }
}
"""


def unity_project(root, version):
    """A project whose content build prepares every form. Each folder holds three originals."""
    for form, size in FORMS.items():
        for number in range(3):
            target = root / f"Assets/Art/{form}/{form.lower()}_{number}.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            draw(f"original {form} {number}", size).save(target)
    for path, text in {"Assets/Editor/ArtSample.cs": PREPARE, "ProjectSettings/ProjectVersion.txt": f"m_EditorVersion: {version}\n",
                       "Packages/manifest.json": json.dumps({"dependencies": {f"com.unity.modules.{name}": "1.0.0" for name in ("assetbundle", "imageconversion")}}),
                       "Release/release.json": json.dumps(dict(contract="grea-release-config/1", contentBuild="ArtSample.Prepare", scenes=[SCENE],
                                                               remote=["ServerData"]))}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8", newline="\n")
    return root


def redraw(root, keep=()):
    """Replace every picture except ``keep`` by a new one of the same size."""
    for path in sorted((root / "Assets/Art").rglob("*.png")):
        if path.relative_to(root).as_posix() not in keep:
            with Image.open(path) as image:
                size = image.size
            draw(f"new {path.parent.name} {path.stem}", size).save(path)
