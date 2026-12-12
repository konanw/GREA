using System.IO;
using UnityEditor.AssetImporters;
using UnityEngine;

[ScriptedImporter(1,"creatorclip")]
public sealed class Creator38ClipImporter : ScriptedImporter
{
    public override void OnImportAsset(AssetImportContext ctx)
    {
        var spec=JsonUtility.FromJson<GreaRecoveryImporter.MotionSpec>(File.ReadAllText(ctx.assetPath));
        var clip=GreaRecoveryImporter.CreateMotionClip(spec);
        ctx.AddObjectToAsset("clip",clip);ctx.SetMainObject(clip);
    }
}
