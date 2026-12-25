// What one camera sees of a 3D scene and what each thing costs: triangles, draws, materials, textures and shadows.
// Only read; used by GreaSceneMeter.cs of a test Player.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEngine;
using UnityEngine.Experimental.Rendering;
using UnityEngine.Rendering;

namespace GreaDevelopment.Steps
{
    /// <summary>One thing a camera sees.</summary>
    public sealed class GreaScenePart
    {
        public Renderer Renderer;
        public Mesh Mesh;
        public Material[] Materials;
        public string Name, Kind;
        public long Triangles;
        public int Draws, FirstSubmesh;
        /// <summary>Drawn among the see-through things, mixing with what is behind it.</summary>
        public bool Clear;
        /// <summary>Share of the screen it covers with see-through layers; 2 means the whole screen twice.</summary>
        public float Covers;
    }

    public static class GreaSceneParts
    {
        /// <summary>The render queue from which Unity draws from back to front, for things that let the background through.</summary>
        const int ClearFrom = 2501;

        /// <summary>Everything the camera draws, from what the last culling left visible. <paramref name="solid"/> names materials that are only drawn late.</summary>
        public static List<GreaScenePart> Seen(Camera camera, ICollection<string> solid)
        {
            var planes = GeometryUtility.CalculateFrustumPlanes(camera);
            var found = new List<GreaScenePart>();
            foreach (var renderer in UnityEngine.Object.FindObjectsByType<Renderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
            {
                // isVisible knows the chosen level of detail; the planes leave out what only another camera or a light sees.
                if (!renderer.enabled || !renderer.isVisible || (camera.cullingMask & 1 << renderer.gameObject.layer) == 0 ||
                    renderer.shadowCastingMode == ShadowCastingMode.ShadowsOnly || !GeometryUtility.TestPlanesAABB(planes, renderer.bounds))
                    continue;
                found.Add(Part(renderer, solid));
            }
            return found;
        }

        static GreaScenePart Part(Renderer renderer, ICollection<string> solid)
        {
            var materials = renderer.sharedMaterials;
            var part = new GreaScenePart { Renderer = renderer, Materials = materials, Name = PathOf(renderer.transform), Kind = "mesh", Draws = materials.Count(IsDrawn) };
            part.Clear = materials.Where(IsDrawn).Any(material => material.renderQueue >= ClearFrom && !solid.Contains(Plain(material.name)) && Mixes(material));
            if (renderer is SkinnedMeshRenderer skinned)
                part.Mesh = skinned.sharedMesh;
            else if (renderer is MeshRenderer drawn)
            {
                part.Mesh = renderer.TryGetComponent<MeshFilter>(out var filter) ? filter.sharedMesh : null;
                part.FirstSubmesh = renderer.isPartOfStaticBatch ? drawn.subMeshStartIndex : 0;
            }
            else if (renderer is SpriteRenderer)
                (part.Kind, part.Triangles) = ("sprite", 2);
            else if (renderer.GetType().Name == "ParticleSystemRenderer")
                (part.Kind, part.Triangles) = ("particles", ParticlesOf(renderer) * 2L);
            else
                part.Kind = "line";
            if (part.Mesh != null)
                for (var at = 0; at < materials.Length; at++)
                    if (IsDrawn(materials[at]))
                        part.Triangles += TrianglesOf(part.Mesh, Mathf.Min(part.FirstSubmesh + at, part.Mesh.subMeshCount - 1));
            return part;
        }

        /// <summary>Passes the pipelines of Unity draw; a pass without a name is drawn as well.</summary>
        static readonly HashSet<string> drawnPasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "", "Always", "ForwardBase", "Deferred", "PrepassBase", "PrepassFinal", "Vertex", "VertexLM", "SRPDefaultUnlit", "UniversalForward", "UniversalForwardOnly",
            "UniversalGBuffer", "Universal2D", "LightweightForward", "Forward", "ForwardOnly", "GBuffer",
        };
        static readonly ShaderTagId lightMode = new ShaderTagId("LightMode"), shadowCaster = new ShaderTagId("ShadowCaster");

        /// <summary>False for an empty slot and for a material that only keeps a part of a mesh from being drawn.</summary>
        public static bool IsDrawn(Material material) => material != null && Enumerable.Range(0, material.passCount)
            .Any(pass => drawnPasses.Contains(material.shader.FindPassTagValue(pass, lightMode).name ?? ""));

        static long TrianglesOf(Mesh mesh, int submesh)
        {
            if (submesh < 0)
                return 0;
            var count = (long)mesh.GetIndexCount(submesh);
            switch (mesh.GetTopology(submesh))
            {
                case MeshTopology.Triangles: return count / 3;
                case MeshTopology.Quads: return count / 2;
                default: return 0;
            }
        }

        // The particle module can be left out of a project, so it is only reached by name.
        static int ParticlesOf(Component renderer)
        {
            var system = renderer.GetComponent("ParticleSystem");
            return system == null ? 0 : (int)(system.GetType().GetProperty("particleCount")?.GetValue(system) ?? 0);
        }

        static bool Mixes(Material material) => !material.HasProperty("_SrcBlend") || !material.HasProperty("_DstBlend") ||
            (BlendMode)(int)material.GetFloat("_SrcBlend") != BlendMode.One || (BlendMode)(int)material.GetFloat("_DstBlend") != BlendMode.Zero;

        static string Plain(string name) => name.Replace(" (Instance)", "");

        public static string PathOf(Transform place)
        {
            var name = place.name;
            for (var above = place.parent; above != null; above = above.parent)
                name = above.name + "/" + name;
            return name;
        }

        // ---------- memory ----------

        /// <summary>The textures of the things that are seen, the largest first.</summary>
        public static List<(Texture Texture, long Bytes)> Textures(IEnumerable<GreaScenePart> parts) => parts.SelectMany(part => part.Materials).Where(IsDrawn).Distinct()
            .SelectMany(material => material.GetTexturePropertyNameIDs().Select(material.GetTexture)).Where(texture => texture != null).Distinct()
            .Select(texture => (texture, SizeOf(texture))).OrderByDescending(row => row.Item2).ThenBy(row => row.texture.name, StringComparer.Ordinal).ToList();

        static long SizeOf(Texture texture)
        {
            var format = texture.graphicsFormat;
            if (format == GraphicsFormat.None)
                return 0;
            long block = GraphicsFormatUtility.GetBlockSize(format), wide = GraphicsFormatUtility.GetBlockWidth(format), high = GraphicsFormatUtility.GetBlockHeight(format), sum = 0;
            for (var level = 0; level < Mathf.Max(1, texture.mipmapCount); level++)
                sum += (Mathf.Max(1, texture.width >> level) + wide - 1) / wide * ((Mathf.Max(1, texture.height >> level) + high - 1) / high) * block;
            var layers = texture is Texture2DArray array ? array.depth : texture is Texture3D volume ? volume.depth : 1;
            return sum * layers * (texture.dimension == TextureDimension.Cube ? 6 : 1);
        }

        public static long SizeOf(Mesh mesh)
        {
            long sum = 0;
            for (var stream = 0; stream < mesh.vertexBufferCount; stream++)
                sum += (long)mesh.GetVertexBufferStride(stream) * mesh.vertexCount;
            for (var part = 0; part < mesh.subMeshCount; part++)
                sum += (long)mesh.GetIndexCount(part) * (mesh.indexFormat == IndexFormat.UInt16 ? 2 : 4);
            return sum;
        }

        // ---------- shadows ----------

        /// <summary>Lights whose shadows are drawn anew every frame with the picture settings in force.</summary>
        public static List<Light> ShadowLights()
        {
            var pipeline = GraphicsSettings.currentRenderPipeline;
            bool sun = Allows(pipeline, "supportsMainLightShadows"), others = Allows(pipeline, "supportsAdditionalLightShadows");
            return UnityEngine.Object.FindObjectsByType<Light>(FindObjectsInactive.Exclude, FindObjectsSortMode.None)
                .Where(light => light.enabled && light.intensity > 0 && light.shadows != LightShadows.None && light.bakingOutput.lightmapBakeType != LightmapBakeType.Baked &&
                    (light.type == LightType.Directional ? sun : others)).OrderBy(light => PathOf(light.transform), StringComparer.Ordinal).ToList();
        }

        static bool Allows(RenderPipelineAsset pipeline, string property) => pipeline == null ? QualitySettings.shadows != ShadowQuality.Disable :
            !(pipeline.GetType().GetProperty(property, BindingFlags.Public | BindingFlags.Instance)?.GetValue(pipeline) is bool allowed) || allowed;

        static float ShadowDistance() =>
            GraphicsSettings.currentRenderPipeline is RenderPipelineAsset pipeline && pipeline.GetType().GetProperty("shadowDistance")?.GetValue(pipeline) is float distance
                ? distance : QualitySettings.shadowDistance;

        /// <summary>What is drawn a second time for the shadows seen by the camera.</summary>
        public static List<GreaScenePart> Casters(Camera camera, ICollection<string> solid)
        {
            float far = ShadowDistance();
            var eye = camera.transform.position;
            return UnityEngine.Object.FindObjectsByType<Renderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None)
                .Where(renderer => renderer.enabled && renderer.isVisible && renderer.shadowCastingMode != ShadowCastingMode.Off && renderer.bounds.SqrDistance(eye) < far * far)
                .Select(renderer => Part(renderer, solid)).Where(part => !part.Clear && part.Triangles > 0 && part.Materials.Any(HasShadowPass)).ToList();
        }

        /// <summary>A shader without this pass never throws a shadow, whatever the renderer says.</summary>
        static bool HasShadowPass(Material material) => material != null && material.GetShaderPassEnabled("ShadowCaster") &&
            Enumerable.Range(0, material.passCount).Any(pass => material.shader.FindPassTagValue(pass, lightMode) == shadowCaster);
    }
}
