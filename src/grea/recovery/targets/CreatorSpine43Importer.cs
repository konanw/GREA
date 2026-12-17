using System;
using System.IO;
using System.Linq;
using Grea;
using Spine.Unity;
using UnityEditor;
using UnityEditor.AssetImporters;
using UnityEngine;

[ScriptedImporter(8,"creatorspine",100)]
public sealed class CreatorSpine43Importer : ScriptedImporter
{
    // spine-unity 4.3's own SkeletonGraphic shader, from the embedded package.
    const string SkeletonGraphicShader = "Packages/com.esotericsoftware.spine.spine-unity/Runtime/spine-unity/Shaders/SkeletonGraphic/Spine-SkeletonGraphic.shader";
    [Serializable] private sealed class Source { public string skeleton,atlas;public string[] pages; }
    static string[] GatherDependenciesFromSourceFile(string path)
    {
        var data=JsonUtility.FromJson<Source>(File.ReadAllText(path));
        return new[]{data.atlas,data.skeleton,SkeletonGraphicShader}.Concat(data.pages).ToArray();
    }
    public override void OnImportAsset(AssetImportContext ctx)
    {
        var data=JsonUtility.FromJson<Source>(File.ReadAllText(ctx.assetPath));
        T Input<T>(string path) where T:UnityEngine.Object {
            ctx.DependsOnArtifact(path);
            return AssetDatabase.LoadAssetAtPath<T>(path) ?? throw new InvalidDataException("Missing Spine input "+path);
        }
        var atlas=ScriptableObject.CreateInstance<SpineAtlasAsset>();
        atlas.name=Path.GetFileNameWithoutExtension(data.atlas);
        atlas.atlasFile=Input<TextAsset>(data.atlas);
        var shader=Input<Shader>(SkeletonGraphicShader);
        var materials=new Material[data.pages.Length];
        for(int i=0;i<materials.Length;i++) {
            var page=data.pages[i];
            ctx.DependsOnSourceAsset(page);
            var texture=AssetDatabase.LoadAssetAtPath<Texture2D>(page);
            bool singlePage=materials.Length==1;
            bool straightAlphaTexture=false;
            if (!texture || singlePage) {
                var decoded=new Texture2D(2,2,TextureFormat.RGBA32,false);
                try {
                    if (ImageConversion.LoadImage(decoded,File.ReadAllBytes(page))) {
                        // Inspect the recovered pixels before Unity's texture import or compression.
                        // Premultiplied RGB is zero wherever alpha is zero.
                        straightAlphaTexture=singlePage && decoded.GetPixels32().Any(p=>p.a==0 && (p.r!=0 || p.g!=0 || p.b!=0));
                        if (!texture) {
                            decoded.name=Path.GetFileNameWithoutExtension(page);
                            decoded.wrapMode=TextureWrapMode.Clamp;
                            // Block compression needs both sides divisible by 4; other pages stay RGBA32.
                            if (decoded.width%4==0 && decoded.height%4==0) decoded.Compress(false);
                            decoded.Apply(false,true);
                            ctx.AddObjectToAsset("page"+i,decoded);
                            texture=decoded;
                            decoded=null;
                        }
                    } else if (!texture) throw new InvalidDataException("Invalid Spine atlas page "+page);
                } finally {
                    if (decoded) DestroyImmediate(decoded);
                }
            }
            var material=new Material(shader){name=Path.GetFileNameWithoutExtension(data.pages[i]),mainTexture=texture};
            if (straightAlphaTexture) {
                material.SetFloat("_StraightAlphaInput",1);
                material.EnableKeyword("_STRAIGHT_ALPHA_INPUT");
            }
            ctx.AddObjectToAsset("material"+i,material);materials[i]=material;
        }
        atlas.materials=materials;ctx.AddObjectToAsset("atlas",atlas);
        var straightAlpha = new Material(shader) {name = "Straight Alpha"};
        straightAlpha.SetFloat("_StraightAlphaInput", 1);
        straightAlpha.SetFloat("_CanvasGroupCompatible", 1);
        straightAlpha.EnableKeyword("_STRAIGHT_ALPHA_INPUT");
        straightAlpha.EnableKeyword("_CANVAS_GROUP_COMPATIBLE");
        ctx.AddObjectToAsset("straightAlphaMaterial", straightAlpha);

        // SkeletonGraphic scales its mesh by the recovered Canvas's 100 reference pixels per unit.
        var skeleton = ScriptableObject.CreateInstance<CreatorSpine43DataAsset>();
        skeleton.skeletonJSON = Input<TextAsset>(data.skeleton);
        skeleton.atlasAssets = new AtlasAssetBase[] {atlas};
        skeleton.scale = .01f;
        skeleton.straightAlphaMaterial = straightAlpha;
        skeleton.name=Path.GetFileNameWithoutExtension(ctx.assetPath);
        ctx.AddObjectToAsset("skeleton",skeleton);ctx.SetMainObject(skeleton);
    }
}
