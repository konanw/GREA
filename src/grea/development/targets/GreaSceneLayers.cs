// Draws a map of how many see-through layers lie over each point of the picture. Solid things in front hide what is
// behind them, as in the game. Used by GreaSceneMeter.cs of a test Player.
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;

namespace GreaDevelopment.Steps
{
    public sealed class GreaSceneLayers : IDisposable
    {
        const string ShaderName = "GreaSceneLayers";
        const int Coarse = 4, MostNamed = 60;    // a small map is enough to see how much one thing covers
        /// <summary>Things with holes: solid where the picture is, but only the shader knows where.</summary>
        const int CutFrom = 2450, SolidUntil = 2500;
        readonly Material solid, clear;
        readonly Camera camera;
        readonly List<GreaScenePart> parts;

        /// <summary>Null when the shader is not in the Player.</summary>
        public static GreaSceneLayers For(Camera camera, List<GreaScenePart> parts)
        {
            var shader = Resources.Load<Shader>(ShaderName);
            return shader == null || !shader.isSupported ? null : new GreaSceneLayers(shader, camera, parts);
        }

        GreaSceneLayers(Shader shader, Camera camera, List<GreaScenePart> parts)
        {
            (this.camera, this.parts) = (camera, parts);
            (solid, clear) = (new Material(shader), new Material(shader));
        }

        /// <summary>The layers at every point, from the lower left corner. Also fills in what each thing covers.</summary>
        public byte[] Draw(int width, int height)
        {
            var late = parts.Where(part => part.Clear).ToList();
            var map = Count(width, height, late);
            // The names matter only for things that are drawn; the largest on the screen come first.
            foreach (var group in late.GroupBy(part => part.Name).OrderByDescending(group => group.Sum(part => part.Renderer.bounds.size.sqrMagnitude)).Take(MostNamed))
            {
                var alone = Count(width / Coarse, height / Coarse, group.ToList());
                var share = (float)alone.Sum(value => (long)value) / alone.Length / group.Count();
                foreach (var part in group)
                    part.Covers = share;
            }
            return map;
        }

        byte[] Count(int width, int height, List<GreaScenePart> late)
        {
            var target = RenderTexture.GetTemporary(width, height, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Linear);
            var buffer = new CommandBuffer { name = "GreaSceneLayers" };
            var before = RenderTexture.active;
            try
            {
                buffer.SetRenderTarget(target);
                buffer.ClearRenderTarget(true, true, Color.clear);
                buffer.SetViewProjectionMatrices(camera.worldToCameraMatrix, camera.projectionMatrix);
                foreach (var part in parts.Where(part => !part.Clear))
                    for (var at = 0; at < part.Materials.Length; at++)
                        if (GreaSceneParts.IsDrawn(part.Materials[at]) && part.Materials[at].renderQueue < CutFrom)
                            Add(buffer, part, at, solid, 0, CullMode.Back);
                foreach (var part in late)
                    for (var at = 0; at < part.Materials.Length; at++)
                        if (GreaSceneParts.IsDrawn(part.Materials[at]) && part.Materials[at].renderQueue > SolidUntil)
                            Add(buffer, part, at, clear, 1, CullMode.Off);
                Graphics.ExecuteCommandBuffer(buffer);
                RenderTexture.active = target;
                var picture = new Texture2D(width, height, TextureFormat.RGBA32, false, true);
                picture.ReadPixels(new Rect(0, 0, width, height), 0, 0);
                var pixels = picture.GetRawTextureData();
                UnityEngine.Object.Destroy(picture);
                var map = new byte[width * height];
                for (var at = 0; at < map.Length; at++)
                    map[at] = pixels[at * 4];
                return map;
            }
            finally
            {
                RenderTexture.active = before;
                buffer.Release();
                RenderTexture.ReleaseTemporary(target);
            }
        }

        static void Add(CommandBuffer buffer, GreaScenePart part, int at, Material with, int pass, CullMode instead)
        {
            var own = part.Materials[at];
            // Which side of a surface is drawn is only known when the shader has a property for it.
            buffer.SetGlobalFloat("_GreaCull", own.HasProperty("_Cull") ? own.GetFloat("_Cull") : (float)instead);
            var submesh = part.Mesh == null ? 0 : Mathf.Min(part.FirstSubmesh + at, part.Mesh.subMeshCount - 1);
            buffer.DrawRenderer(part.Renderer, with, submesh, pass);
        }

        public void Dispose()
        {
            UnityEngine.Object.Destroy(solid);
            UnityEngine.Object.Destroy(clear);
        }
    }
}
