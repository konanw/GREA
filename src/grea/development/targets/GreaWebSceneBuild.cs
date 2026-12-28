using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

/// <summary>
/// Makes meshes, materials and a scene from what grea asset web-scene-read wrote. Started by grea asset web-scene-import,
/// which copies the pictures and shaders first and removes this file afterwards. Assets that exist keep their identity.
/// </summary>
public static class GreaWebSceneBuild
{
#pragma warning disable 649
    [Serializable] sealed class Texture { public string file; public bool isColor, repeats, hasMips, isSharp, hasAlpha, isNormal, isExact; public int aniso, most; }
    [Serializable] sealed class Part { public string name; public int size, slot; public long at; }
    [Serializable] sealed class Shape { public int id; public string file; public int count, cornerCount; public bool isEndless; public long corners, places; public int[] placeSlots; public Part[] parts; }
    [Serializable] sealed class Slot { public string name, file; public float[] value; }
    [Serializable] sealed class Ink { public int id, queue, side, from, onto, test; public string file, shader, kind; public bool isClear, writes; public Slot[] values, textures; public float[] color, emissive, repeat; public float opacity, roughness, metalness, cutoff, bump; public string map, normalMap, emissiveMap, metalFile; }
    [Serializable] sealed class Node { public string name, group; public int shape, ink; public float[] p, q, s; public bool casts, receives; }
    [Serializable] sealed class Lamp { public string name, kind; public float[] tone, low, from, at; public float reach, angle, inner; public bool casts; }
    [Serializable] sealed class Haze { public string kind; public float[] color; public float near, far, density; }
    [Serializable] sealed class View { public string name; public float[] p, q; public float fov, high, near, far; }
    [Serializable] sealed class Job { public string folder, scene, bin, output; public int width, height; public float[] background; public bool hasFog; public Haze fog; public Texture[] textures; public string[] shaders; public Shape[] shapes; public Ink[] materials; public Node[] nodes; public Lamp[] lights; public View[] views; }
    [Serializable] sealed class Result { public string status, message, stage, pipeline, colorSpace, graphics; public List<string> errors = new List<string>(); public int objects; }
#pragma warning restore 649

    static Job job;
    static FileStream bin;
    static readonly Result result = new Result { status = "failed", stage = "start" };

    public static void Run()
    {
        var code = 1;
        try
        {
            var path = Encoding.UTF8.GetString(Convert.FromBase64String(Environment.GetEnvironmentVariable("GREA_DEVELOPMENT_NATIVE_JOB_BASE64")));
            job = JsonUtility.FromJson<Job>(File.ReadAllText(path));
            result.pipeline = GraphicsSettings.currentRenderPipeline ? GraphicsSettings.currentRenderPipeline.GetType().Name : "Built-in";
            result.colorSpace = PlayerSettings.colorSpace.ToString();
            result.graphics = SystemInfo.graphicsDeviceType.ToString();
            using (bin = File.OpenRead(job.bin)) Build();
            code = 0;
            result.status = "ok";
        }
        catch (Exception error)
        {
            result.message = error.Message;
            Debug.LogException(error);
        }
        if (job != null) File.WriteAllText(Path.Combine(job.output, "unity.json"), JsonUtility.ToJson(result, true));
        EditorApplication.Exit(code);
    }

    static void Build()
    {
        result.stage = "textures";
        AssetDatabase.Refresh();
        foreach (var name in new[] { "Meshes", "Materials" }) // An empty folder that Unity did not make itself may stay unknown to it
            if (!AssetDatabase.IsValidFolder(job.folder + "/" + name)) AssetDatabase.CreateFolder(job.folder, name);
        foreach (var picture in job.textures) Import(picture);
        result.stage = "shaders";
        CheckShaders();
        result.stage = "materials";
        foreach (var ink in job.materials) Brew(ink);
        result.stage = "meshes";
        foreach (var shape in job.shapes) Weave(shape);
        AssetDatabase.SaveAssets();
        result.stage = "scene";
        var camera = Lay();
        result.stage = "pictures";
        if (SystemInfo.graphicsDeviceType != GraphicsDeviceType.Null) foreach (var view in job.views) Shoot(camera, view);
        CheckShaders(); // Some faults show only when a variant is used
        result.stage = "done";
    }

    static T Load<T>(string file) where T : UnityEngine.Object => AssetDatabase.LoadAssetAtPath<T>(job.folder + "/" + file);
    static Vector3 Turned(float[] v) => new Vector3(v[0], v[1], -v[2]); // The page is right-handed
    static Quaternion Way(float[] q) => new Quaternion(-q[0], -q[1], q[2], q[3]);
    static Color Screen(float[] v) => new Color(v[0], v[1], v[2], 1);
    static Color FromLinear(float[] v, float by = 1) => new Color(v[0] * by, v[1] * by, v[2] * by, 1).gamma;

    static void Import(Texture picture)
    {
        var importer = (TextureImporter)AssetImporter.GetAtPath(job.folder + "/Textures/" + picture.file);
        importer.textureType = picture.isNormal ? TextureImporterType.NormalMap : TextureImporterType.Default;
        importer.maxTextureSize = picture.most;
        importer.npotScale = TextureImporterNPOTScale.None;
        importer.wrapMode = picture.repeats ? TextureWrapMode.Repeat : TextureWrapMode.Clamp;
        importer.filterMode = picture.isSharp ? FilterMode.Point : picture.hasMips ? FilterMode.Trilinear : FilterMode.Bilinear;
        importer.sRGBTexture = picture.isColor;
        importer.mipmapEnabled = picture.hasMips;
        importer.anisoLevel = picture.aniso;
        importer.alphaSource = picture.hasAlpha ? TextureImporterAlphaSource.FromInput : TextureImporterAlphaSource.None;
        importer.alphaIsTransparency = picture.hasAlpha && picture.isColor;
        importer.textureCompression = picture.isExact ? TextureImporterCompression.Uncompressed : TextureImporterCompression.CompressedHQ;
        importer.SaveAndReimport();
    }

    static void CheckShaders()
    {
        foreach (var name in job.shaders)
        {
            var made = Load<Shader>("Shaders/" + name);
            if (!made) result.errors.Add(name + ": not imported");
            else result.errors.AddRange(ShaderUtil.GetShaderMessages(made).Where(each => each.severity == UnityEditor.Rendering.ShaderCompilerMessageSeverity.Error)
                .Select(each => $"{name}({each.line}): {each.message}").Distinct());
        }
        if (result.errors.Count > 0) throw new Exception("Shaders do not compile: " + result.errors[0]);
    }

    // ---------- materials ----------

    static void Brew(Ink from)
    {
        var isLit = from.kind == "standard";
        var pipeline = GraphicsSettings.currentRenderPipeline;
        var kind = !isLit ? Load<Shader>("Shaders/" + from.shader) : pipeline ? pipeline.defaultShader : Shader.Find("Standard");
        if (!kind) throw new Exception("The shader of " + from.file + " is missing");
        var path = job.folder + "/Materials/" + from.file;
        var ink = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (!ink) AssetDatabase.CreateAsset(ink = new Material(kind), path);
        ink.shader = kind;
        ink.enableInstancing = true;
        if (isLit) Lit(ink, from, pipeline);
        else
        {
            foreach (var value in from.values) ink.SetVector(value.name, new Vector4(value.value[0], value.value[1], value.value[2], value.value[3]));
            foreach (var slot in from.textures) ink.SetTexture(slot.name, Load<Texture2D>("Textures/" + slot.file));
            ink.SetFloat("_PageCull", from.side == 0 ? 2 : from.side == 1 ? 1 : 0);
            ink.SetFloat("_PageWrites", from.writes ? 1 : 0);
            ink.SetFloat("_PageTests", from.test);
            ink.SetFloat("_PageFrom", from.from);
            ink.SetFloat("_PageOnto", from.onto);
        }
        ink.renderQueue = from.queue;
        EditorUtility.SetDirty(ink);
    }

    static void Lit(Material ink, Ink from, bool isPipeline)
    {
        void Set(string one, string other, Action<string> put) { foreach (var name in new[] { one, other }) if (ink.HasProperty(name)) put(name); }
        void Map(string one, string other, string file, string word)
        {
            var picture = string.IsNullOrEmpty(file) ? null : Load<Texture2D>("Textures/" + file);
            Set(one, other, name => { ink.SetTexture(name, picture); ink.SetTextureScale(name, new Vector2(from.repeat[0], from.repeat[1])); ink.SetTextureOffset(name, new Vector2(from.repeat[2], from.repeat[3])); });
            if (word != null) Word(word, picture);
        }
        void Word(string word, bool isOn) { if (isOn) ink.EnableKeyword(word); else ink.DisableKeyword(word); }
        var tone = FromLinear(from.color);
        tone.a = from.opacity;
        Set("_BaseColor", "_Color", name => ink.SetColor(name, tone));
        Map("_BaseMap", "_MainTex", from.map, null);
        Map("_BumpMap", "_BumpMap", from.normalMap, "_NORMALMAP");
        Set("_BumpScale", "_BumpScale", name => ink.SetFloat(name, from.bump));
        Map("_MetallicGlossMap", "_MetallicGlossMap", from.metalFile, isPipeline ? "_METALLICSPECGLOSSMAP" : "_METALLICGLOSSMAP");
        Set("_Metallic", "_Metallic", name => ink.SetFloat(name, from.metalness));
        Set("_Smoothness", "_Glossiness", name => ink.SetFloat(name, string.IsNullOrEmpty(from.metalFile) ? 1 - from.roughness : 1));
        Set("_GlossMapScale", "_GlossMapScale", name => ink.SetFloat(name, 1));
        var glows = from.emissive.Any(value => value > 0);
        Map("_EmissionMap", "_EmissionMap", glows ? from.emissiveMap : "", null);
        Set("_EmissionColor", "_EmissionColor", name => ink.SetColor(name, FromLinear(from.emissive)));
        Word("_EMISSION", glows);
        ink.globalIlluminationFlags = glows ? MaterialGlobalIlluminationFlags.BakedEmissive : MaterialGlobalIlluminationFlags.EmissiveIsBlack;
        Set("_Cutoff", "_Cutoff", name => ink.SetFloat(name, from.cutoff));
        Set("_AlphaClip", "_AlphaClip", name => ink.SetFloat(name, from.cutoff > 0 ? 1 : 0));
        Word("_ALPHATEST_ON", from.cutoff > 0);
        Set("_Surface", "_Surface", name => ink.SetFloat(name, from.isClear ? 1 : 0));
        Set("_Mode", "_Mode", name => ink.SetFloat(name, from.isClear ? 2 : from.cutoff > 0 ? 1 : 0));
        Word(isPipeline ? "_SURFACE_TYPE_TRANSPARENT" : "_ALPHABLEND_ON", from.isClear);
        Set("_SrcBlend", "_SrcBlend", name => ink.SetFloat(name, from.from));
        Set("_DstBlend", "_DstBlend", name => ink.SetFloat(name, from.onto));
        Set("_ZWrite", "_ZWrite", name => ink.SetFloat(name, from.writes ? 1 : 0));
        Set("_Cull", "_Cull", name => ink.SetFloat(name, from.side == 0 ? 2 : from.side == 1 ? 1 : 0));
        ink.SetOverrideTag("RenderType", from.isClear ? "Transparent" : from.cutoff > 0 ? "TransparentCutout" : "Opaque");
    }

    // ---------- meshes ----------

    static float[] Floats(long at, int count)
    {
        var bytes = Bytes(at, count * 4);
        var values = new float[count];
        Buffer.BlockCopy(bytes, 0, values, 0, bytes.Length);
        return values;
    }

    static byte[] Bytes(long at, int count)
    {
        var bytes = new byte[count];
        bin.Position = at;
        for (var got = 0; got < count;)
        {
            var step = bin.Read(bytes, got, count - got);
            if (step == 0) throw new Exception("meshes.bin is shorter than its list says");
            got += step;
        }
        return bytes;
    }

    static void Weave(Shape from)
    {
        var path = job.folder + "/Meshes/" + from.file;
        var mesh = AssetDatabase.LoadAssetAtPath<Mesh>(path);
        var isNew = !mesh;
        if (isNew) mesh = new Mesh();
        mesh.Clear();
        mesh.name = Path.GetFileNameWithoutExtension(from.file);
        mesh.indexFormat = from.count > 65535 ? IndexFormat.UInt32 : IndexFormat.UInt16;
        var points = Three(from.parts.First(part => part.name == "position"), from.count);
        mesh.SetVertices(points);
        foreach (var part in from.parts)
            if (part.name == "normal") mesh.SetNormals(Three(part, from.count));
            else if (part.name == "uv")
            {
                var values = Floats(part.at, from.count * part.size);
                mesh.SetUVs(0, Enumerable.Range(0, from.count).Select(at => new Vector2(values[at * part.size], values[at * part.size + 1])).ToList());
            }
            else if (part.slot > 0) mesh.SetUVs(part.slot, Four(Floats(part.at, from.count * part.size), part.size, from.count));
        var places = from.places >= 0 ? Floats(from.places, from.count * 12) : null;
        if (places != null)
            for (var row = 0; row < 3; row++)
            {
                var which = row;
                mesh.SetUVs(from.placeSlots[row], Enumerable.Range(0, from.count).Select(at => new Vector4(places[at * 12 + which * 4], places[at * 12 + which * 4 + 1], places[at * 12 + which * 4 + 2], places[at * 12 + which * 4 + 3])).ToList());
            }
        var corners = new int[from.cornerCount];
        Buffer.BlockCopy(Bytes(from.corners, from.cornerCount * 4), 0, corners, 0, from.cornerCount * 4);
        for (var at = 0; at < corners.Length; at += 3) (corners[at + 1], corners[at + 2]) = (corners[at + 2], corners[at + 1]); // Mirrored, so the front is the other way round
        mesh.SetTriangles(corners, 0, false);
        if (from.isEndless) mesh.bounds = new Bounds(Vector3.zero, Vector3.one * 100000); // The page never leaves it out, for example a sky that its code moves
        else if (places != null) mesh.bounds = Around(points, places);
        else mesh.RecalculateBounds();
        if (from.parts.Any(part => part.name == "normal") && from.parts.Any(part => part.name == "uv")) mesh.RecalculateTangents();
        mesh.UploadMeshData(false);
        if (isNew) AssetDatabase.CreateAsset(mesh, path);
        EditorUtility.SetDirty(mesh);
    }

    static List<Vector3> Three(Part part, int count)
    {
        var values = Floats(part.at, count * part.size);
        return Enumerable.Range(0, count).Select(at => new Vector3(values[at * part.size], values[at * part.size + 1], -values[at * part.size + 2])).ToList();
    }

    static List<Vector4> Four(float[] values, int size, int count) => Enumerable.Range(0, count).Select(at =>
        new Vector4(values[at * size], size > 1 ? values[at * size + 1] : 0, size > 2 ? values[at * size + 2] : 0, size > 3 ? values[at * size + 3] : 0)).ToList();

    /// <summary>Where the pieces of a merged mesh really stand, with some room for code that moves their points.</summary>
    static Bounds Around(List<Vector3> points, float[] places)
    {
        var box = new Bounds();
        for (var at = 0; at < points.Count; at++)
        {
            float Row(int row) => places[at * 12 + row * 4] * points[at].x + places[at * 12 + row * 4 + 1] * points[at].y - places[at * 12 + row * 4 + 2] * points[at].z + places[at * 12 + row * 4 + 3];
            var spot = new Vector3(Row(0), Row(1), -Row(2));
            if (at == 0) box = new Bounds(spot, Vector3.zero);
            else box.Encapsulate(spot);
        }
        box.Expand(box.size.magnitude * .05f);
        return box;
    }

    // ---------- scene ----------

    static Camera Lay()
    {
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var root = new GameObject(Path.GetFileNameWithoutExtension(job.scene)).transform;
        var groups = new Dictionary<string, Transform>();
        foreach (var node in job.nodes)
        {
            var parent = root;
            if (!string.IsNullOrEmpty(node.group) && !groups.TryGetValue(node.group, out parent))
            {
                groups[node.group] = parent = new GameObject(node.group).transform;
                parent.SetParent(root, false);
            }
            var made = new GameObject(node.name, typeof(MeshFilter), typeof(MeshRenderer));
            made.transform.SetParent(parent, false);
            made.transform.localPosition = Turned(node.p);
            made.transform.localRotation = Way(node.q);
            made.transform.localScale = new Vector3(node.s[0], node.s[1], node.s[2]);
            made.GetComponent<MeshFilter>().sharedMesh = Load<Mesh>("Meshes/" + job.shapes.First(shape => shape.id == node.shape).file);
            var drawn = made.GetComponent<MeshRenderer>();
            drawn.sharedMaterial = Load<Material>("Materials/" + job.materials.First(ink => ink.id == node.ink).file);
            drawn.shadowCastingMode = node.casts ? ShadowCastingMode.On : ShadowCastingMode.Off;
            drawn.receiveShadows = node.receives;
            result.objects++;
        }
        var lights = new GameObject("Lights").transform;
        lights.SetParent(root, false);
        float[] sky = new float[3], low = new float[3];
        foreach (var lamp in job.lights)
        {
            if (lamp.kind == "even" || lamp.kind == "sky")
            {
                for (var at = 0; at < 3; at++) (sky[at], low[at]) = (sky[at] + lamp.tone[at], low[at] + (lamp.kind == "sky" ? lamp.low : lamp.tone)[at]);
                continue;
            }
            var made = new GameObject(lamp.name).AddComponent<Light>();
            made.transform.SetParent(lights, false);
            var most = Mathf.Max(lamp.tone[0], lamp.tone[1], lamp.tone[2], 1e-4f);
            made.type = lamp.kind == "sun" ? LightType.Directional : lamp.kind == "spot" ? LightType.Spot : LightType.Point;
            made.color = FromLinear(lamp.tone, 1 / most);
            made.intensity = Strength(most / Mathf.PI); // The page divides by pi where the light meets the surface
            made.shadows = lamp.casts ? LightShadows.Soft : LightShadows.None;
            if (lamp.at != null && lamp.at.Length == 3) made.transform.localPosition = Turned(lamp.at);
            if (lamp.from != null && lamp.from.Length == 3) made.transform.localRotation = Quaternion.LookRotation(-Turned(lamp.from), Mathf.Abs(lamp.from[1]) > .99f ? Vector3.forward : Vector3.up);
            if (made.type != LightType.Directional) made.range = lamp.reach > 0 ? lamp.reach : Mathf.Sqrt(most / Mathf.PI) * 10;
            if (made.type == LightType.Spot) (made.spotAngle, made.innerSpotAngle) = (lamp.angle * 2 * Mathf.Rad2Deg, lamp.inner * 2 * Mathf.Rad2Deg);
            if (made.type == LightType.Directional && !RenderSettings.sun) RenderSettings.sun = made;
        }
        RenderSettings.ambientMode = AmbientMode.Trilight;
        RenderSettings.ambientSkyColor = FromLinear(sky, 1 / Mathf.PI);
        RenderSettings.ambientGroundColor = FromLinear(low, 1 / Mathf.PI);
        RenderSettings.ambientEquatorColor = FromLinear(sky.Zip(low, (one, other) => (one + other) / 2).ToArray(), 1 / Mathf.PI);
        RenderSettings.skybox = null;
        RenderSettings.defaultReflectionMode = DefaultReflectionMode.Custom; // The page has no reflections of a sky
        RenderSettings.fog = job.hasFog;
        if (job.hasFog)
        {
            RenderSettings.fogMode = job.fog.kind == "even" ? FogMode.Linear : FogMode.ExponentialSquared;
            (RenderSettings.fogColor, RenderSettings.fogStartDistance, RenderSettings.fogEndDistance, RenderSettings.fogDensity) = (Screen(job.fog.color), job.fog.near, job.fog.far, job.fog.density);
        }
        var camera = new GameObject("Camera").AddComponent<Camera>();
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = Screen(job.background);
        Stand(camera, job.views[0]);
        Directory.CreateDirectory(Path.GetDirectoryName(job.scene));
        if (!EditorSceneManager.SaveScene(scene, job.scene)) throw new Exception("The scene was not saved");
        return camera;
    }

    /// <summary>Unity takes the strength of a light as a number of the screen unless the project uses linear strengths.</summary>
    static float Strength(float value) => GraphicsSettings.lightsUseLinearIntensity || PlayerSettings.colorSpace == ColorSpace.Gamma ? value : Mathf.LinearToGammaSpace(value);

    static void Stand(Camera camera, View view)
    {
        camera.transform.SetPositionAndRotation(Turned(view.p), Way(view.q)); // Both look along their own z, the page along the negative one
        camera.orthographic = view.high > 0;
        if (view.high > 0) camera.orthographicSize = view.high; else camera.fieldOfView = view.fov;
        (camera.nearClipPlane, camera.farClipPlane) = (view.near, view.far);
    }

    static void Shoot(Camera camera, View view)
    {
        Stand(camera, view);
        Shader.SetGlobalFloat("_PageStill", 1);
        var target = new RenderTexture(job.width, job.height, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB) { antiAliasing = 4 };
        camera.targetTexture = target;
        camera.Render();
        camera.Render(); // The first one compiles
        RenderTexture.active = target;
        var picture = new Texture2D(job.width, job.height, TextureFormat.RGB24, false);
        picture.ReadPixels(new Rect(0, 0, job.width, job.height), 0, 0);
        File.WriteAllBytes(Path.Combine(job.output, "unity-" + view.name + ".png"), picture.EncodeToPNG());
        RenderTexture.active = null;
        camera.targetTexture = null;
        Shader.SetGlobalFloat("_PageStill", 0);
        UnityEngine.Object.DestroyImmediate(target);
        UnityEngine.Object.DestroyImmediate(picture);
    }
}
