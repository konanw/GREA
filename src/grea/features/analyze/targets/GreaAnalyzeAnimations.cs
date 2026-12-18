// Render Spine skeletons and particle Prefabs of a project copy to picture sequences, in batch mode, without a window.
// Copied into a disposable project copy by `grea analyze animation-previews`; never into the user's own project.
// The project's own Spine runtime is used by name, so the script also compiles where there is none.
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class GreaAnalyzeAnimations
{
    [Serializable] class Item { public string id, kind, path, skeleton, atlas; public bool binary; public string[] textures, pages; }
    [Serializable] class Spec { public string output; public int size, fps, frames; public float[] background; public string[] preferred; public Item[] items; }
    [Serializable] class Row { public string id, status, error; public string[] animations, played; public float[] durations; public int frames, bones, slots; public float seconds; }

    const BindingFlags Any = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static | BindingFlags.FlattenHierarchy;
    static Camera camera;
    static RenderTexture target;
    static Texture2D picture;
    static Spec spec;

    public static void Run()
    {
        int code = 0;
        try
        {
            var args = Environment.GetCommandLineArgs();
            int at = Array.IndexOf(args, "-greaAnalyzeSpec");
            if (at < 0 || at + 1 >= args.Length) throw new InvalidOperationException("-greaAnalyzeSpec is required");
            spec = JsonUtility.FromJson<Spec>(File.ReadAllText(args[at + 1]));
            Render();
        }
        catch (Exception error) { Debug.LogError("GREA_ANALYZE_ANIMATIONS_FAILED " + error); code = 1; }
        EditorApplication.Exit(code);
    }

    static void Render()
    {
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        target = new RenderTexture(spec.size, spec.size, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
        target.Create();
        picture = new Texture2D(spec.size, spec.size, TextureFormat.RGB24, false);
        camera = new GameObject("GreaAnimationCamera").AddComponent<Camera>();
        camera.orthographic = true;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(spec.background[0], spec.background[1], spec.background[2], 1);
        camera.targetTexture = target;
        camera.nearClipPlane = 0.01f;
        camera.farClipPlane = 4000;
        foreach (var item in spec.items)
        {
            var row = new Row { id = item.id, status = "failed" };
            GameObject root = null;
            try
            {
                if (item.kind == "particles") Particles(item, row, out root);
                else Spine(item, row, out root);
                row.status = "ok";
            }
            catch (Exception error)
            {
                var inner = error is TargetInvocationException && error.InnerException != null ? error.InnerException : error;
                row.error = inner.GetType().Name + ": " + inner.Message;
            }
            finally { if (root != null) UnityEngine.Object.DestroyImmediate(root); }
            File.AppendAllText(Path.Combine(spec.output, "animations.jsonl"), JsonUtility.ToJson(row) + "\n");
        }
        target.Release();
    }

    // -- Spine --------------------------------------------------------------------------------------------------------

    static Type Find(string name)
    {
        foreach (var assembly in AppDomain.CurrentDomain.GetAssemblies())
        {
            var type = assembly.GetType(name, false);
            if (type != null) return type;
        }
        throw new InvalidOperationException("The project has no Spine runtime (" + name + ")");
    }

    static object Call(Type type, object self, string name, params object[] values)
    {
        foreach (var method in type.GetMethods(Any).Where(m => m.Name == name).OrderBy(m => m.GetParameters().Length))
        {
            var wanted = method.GetParameters();
            if (wanted.Length < values.Length || !wanted.Skip(values.Length).All(p => p.IsOptional)) continue;
            if (!values.Select((v, i) => v == null ? !wanted[i].ParameterType.IsValueType : wanted[i].ParameterType.IsInstanceOfType(v)).All(x => x)) continue;
            return method.Invoke(self, values.Concat(wanted.Skip(values.Length).Select(p => p.DefaultValue)).ToArray());
        }
        throw new MissingMethodException(type.Name, name);
    }

    static object Get(object self, string name)
    {
        var type = self.GetType();
        var property = type.GetProperty(name, Any);
        if (property != null) return property.GetValue(self);
        var field = type.GetField(name, Any) ?? type.GetField(char.ToLowerInvariant(name[0]) + name.Substring(1), Any);
        if (field != null) return field.GetValue(self);
        throw new MissingMemberException(type.Name, name);
    }

    static UnityEngine.Object SkeletonAsset(Item item)
    {
        if (item.kind == "asset") return AssetDatabase.LoadMainAssetAtPath(item.path) ?? throw new InvalidDataException("Not imported");
        var atlasText = UnityEngine.Object.Instantiate(AssetDatabase.LoadAssetAtPath<TextAsset>(item.atlas));
        var data = UnityEngine.Object.Instantiate(AssetDatabase.LoadAssetAtPath<TextAsset>(item.skeleton));
        atlasText.name = "pages.atlas";
        data.name = item.binary ? "skeleton.skel" : "skeleton";
        var textures = new Texture2D[item.textures.Length];
        bool straight = false;
        for (int i = 0; i < textures.Length; i++)
        {
            textures[i] = new Texture2D(2, 2, TextureFormat.RGBA32, false);
            if (!ImageConversion.LoadImage(textures[i], File.ReadAllBytes(item.textures[i]))) throw new InvalidDataException("Atlas page is not a picture");
            textures[i].name = Path.GetFileNameWithoutExtension(item.pages[i]);
            textures[i].wrapMode = TextureWrapMode.Clamp;
            // Premultiplied pixels are never brighter than their alpha.
            straight |= textures[i].GetPixels32().Any(p => p.r > p.a + 8 || p.g > p.a + 8 || p.b > p.a + 8);
        }
        var material = new Material(Shader.Find("Hidden/GreaAnalyzeSpine") ?? throw new InvalidOperationException("Preview shader missing"));
        material.SetFloat("_Straight", straight ? 1 : 0);
        var atlas = Call(Find("Spine.Unity.SpineAtlasAsset"), null, "CreateRuntimeInstance", atlasText, textures, material, true);
        return (UnityEngine.Object)Call(Find("Spine.Unity.SkeletonDataAsset"), null, "CreateRuntimeInstance", data, atlas, true, 0.01f);
    }

    static void Spine(Item item, Row row, out GameObject root)
    {
        root = null;
        var asset = SkeletonAsset(item);
        var data = Call(asset.GetType(), asset, "GetSkeletonData", false) ?? throw new InvalidDataException("The Spine runtime of the project cannot read this skeleton");
        var durations = new List<KeyValuePair<string, float>>();
        foreach (var animation in (IEnumerable)Get(data, "Animations"))
            durations.Add(new KeyValuePair<string, float>((string)Get(animation, "Name"), Convert.ToSingle(Get(animation, "Duration"))));
        row.animations = durations.Select(d => d.Key).ToArray();
        row.durations = durations.Select(d => d.Value).ToArray();
        row.bones = ((IEnumerable)Get(data, "Bones")).Cast<object>().Count();
        row.slots = ((IEnumerable)Get(data, "Slots")).Cast<object>().Count();
        var playable = durations.Where(d => d.Value > 0.05f).ToList();
        if (playable.Count == 0) throw new InvalidDataException("The skeleton has no moving animation");

        root = new GameObject("GreaSkeleton");
        var type = Find("Spine.Unity.SkeletonAnimation");
        Call(type, null, "AddToGameObject", root, asset);
        var component = root.GetComponent(type);
        // Up to 4.2 one component animates and draws; from 4.3 on a second one draws.
        var drawer = type.GetMethod("LateUpdate", BindingFlags.Public | BindingFlags.Instance) != null ? component : root.GetComponent(Find("Spine.Unity.SkeletonRenderer"));
        Call(type, component, "Initialize", true);
        Call(drawer.GetType(), drawer, "LateUpdate");  // in the editor the first one may initialize again
        var state = Get(component, "AnimationState");
        var mesh = root.GetComponent<MeshRenderer>();

        // Up to two animations, the preferred names first (a stand and an action tell a character apart), then the longest.
        var chosen = spec.preferred.Select(word => playable.Where(d => d.Key.ToLowerInvariant().Contains(word)).OrderBy(d => d.Key.Length).Select(d => d.Key).FirstOrDefault())
            .Where(name => name != null).Distinct().Take(2).ToList();
        if (chosen.Count == 0) chosen.Add(playable.OrderByDescending(d => d.Value).First().Key);
        row.played = chosen.ToArray();
        int each = spec.frames / chosen.Count;
        var steps = chosen.Select(name => Math.Max(2, Math.Min(each, Mathf.CeilToInt(playable.First(d => d.Key == name).Value * spec.fps)))).ToArray();
        for (int pass = 0; pass < 2; pass++)
        {
            for (int a = 0; a < chosen.Count; a++)
            {
                var skeleton = Get(component, "Skeleton");
                Call(skeleton.GetType(), skeleton, skeleton.GetType().GetMethods(Any).Any(m => m.Name == "SetToSetupPose") ? "SetToSetupPose" : "SetupPose");
                Call(state.GetType(), state, "ClearTracks");
                Call(state.GetType(), state, "SetAnimation", 0, chosen[a], true);
                for (int f = 0; f < steps[a]; f++)
                {
                    Call(type, component, "Update", f == 0 ? 0f : 1f / spec.fps);
                    Call(drawer.GetType(), drawer, "LateUpdate");
                    if (pass == 0) Include(mesh.bounds);
                    else Save(row);
                }
            }
            if (pass == 0) Frame();
        }
        row.seconds = row.frames / (float)spec.fps;
    }

    // -- particles ----------------------------------------------------------------------------------------------------

    static void Particles(Item item, Row row, out GameObject root)
    {
        root = UnityEngine.Object.Instantiate(AssetDatabase.LoadAssetAtPath<GameObject>(item.path) ?? throw new InvalidDataException("Not imported"));
        root.transform.position = Vector3.zero;
        root.SetActive(true);
        var all = root.GetComponentsInChildren<ParticleSystem>(true);
        var systems = all.Where(s => s.transform.parent == null || s.transform.parent.GetComponentInParent<ParticleSystem>() == null).ToArray();
        float length = Mathf.Clamp(all.Max(s => s.main.duration + s.main.startLifetime.constantMax), 0.5f, spec.frames / (float)spec.fps);
        int steps = Mathf.CeilToInt(length * spec.fps);
        row.played = new[] { "" };
        for (int pass = 0; pass < 2; pass++)
        {
            for (int f = 0; f < steps; f++)
            {
                foreach (var system in systems) system.Simulate((f + 1) / (float)spec.fps, true, true);
                if (pass == 0) { foreach (var renderer in root.GetComponentsInChildren<Renderer>()) if (renderer.bounds.size != Vector3.zero) Include(renderer.bounds); }
                else Save(row);
            }
            if (pass == 0) Frame();
        }
        row.seconds = row.frames / (float)spec.fps;
    }

    // -- framing and pictures -----------------------------------------------------------------------------------------

    static Bounds? seen;

    static void Include(Bounds bounds)
    {
        if (float.IsNaN(bounds.size.x) || bounds.size.x + bounds.size.y <= 0) return;
        if (seen == null) seen = bounds;
        else { var all = seen.Value; all.Encapsulate(bounds); seen = all; }
    }

    static void Frame()
    {
        var all = seen ?? throw new InvalidDataException("Nothing visible");
        seen = null;
        camera.orthographicSize = Mathf.Max(all.extents.x, all.extents.y, 0.01f) * 1.04f;
        camera.transform.position = new Vector3(all.center.x, all.center.y, all.min.z - 100);
    }

    static void Save(Row row)
    {
        camera.Render();
        var previous = RenderTexture.active;
        RenderTexture.active = target;
        picture.ReadPixels(new Rect(0, 0, spec.size, spec.size), 0, 0);
        RenderTexture.active = previous;
        var folder = Path.Combine(spec.output, "frames", row.id);
        Directory.CreateDirectory(folder);
        File.WriteAllBytes(Path.Combine(folder, row.frames.ToString("D3") + ".png"), picture.EncodeToPNG());
        row.frames++;
    }
}
