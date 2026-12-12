using System;
using System.IO;
using System.Text.Json;
using System.Text.RegularExpressions;
using Spine;

// The licensed Spine parser resolves attachments exactly as it does for the
// importer. Page declarations are parsed without allocating GPU textures.
sealed class TextureMetadataOnly : TextureLoader
{
    public void Load(AtlasPage page, string path) { }
    public void Unload(object texture) { }
}

static class Program
{
    static readonly Regex MissingRegion = new(
        @"^Region not found in atlas: (.+) \((?:region|mesh) attachment: (.+)\)$",
        RegexOptions.CultureInvariant);

    static object Check(string directory)
    {
        try
        {
            using var atlasText = File.OpenText(Path.Combine(directory, "source.atlas"));
            var atlas = new Atlas(atlasText, directory, new TextureMetadataOnly());
            using var bytes = File.OpenRead(Path.Combine(directory, "skeleton.bytes"));
            var skeleton = new SkeletonBinary(new AtlasAttachmentLoader(atlas)).ReadSkeletonData(bytes);
            if (skeleton.Bones.Count == 0)
                return new { code = "SPINE_NO_BONES" };
            if (bytes.Position != bytes.Length)
                return new { code = "SPINE_TRAILING_BYTES", consumed = bytes.Position };
            return new {
                code = "SPINE_ATTACHMENTS_PARSED",
                version = skeleton.Version,
                bones = skeleton.Bones.Count,
                slots = skeleton.Slots.Count,
                animations = skeleton.Animations.Count
            };
        }
        catch (Exception error) when (error is not OutOfMemoryException)
        {
            var match = MissingRegion.Match(error.Message);
            if (match.Success)
                return new { code = "SPINE_ATLAS_REGION_MISSING", region = match.Groups[1].Value,
                             attachment = match.Groups[2].Value };
            return new { code = "SPINE_ATTACHMENT_PARSE_FAILED", errorType = error.GetType().Name };
        }
    }

    public static int Main(string[] args)
    {
        if (args.Length != 2 || !int.TryParse(args[1], out int count) || count < 1)
            return 2;
        for (int index = 0; index < count; index++)
        {
            var directory = Path.Combine(args[0], index.ToString(System.Globalization.CultureInfo.InvariantCulture));
            Console.WriteLine(JsonSerializer.Serialize(Check(directory)));
        }
        return 0;
    }
}
