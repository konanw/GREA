using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

/// <summary>Makes a small 3D town twice, once sound and once with six faults, and writes down what Unity itself counts in it.</summary>
public static class TownBuild
{
    const string Home = "Assets/Town/";
    static readonly string[] Platforms = { "Standalone", "Android", "iPhone", "WebGL" };

    public static void Run()
    {
        PlayerSettings.companyName = "GreaFixture";
        PlayerSettings.productName = "SceneTown";
        PlayerSettings.runInBackground = true;
        PlayerSettings.fullScreenMode = FullScreenMode.Windowed;
        PlayerSettings.enableFrameTimingStats = true;
        Pipeline();
        Parts();
        Make("Good", false);
        Make("Faulty", true);
        AssetDatabase.SaveAssets();
        Truth();
        var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { Home + "Good.unity", Home + "Faulty.unity" }, locationPathName = Path.Combine(Environment.GetEnvironmentVariable("FIXTURE_OUT"), "Town.app"),
            target = BuildTarget.StandaloneOSX, options = Environment.GetEnvironmentVariable("FIXTURE_RELEASE") == "1" ? BuildOptions.None : BuildOptions.Development,
        });
        if (report.summary.result != UnityEditor.Build.Reporting.BuildResult.Succeeded)
            EditorApplication.Exit(1);
    }

    // ---------- parts ----------

    static void Pipeline()
    {
        var renderer = ScriptableObject.CreateInstance<UniversalRendererData>();
        AssetDatabase.CreateAsset(renderer, Home + "Renderer.asset");
        ResourceReloader.ReloadAllNullIn(renderer, UniversalRenderPipelineAsset.packagePath);
        var pipeline = UniversalRenderPipelineAsset.Create(renderer);
        AssetDatabase.CreateAsset(pipeline, Home + "Pipeline.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        for (var level = 0; level < QualitySettings.names.Length; level++)
        {
            QualitySettings.SetQualityLevel(level);
            QualitySettings.renderPipeline = pipeline;
            QualitySettings.vSyncCount = 0;
        }
    }

    static void Parts()
    {
        AssetDatabase.CreateAsset(Ball(20, 15), Home + "House.asset");           // 600 triangles
        AssetDatabase.CreateAsset(Ball(10, 5), Home + "HouseFar.asset");         // 100
        AssetDatabase.CreateAsset(Ball(200, 150), Home + "Statue.asset");        // 60,000
        File.WriteAllText(Home + "Well.obj", Boxes("Stones", "Roof"));
        Picture("Wall.png", 512, false);
        Picture("Leaf.png", 256, true);
        Picture("Sign.png", 2048, true);
        Picture("Odd.png", 240, true, 200);
        AssetDatabase.Refresh();
        Import("Sign.png", importer => importer.textureCompression = TextureImporterCompression.Uncompressed);
        Import("Odd.png", importer => (importer.npotScale, importer.mipmapEnabled) = (TextureImporterNPOTScale.None, false));
        Import("Leaf.png", importer => importer.textureCompression = TextureImporterCompression.CompressedHQ);
        Surface("Wall", "Wall.png", Color.white, false);
        Surface("Leaf", "Leaf.png", new Color(.4f, .7f, .3f, .5f), true);
        Surface("Fog", "Leaf.png", new Color(1, 1, 1, .08f), true);
        Surface("Sign", "Sign.png", Color.white, false);
        Surface("Odd", "Odd.png", Color.white, false);
        for (var index = 0; index < 70; index++)
            Surface("Tile" + index, "Wall.png", Color.HSVToRGB(index / 70f, .5f, .9f), false);
    }

    /// <summary>A closed ball of sides times rings times two triangles, some of them without area at the poles.</summary>
    static Mesh Ball(int sides, int rings)
    {
        var points = new List<Vector3>();
        var spots = new List<Vector2>();
        var corners = new List<int>();
        for (var ring = 0; ring <= rings; ring++)
            for (var side = 0; side <= sides; side++)
            {
                float turn = side * 2 * Mathf.PI / sides, tilt = ring * Mathf.PI / rings;
                points.Add(new Vector3(Mathf.Sin(tilt) * Mathf.Cos(turn), Mathf.Cos(tilt) + 1, Mathf.Sin(tilt) * Mathf.Sin(turn)));
                spots.Add(new Vector2((float)side / sides, (float)ring / rings));
            }
        for (var ring = 0; ring < rings; ring++)
            for (var side = 0; side < sides; side++)
            {
                int here = ring * (sides + 1) + side, below = here + sides + 1;
                corners.AddRange(new[] { here, here + 1, below, below, here + 1, below + 1 });
            }
        var mesh = new Mesh { indexFormat = IndexFormat.UInt32 };
        mesh.SetVertices(points);
        mesh.SetUVs(0, spots);
        mesh.SetTriangles(corners, 0);
        mesh.RecalculateNormals();
        mesh.RecalculateBounds();
        return mesh;
    }

    static string Boxes(params string[] names)
    {
        var text = new StringBuilder();
        for (var index = 0; index < names.Length; index++)
        {
            text.Append("o ").Append(names[index]).Append('\n');
            for (var corner = 0; corner < 8; corner++)
                text.Append($"v {(corner & 1) + index * 2} {corner >> 1 & 1} {corner >> 2}\n");
            foreach (var face in new[] { "1 3 4 2", "5 6 8 7", "1 2 6 5", "3 7 8 4", "1 5 7 3", "2 4 8 6" })
                text.Append("f ").Append(string.Join(" ", face.Split(' ').Select(one => int.Parse(one) + index * 8))).Append('\n');
        }
        return text.ToString();
    }

    static void Picture(string name, int size, bool seeThrough, int height = 0)
    {
        height = height == 0 ? size : height;
        var picture = new Texture2D(size, height, seeThrough ? TextureFormat.RGBA32 : TextureFormat.RGB24, false);
        for (var y = 0; y < height; y++)
            for (var x = 0; x < size; x++)
                picture.SetPixel(x, y, (x / 32 + y / 32) % 2 == 0 ? new Color(.8f, .75f, .6f, .6f) : new Color(.6f, .5f, .4f, 1));
        File.WriteAllBytes(Home + name, picture.EncodeToPNG());
    }

    static void Import(string name, Action<TextureImporter> change)
    {
        var importer = (TextureImporter)AssetImporter.GetAtPath(Home + name);
        change(importer);
        importer.SaveAndReimport();
    }

    static void Surface(string name, string picture, Color colour, bool seeThrough)
    {
        var material = new Material(Shader.Find("Universal Render Pipeline/" + (seeThrough ? "Unlit" : "Simple Lit"))) { color = colour, mainTexture = AssetDatabase.LoadAssetAtPath<Texture2D>(Home + picture) };
        if (seeThrough)
        {
            material.SetFloat("_Surface", 1);
            material.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha);
            material.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
            material.SetFloat("_ZWrite", 0);
            material.SetOverrideTag("RenderType", "Transparent");
            material.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
            material.renderQueue = (int)RenderQueue.Transparent;
        }
        AssetDatabase.CreateAsset(material, Home + name + ".mat");
    }

    // ---------- scenes ----------

    static T Load<T>(string name) where T : UnityEngine.Object => AssetDatabase.LoadAssetAtPath<T>(Home + name);

    static GameObject Thing(string name, Mesh mesh, Vector3 at, float size, params string[] materials)
    {
        var made = new GameObject(name, typeof(MeshFilter), typeof(MeshRenderer));
        made.GetComponent<MeshFilter>().sharedMesh = mesh;
        made.GetComponent<MeshRenderer>().sharedMaterials = materials.Select(material => Load<Material>(material + ".mat")).ToArray();
        made.transform.position = at;
        made.transform.localScale = Vector3.one * size;
        return made;
    }

    static Mesh BuiltIn(PrimitiveType kind)
    {
        var made = GameObject.CreatePrimitive(kind);
        var mesh = made.GetComponent<MeshFilter>().sharedMesh;
        UnityEngine.Object.DestroyImmediate(made);
        return mesh;
    }

    static void Make(string name, bool faulty)
    {
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        ((UniversalRenderPipelineAsset)GraphicsSettings.defaultRenderPipeline).shadowDistance = 60;
        var camera = new GameObject("Main Camera", typeof(Camera)) { tag = "MainCamera" };
        camera.transform.SetPositionAndRotation(new Vector3(0, 6, -14), Quaternion.Euler(18, 0, 0));
        camera.GetComponent<Camera>().backgroundColor = new Color(.6f, .75f, .9f);
        camera.GetComponent<Camera>().clearFlags = CameraClearFlags.SolidColor;
        new GameObject("Game").AddComponent<TownGame>().rests = !faulty;
        var hud = new GameObject("Hud", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
        hud.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
        hud.layer = LayerMask.NameToLayer("UI");
        var title = new GameObject("Title", typeof(Text)) { layer = hud.layer };
        title.transform.SetParent(hud.transform, false);
        camera.GetComponent<Camera>().cullingMask = ~(1 << hud.layer);
        new GameObject("EventSystem", typeof(UnityEngine.EventSystems.EventSystem), typeof(UnityEngine.EventSystems.StandaloneInputModule));

        Thing("Ground", BuiltIn(PrimitiveType.Plane), Vector3.zero, 4, "Wall");
        var prefab = House();
        for (var index = 0; index < 12; index++)
        {
            var house = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
            house.name = "House " + index;
            house.transform.position = new Vector3(index % 4 * 5 - 7.5f, 0, index / 4 * 6);
        }
        PrefabUtility.InstantiatePrefab(Load<GameObject>("Well.obj"));
        Thing("Tree", BuiltIn(PrimitiveType.Sphere), new Vector3(3, 1, -4), 2, "Leaf");
        Thing("Poster", BuiltIn(PrimitiveType.Quad), new Vector3(-4, 1, -5), 2, "Odd");
        var smoke = new GameObject("Smoke", typeof(ParticleSystem));
        var most = smoke.GetComponent<ParticleSystem>().main;
        most.maxParticles = 40;
        smoke.GetComponent<ParticleSystemRenderer>().sharedMaterial = Load<Material>("Fog.mat");
        var sun = new GameObject("Sun", typeof(Light)).GetComponent<Light>();
        sun.type = LightType.Directional;
        sun.transform.rotation = Quaternion.Euler(50, 30, 0);
        if (faulty)
        {
            sun.shadows = LightShadows.Soft;
            Thing("Statue", Load<Mesh>("Statue.asset"), new Vector3(0, 0, -5), 1.5f, "Wall");
            Thing("Sign", BuiltIn(PrimitiveType.Quad), new Vector3(-2, 1.5f, -6), 2, "Sign");
            for (var index = 0; index < 20; index++)
                Thing("Fog " + index, BuiltIn(PrimitiveType.Quad), new Vector3(1, 3, -9 + index * .1f), .5f + index * .35f, "Fog");
            for (var index = 0; index < 70; index++)
                Thing("Tile " + index, BuiltIn(PrimitiveType.Quad), new Vector3(index % 14 - 6.5f, .5f + index / 14, 16), .9f, "Tile" + index);
        }
        EditorSceneManager.SaveScene(scene, Home + name + ".unity");
    }

    static GameObject House()
    {
        var made = AssetDatabase.LoadAssetAtPath<GameObject>(Home + "House.prefab");
        if (made != null)
            return made;
        var house = new GameObject("House", typeof(LODGroup));
        var near = Thing("Near", Load<Mesh>("House.asset"), Vector3.zero, 1.5f, "Wall");
        var far = Thing("Far", Load<Mesh>("HouseFar.asset"), Vector3.zero, 1.5f, "Wall");
        near.transform.SetParent(house.transform);
        far.transform.SetParent(house.transform);
        house.GetComponent<LODGroup>().SetLODs(new[] { new LOD(.2f, new[] { near.GetComponent<Renderer>() }), new LOD(.01f, new[] { far.GetComponent<Renderer>() }) });
        made = PrefabUtility.SaveAsPrefabAsset(house, Home + "House.prefab");
        UnityEngine.Object.DestroyImmediate(house);
        return made;
    }

    // ---------- what Unity itself counts ----------

    static void Truth()
    {
        var text = new StringBuilder("{\"scenes\":{");
        text.Append(string.Join(",", new[] { "Good", "Faulty" }.Select(name =>
        {
            EditorSceneManager.OpenScene(Home + name + ".unity");
            var far = UnityEngine.Object.FindObjectsByType<LODGroup>(FindObjectsInactive.Exclude, FindObjectsSortMode.None).SelectMany(group => group.GetLODs().Skip(1)).SelectMany(level => level.renderers).ToArray();
            var drawn = UnityEngine.Object.FindObjectsByType<MeshRenderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None).Where(one => one.enabled && !far.Contains(one)).ToArray();
            var all = UnityEngine.Object.FindObjectsByType<Renderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None).Where(one => !far.Contains(one)).ToArray();
            var triangles = drawn.Sum(one => Enumerable.Range(0, one.GetComponent<MeshFilter>().sharedMesh.subMeshCount).Sum(part => (long)one.GetComponent<MeshFilter>().sharedMesh.GetIndexCount(part) / 3));
            var materials = all.SelectMany(one => one.sharedMaterials).Where(one => one != null).Distinct().Count();
            return $"\"{name}\":{{\"triangles\":{triangles},\"materials\":{materials},\"draws\":{all.Sum(one => one.sharedMaterials.Count(material => material != null))}}}";
        })));
        text.Append("},\"textures\":{").Append(string.Join(",", AssetDatabase.FindAssets("t:Texture2D", new[] { "Assets" }).Select(AssetDatabase.GUIDToAssetPath).Distinct().OrderBy(one => one, StringComparer.Ordinal).Select(Formats)));
        text.Append("},\"meshes\":{").Append(string.Join(",", AssetDatabase.FindAssets("t:Mesh", new[] { "Assets" }).Select(AssetDatabase.GUIDToAssetPath).Distinct().OrderBy(one => one, StringComparer.Ordinal).Select(Counted))).Append("}}");
        var folder = Directory.CreateDirectory(Environment.GetEnvironmentVariable("FIXTURE_OUT")).FullName;
        File.WriteAllText(Path.Combine(folder, "truth.json"), text.ToString());
    }

    static string Formats(string path)
    {
        var rows = new List<string>();
        if (AssetImporter.GetAtPath(path) is TextureImporter importer)
            foreach (var platform in Platforms)
            {
                var settings = importer.GetPlatformTextureSettings(platform);
                var format = settings.overridden && settings.format != TextureImporterFormat.Automatic ? settings.format : importer.GetAutomaticFormat(platform);
                rows.Add($"\"{platform}\":\"{format}\"");
            }
        var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(path);
        var stored = typeof(Editor).Assembly.GetType("UnityEditor.TextureUtil").GetMethod("GetStorageMemorySizeLong").Invoke(null, new object[] { texture });
        rows.Add($"\"loaded\":[{texture.width},{texture.height},{texture.mipmapCount},{stored},\"{texture.format}\"]");
        return $"\"{path}\":{{{string.Join(",", rows)}}}";
    }

    static string Counted(string path) => $"\"{path}\":[" + string.Join(",", AssetDatabase.LoadAllAssetsAtPath(path).OfType<Mesh>().Select(mesh =>
    {
        AssetDatabase.TryGetGUIDAndLocalFileIdentifier(mesh, out _, out long ident);
        return $"[\"{mesh.name.Replace("\"", "'")}\",{ident},{Enumerable.Range(0, mesh.subMeshCount).Sum(part => mesh.GetTopology(part) == MeshTopology.Triangles ? (long)mesh.GetIndexCount(part) / 3 : 0)}]";
    })) + "]";
}
