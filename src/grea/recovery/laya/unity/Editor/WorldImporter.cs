using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using Game.Presentation;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using Object = UnityEngine.Object;

namespace Grea
{
    /// <summary>Builds the meshes, materials, animations, Prefabs and scenes listed in world-plan.json. All values were worked out
    /// before; this script only creates what the plan says. It is not needed afterwards and can be deleted with its folder.</summary>
    public static class WorldImporter
    {
        const string PlanPath = "Assets/Game/Editor/Conversion/world-plan.json";
        const string Readback = "Analysis/Readback/world-import.json";
        const string Verification = "Analysis/Readback/world-verification.json";
        const string Pipeline = "Assets/Game/Content/Data/Rendering";

        // The plan ------------------------------------------------------------------------------------------------------

        [Serializable] sealed class Plan { public TextureRow[] textures; public MaterialRow[] materials; public FileRow[] meshes; public ClipRow[] clips; public ControllerRow[] controllers; public FileRow[] prefabs, scenes; }
        [Serializable] sealed class TextureRow { public string path; }
        [Serializable] sealed class Picture { public string name, path; }
        [Serializable] sealed class VectorRow { public string name; public float[] value; }
        [Serializable] sealed class NumberRow { public string name; public float value; }
        [Serializable] sealed class MaterialRow { public string path, shader; public int queue; public Picture[] textures; public VectorRow[] vectors; public NumberRow[] numbers; }
        [Serializable] sealed class FileRow { public string path, file; }
        [Serializable] sealed class EventRow { public float time, number; public string name, text; }
        [Serializable] sealed class ClipRow { public string path, file; public float length; public int rate; public bool loop; public EventRow[] events; }
        [Serializable] sealed class StateRow { public string name, clip; }
        [Serializable] sealed class LayerRow { public string name; public float weight; public bool adds; public StateRow[] states; }
        [Serializable] sealed class ControllerRow { public string path; public LayerRow[] layers; }
        [Serializable] sealed class MeshRow { public string mesh; public string[] materials; public bool casts, receives, shown; public int lightmap, root; public float[] lightmapPlace, bounds; public int[] bones; }
        [Serializable] sealed class CameraRow { public float view, near, far, height; public bool flat; public float[] color, port; public int clear; }
        [Serializable] sealed class LightRow { public string kind; public float[] color; public float strength, range, angle; }
        [Serializable] sealed class AnimatorRow { public string controller; public bool play, always; }
        [Serializable] sealed class ColliderRow { public string kind; public float[] center, size; public float radius, height; public int axis; public bool trigger, convex; public string mesh; }
        [Serializable] sealed class BodyRow { public float mass, drag, turnDrag; public bool held, falls; }
        [Serializable] sealed class TrailRow { public float time, distance, width; public int mode; public bool steps; public float[] widthKeys, colors, alphas; public string[] materials; }
        [Serializable] sealed class Range { public string kind; public float low, high; public float[] lowKeys, highKeys; }
        [Serializable] sealed class Shade { public float[] colors, alphas; }
        [Serializable] sealed class ShapeRow { public int kind; public float radius, angle, length, arc; public float[] box; public bool random, shell; }
        [Serializable] sealed class SheetRow { public int[] tiles; public Range frame, start; public int cycles; }
        [Serializable] sealed class ParticleRenderRow { public int mode, align; public float stretch, stretchSpeed, order; public string material, mesh; }
        [Serializable]
        sealed class ParticleRow
        {
            public float duration, gravity, rate, speedScale;
            public bool loop, prewarm, emits, world, play, velocityWorld;
            public int most, scaling;
            public long seed;
            public Range delay, lifetime, speed;
            public Range[] size, rotation, sizeOver, velocityOver, rotationOver;
            public float[] color, bursts;
            public Shade[] colorOver;
            public ShapeRow[] shape;
            public SheetRow[] sheet;
            public ParticleRenderRow[] renderer;
        }
        [Serializable]
        sealed class NodeRow
        {
            public string name;
            public int parent, layer;
            public bool active, @fixed;
            public float[] position, rotation, scale;
            public MeshRow[] mesh, skin;
            public CameraRow[] camera;
            public LightRow[] light;
            public AnimatorRow[] animator;
            public ColliderRow[] colliders;
            public BodyRow[] body;
            public TrailRow[] trail;
            public ParticleRow[] particle;
        }
        [Serializable] sealed class PrefabRow { public string path, name; public NodeRow[] nodes; }
        [Serializable] sealed class SceneRow { public string path, name; public NodeRow[] nodes; public string[] lightmaps; public float[] ambient, fogColor; public bool fog; public float fogStart, fogRange; }

        [Serializable] sealed class Problem { public string asset, message; }
        [Serializable] sealed class Result { public string status, unity; public int textures, materials, meshes, clips, controllers, prefabs, scenes, nodes, missingScripts, missingReferences; public List<Problem> problems = new(); }

        // Running -------------------------------------------------------------------------------------------------------

        static bool batch;
        static Result result;

        [MenuItem("Tools/Convert/Import world")]
        public static void Import() => Guarded(Run, Readback);

        /// <summary>For the command line. The Editor closes by itself; do not pass -quit.</summary>
        public static void ImportBatch()
        {
            batch = true;
            Import();
        }

        public static void VerifyBatch()
        {
            batch = true;
            Guarded(Verify, Verification);
        }

        static void Guarded(Action action, string path)
        {
            result = new Result { status = "completed", unity = Application.unityVersion };
            try
            {
                action();
            }
            catch (Exception error)
            {
                Debug.LogException(error);
                result.status = "failed";
                result.problems.Insert(0, new Problem { asset = "", message = error.ToString() });
            }
            if (result.status == "completed" && result.problems.Count > 0) result.status = "completed_with_problems";
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllText(path, JsonUtility.ToJson(result, true));
            if (batch) EditorApplication.Exit(result.status == "failed" ? 1 : 0);
        }

        static void Note(string asset, string message) => result.problems.Add(new Problem { asset = asset, message = message });

        static void Run()
        {
            var plan = JsonUtility.FromJson<Plan>(File.ReadAllText(PlanPath));
            PreparePipeline();
            Together(plan.meshes, row => Save(ReadMesh(row), row.path));
            Together(plan.materials, MakeMaterial);
            var shaders = MaterialKinds(plan);
            Together(plan.clips, row => Save(ReadClip(row, shaders), row.path));
            foreach (var row in plan.controllers) MakeController(row);
            Together(plan.prefabs, row => MakePrefab(JsonUtility.FromJson<PrefabRow>(File.ReadAllText(row.file))));
            foreach (var row in plan.scenes) MakeScene(JsonUtility.FromJson<SceneRow>(File.ReadAllText(row.file)));
            result.textures = plan.textures.Length;
            result.materials = plan.materials.Length;
            result.meshes = plan.meshes.Length;
            result.clips = plan.clips.Length;
            result.controllers = plan.controllers.Length;
            result.prefabs = plan.prefabs.Length;
            result.scenes = plan.scenes.Length;
            AssetDatabase.SaveAssets();
        }

        /// <summary>Makes assets in portions: the import runs once per portion, and what is no longer used leaves the memory.</summary>
        static void Together<T>(T[] rows, Action<T> make)
        {
            const int portion = 400;
            for (var start = 0; start < rows.Length; start += portion)
            {
                AssetDatabase.StartAssetEditing();
                try
                {
                    foreach (var row in rows.Skip(start).Take(portion)) make(row);
                }
                finally
                {
                    AssetDatabase.StopAssetEditing();
                }
                EditorUtility.UnloadUnusedAssetsImmediate();
                Debug.Log($"WORLD {typeof(T).Name} {Mathf.Min(start + portion, rows.Length)}/{rows.Length}");
            }
        }

        static void PreparePipeline()
        {
            PlayerSettings.colorSpace = ColorSpace.Gamma; // the source mixes colors without converting them
            if (GraphicsSettings.defaultRenderPipeline) return;
            Folder(Pipeline + "/x");
            var renderer = ScriptableObject.CreateInstance<UniversalRendererData>();
            AssetDatabase.CreateAsset(renderer, Pipeline + "/WorldRenderer.asset");
            var pipeline = UniversalRenderPipelineAsset.Create(renderer);
            AssetDatabase.CreateAsset(pipeline, Pipeline + "/WorldPipeline.asset");
            GraphicsSettings.defaultRenderPipeline = pipeline;
        }

        // Assets --------------------------------------------------------------------------------------------------------

        static void Folder(string path) => Directory.CreateDirectory(Path.GetDirectoryName(path)!);

        static void Save(Object asset, string path)
        {
            Folder(path);
            asset.name = Path.GetFileNameWithoutExtension(path);
            AssetDatabase.CreateAsset(asset, path);
        }

        static T Load<T>(string path) where T : Object
        {
            if (string.IsNullOrEmpty(path)) return null;
            var asset = AssetDatabase.LoadAssetAtPath<T>(path);
            if (!asset) Note(path, "Not found after the import");
            return asset;
        }

        static Mesh ReadMesh(FileRow row)
        {
            using var file = new BinaryReader(File.OpenRead(row.file));
            var count = file.ReadInt32();
            bool normals = file.ReadByte() > 0, colors = file.ReadByte() > 0, first = file.ReadByte() > 0, second = file.ReadByte() > 0, weights = file.ReadByte() > 0, tangents = file.ReadByte() > 0;
            var mesh = new Mesh { indexFormat = count > 65535 ? IndexFormat.UInt32 : IndexFormat.UInt16 };
            mesh.SetVertices(Many(count, () => new Vector3(file.ReadSingle(), file.ReadSingle(), file.ReadSingle())));
            if (normals) mesh.SetNormals(Many(count, () => new Vector3(file.ReadSingle(), file.ReadSingle(), file.ReadSingle())));
            if (colors) mesh.SetColors(Many(count, () => new Color(file.ReadSingle(), file.ReadSingle(), file.ReadSingle(), file.ReadSingle())));
            if (first) mesh.SetUVs(0, Many(count, () => new Vector2(file.ReadSingle(), file.ReadSingle())));
            if (second) mesh.SetUVs(1, Many(count, () => new Vector2(file.ReadSingle(), file.ReadSingle())));
            if (weights)
            {
                var parts = Many(count, () => new Vector4(file.ReadSingle(), file.ReadSingle(), file.ReadSingle(), file.ReadSingle()));
                mesh.boneWeights = parts.Select(part => new BoneWeight
                {
                    weight0 = part.x, weight1 = part.y, weight2 = part.z, weight3 = part.w,
                    boneIndex0 = file.ReadByte(), boneIndex1 = file.ReadByte(), boneIndex2 = file.ReadByte(), boneIndex3 = file.ReadByte(),
                }).ToArray();
            }
            mesh.subMeshCount = file.ReadUInt16();
            for (var part = 0; part < mesh.subMeshCount; part++) mesh.SetTriangles(Many(file.ReadInt32(), file.ReadInt32), part);
            var poses = Many(file.ReadUInt16(), () =>
            {
                var pose = new Matrix4x4();
                for (var place = 0; place < 16; place++) pose[place] = file.ReadSingle();
                return pose;
            });
            if (poses.Count > 0) mesh.bindposes = poses.ToArray();
            if (tangents) mesh.RecalculateTangents();
            mesh.RecalculateBounds();
            return mesh;
        }

        static List<T> Many<T>(int count, Func<T> read)
        {
            var list = new List<T>(count);
            for (var index = 0; index < count; index++) list.Add(read());
            return list;
        }

        static void MakeMaterial(MaterialRow row)
        {
            var shader = Shader.Find(row.shader);
            if (!shader)
            {
                Note(row.path, "Shader not found: " + row.shader);
                shader = Shader.Find("Game/World/Textured");
            }
            var material = new Material(shader) { renderQueue = row.queue };
            foreach (var picture in row.textures)
                if (material.HasProperty(picture.name)) material.SetTexture(picture.name, Load<Texture2D>(picture.path));
            foreach (var vector in row.vectors)
            {
                var value = new Vector4(vector.value[0], vector.value[1], vector.value.Length > 2 ? vector.value[2] : 0, vector.value.Length > 3 ? vector.value[3] : 1);
                if (vector.name.EndsWith("_ST") && material.HasProperty(vector.name[..^3]))
                {
                    material.SetTextureScale(vector.name[..^3], new Vector2(value.x, value.y));
                    material.SetTextureOffset(vector.name[..^3], new Vector2(value.z, value.w));
                }
                else if (material.HasProperty(vector.name)) material.SetVector(vector.name, value);
            }
            foreach (var number in row.numbers)
                if (material.HasProperty(number.name)) material.SetFloat(number.name, number.value);
            Save(material, row.path);
        }

        /// <summary>Property names that hold a color: their curves end in r, g, b and a, those of other vectors in x, y, z and w.</summary>
        static HashSet<string> MaterialKinds(Plan plan)
        {
            var colors = new HashSet<string>();
            foreach (var shader in plan.materials.Select(row => row.shader).Distinct().Select(Shader.Find).Where(shader => shader))
                for (var index = 0; index < shader.GetPropertyCount(); index++)
                    if (shader.GetPropertyType(index) == ShaderPropertyType.Color) colors.Add(shader.GetPropertyName(index));
            return colors;
        }

        static AnimationClip ReadClip(ClipRow row, HashSet<string> colors)
        {
            var clip = new AnimationClip { frameRate = row.rate };
            using var file = new BinaryReader(File.OpenRead(row.file));
            string Text() => Encoding.UTF8.GetString(file.ReadBytes(file.ReadUInt16()));
            var renderers = new[] { typeof(MeshRenderer), typeof(SkinnedMeshRenderer), typeof(ParticleSystemRenderer), typeof(TrailRenderer) };
            var bindings = new List<EditorCurveBinding>();
            var curves = new List<AnimationCurve>();
            for (var left = file.ReadInt32(); left > 0; left--)
            {
                var path = Text();
                int kind = file.ReadByte(), what = file.ReadByte();
                var property = Text();
                var weighted = file.ReadByte() > 0;
                var keys = Many(file.ReadInt32(), () =>
                {
                    var key = new Keyframe(file.ReadSingle(), file.ReadSingle(), file.ReadSingle(), file.ReadSingle());
                    if (weighted) (key.weightedMode, key.inWeight, key.outWeight) = ((WeightedMode)file.ReadByte(), file.ReadSingle(), file.ReadSingle());
                    return key;
                }).ToArray();
                if (kind == 3)
                {
                    var dot = property.LastIndexOf('.');
                    if (dot > 0 && colors.Contains(property[..dot])) property = property[..(dot + 1)] + "rgba"["xyzw".IndexOf(property[dot + 1])];
                    property = "material." + property;
                }
                bindings.Add(new EditorCurveBinding { path = path, propertyName = property, type = kind == 0 ? typeof(Transform) : kind == 1 ? typeof(GameObject) : renderers[what] });
                curves.Add(new AnimationCurve(keys));
            }
            AnimationUtility.SetEditorCurves(clip, bindings.ToArray(), curves.ToArray());
            var settings = AnimationUtility.GetAnimationClipSettings(clip);
            settings.loopTime = row.loop;
            settings.stopTime = Mathf.Max(row.length, 1f / row.rate);
            AnimationUtility.SetAnimationClipSettings(clip, settings);
            if (row.events.Length > 0)
                AnimationUtility.SetAnimationEvents(clip, row.events.Select(item => new AnimationEvent { time = item.time, functionName = item.name, stringParameter = item.text, floatParameter = item.number,
                    messageOptions = SendMessageOptions.DontRequireReceiver }).ToArray());
            return clip;
        }

        static void MakeController(ControllerRow row)
        {
            Folder(row.path);
            var controller = AnimatorController.CreateAnimatorControllerAtPath(row.path);
            for (var index = 1; index < row.layers.Length; index++) controller.AddLayer(row.layers[index].name);
            var layers = controller.layers;
            for (var index = 0; index < row.layers.Length; index++)
            {
                layers[index].name = row.layers[index].name;
                layers[index].defaultWeight = index == 0 ? 1 : row.layers[index].weight;
                layers[index].blendingMode = row.layers[index].adds ? AnimatorLayerBlendingMode.Additive : AnimatorLayerBlendingMode.Override;
                foreach (var state in row.layers[index].states) layers[index].stateMachine.AddState(state.name).motion = Load<AnimationClip>(state.clip);
            }
            controller.layers = layers;
            EditorUtility.SetDirty(controller);
        }

        // Objects -------------------------------------------------------------------------------------------------------

        static Vector3 Three(float[] value) => new(value[0], value[1], value[2]);

        static GameObject[] Create(NodeRow[] rows)
        {
            var objects = new GameObject[rows.Length];
            for (var index = 0; index < rows.Length; index++)
            {
                var row = rows[index];
                var made = objects[index] = new GameObject(row.name) { layer = Mathf.Clamp(row.layer, 0, 31), isStatic = row.@fixed };
                if (row.parent >= 0) made.transform.SetParent(objects[row.parent].transform, false);
                made.transform.localPosition = Three(row.position);
                made.transform.localRotation = new Quaternion(row.rotation[0], row.rotation[1], row.rotation[2], row.rotation[3]).normalized;
                made.transform.localScale = Three(row.scale);
                result.nodes++;
            }
            for (var index = 0; index < rows.Length; index++) Fill(rows[index], objects[index], objects);
            for (var index = 0; index < rows.Length; index++) objects[index].SetActive(rows[index].active);
            return objects;
        }

        /// <summary>Lists that the plan leaves out are empty.</summary>
        static void Complete(NodeRow row)
        {
            row.mesh ??= Array.Empty<MeshRow>();
            row.skin ??= Array.Empty<MeshRow>();
            row.camera ??= Array.Empty<CameraRow>();
            row.light ??= Array.Empty<LightRow>();
            row.animator ??= Array.Empty<AnimatorRow>();
            row.colliders ??= Array.Empty<ColliderRow>();
            row.particle ??= Array.Empty<ParticleRow>();
            row.body ??= Array.Empty<BodyRow>();
            row.trail ??= Array.Empty<TrailRow>();
            foreach (var part in row.particle)
            {
                part.sizeOver ??= Array.Empty<Range>();
                part.velocityOver ??= Array.Empty<Range>();
                part.rotationOver ??= Array.Empty<Range>();
                part.colorOver ??= Array.Empty<Shade>();
                part.shape ??= Array.Empty<ShapeRow>();
                part.sheet ??= Array.Empty<SheetRow>();
            }
        }

        static void Fill(NodeRow row, GameObject made, GameObject[] objects)
        {
            Complete(row);
            foreach (var mesh in row.mesh)
            {
                made.AddComponent<MeshFilter>().sharedMesh = Load<Mesh>(mesh.mesh);
                Dress(made.AddComponent<MeshRenderer>(), mesh);
            }
            foreach (var skin in row.skin)
            {
                var renderer = made.AddComponent<SkinnedMeshRenderer>();
                renderer.sharedMesh = Load<Mesh>(skin.mesh);
                renderer.bones = skin.bones.Select(bone => bone >= 0 ? objects[bone].transform : null).ToArray();
                if (skin.root >= 0) renderer.rootBone = objects[skin.root].transform;
                Dress(renderer, skin);
                if (skin.bounds is { Length: 6 })
                {
                    var bounds = new Bounds();
                    bounds.SetMinMax(Three(skin.bounds), new Vector3(skin.bounds[3], skin.bounds[4], skin.bounds[5]));
                    renderer.localBounds = bounds;
                }
            }
            foreach (var view in row.camera)
            {
                var camera = made.AddComponent<Camera>();
                camera.fieldOfView = view.view;
                camera.nearClipPlane = view.near;
                camera.farClipPlane = view.far;
                camera.orthographic = view.flat;
                camera.orthographicSize = view.height;
                camera.backgroundColor = new Color(view.color[0], view.color[1], view.color[2], view.color[3]);
                camera.clearFlags = view.clear == 1 ? CameraClearFlags.Skybox : view.clear == 0 ? CameraClearFlags.SolidColor : view.clear == 2 ? CameraClearFlags.Depth : CameraClearFlags.Nothing;
                camera.rect = new Rect(view.port[0], 1 - view.port[1] - view.port[3], view.port[2], view.port[3]);
            }
            foreach (var lamp in row.light)
            {
                var light = made.AddComponent<Light>();
                light.type = lamp.kind == "sun" ? LightType.Directional : lamp.kind == "point" ? LightType.Point : LightType.Spot;
                light.color = new Color(lamp.color[0], lamp.color[1], lamp.color[2]);
                light.intensity = lamp.strength;
                light.range = lamp.range;
                light.spotAngle = lamp.angle;
            }
            foreach (var row2 in row.animator)
            {
                var animator = made.AddComponent<Animator>();
                animator.runtimeAnimatorController = Load<RuntimeAnimatorController>(row2.controller);
                animator.cullingMode = row2.always ? AnimatorCullingMode.AlwaysAnimate : AnimatorCullingMode.CullUpdateTransforms;
                animator.enabled = row2.play;
            }
            foreach (var part in row.body)
            {
                var body = made.AddComponent<Rigidbody>();
                (body.mass, body.linearDamping, body.angularDamping, body.isKinematic, body.useGravity) = (part.mass, part.drag, part.turnDrag, part.held, part.falls);
            }
            foreach (var shape in row.colliders) AddCollider(made, shape);
            foreach (var part in row.trail) AddTrail(made, part);
            foreach (var particle in row.particle) AddParticles(made, particle);
        }

        static void Dress(Renderer renderer, MeshRow row)
        {
            renderer.sharedMaterials = row.materials.Select(Load<Material>).ToArray();
            renderer.shadowCastingMode = row.casts ? ShadowCastingMode.On : ShadowCastingMode.Off;
            renderer.receiveShadows = row.receives;
            renderer.enabled = row.shown;
            if (row.lightmap >= 0)
                renderer.gameObject.AddComponent<BakedLight>().Set(row.lightmap, new Vector4(row.lightmapPlace[0], row.lightmapPlace[1], row.lightmapPlace[2], row.lightmapPlace[3]));
        }

        static void AddTrail(GameObject made, TrailRow row)
        {
            var trail = made.AddComponent<TrailRenderer>();
            (trail.time, trail.minVertexDistance, trail.widthMultiplier) = (row.time, row.distance, row.width);
            trail.textureMode = row.mode == 1 ? LineTextureMode.Tile : LineTextureMode.Stretch;
            trail.widthCurve = new AnimationCurve(Enumerable.Range(0, row.widthKeys.Length / 4)
                .Select(index => new Keyframe(row.widthKeys[index * 4], row.widthKeys[index * 4 + 1], row.widthKeys[index * 4 + 2], row.widthKeys[index * 4 + 3])).ToArray());
            var colors = Shades(new Shade { colors = row.colors, alphas = row.alphas });
            if (row.steps) colors.mode = GradientMode.Fixed;
            trail.colorGradient = colors;
            trail.sharedMaterials = row.materials.Select(Load<Material>).ToArray();
        }

        static void AddCollider(GameObject made, ColliderRow row)
        {
            Collider collider;
            switch (row.kind)
            {
                case "sphere":
                    var sphere = made.AddComponent<SphereCollider>();
                    (sphere.center, sphere.radius, collider) = (Three(row.center), row.radius, sphere);
                    break;
                case "capsule":
                    var capsule = made.AddComponent<CapsuleCollider>();
                    (capsule.center, capsule.radius, capsule.height, capsule.direction, collider) = (Three(row.center), row.radius, row.height, row.axis, capsule);
                    break;
                case "mesh":
                    var hull = made.AddComponent<MeshCollider>();
                    if (!string.IsNullOrEmpty(row.mesh)) hull.sharedMesh = Load<Mesh>(row.mesh);
                    hull.convex = row.convex || row.trigger || made.TryGetComponent<Rigidbody>(out var body) && !body.isKinematic;
                    collider = hull;
                    break;
                default:
                    var box = made.AddComponent<BoxCollider>();
                    (box.center, box.size, collider) = (Three(row.center), Three(row.size), box);
                    break;
            }
            collider.isTrigger = row.trigger;
        }

        // Particles -----------------------------------------------------------------------------------------------------

        static AnimationCurve Curve(float[] keys)
        {
            var made = new Keyframe[keys.Length / 2];
            for (var index = 0; index < made.Length; index++) made[index] = new Keyframe(keys[index * 2], keys[index * 2 + 1]);
            for (var index = 0; index < made.Length; index++) // the source draws straight lines between its keys
            {
                if (index > 0) made[index].inTangent = made[index - 1].outTangent = (made[index].value - made[index - 1].value) / Mathf.Max(1e-5f, made[index].time - made[index - 1].time);
            }
            return new AnimationCurve(made);
        }

        static ParticleSystem.MinMaxCurve Curve(Range range) => range.kind switch
        {
            "constants" => new ParticleSystem.MinMaxCurve(range.low, range.high),
            "curve" => new ParticleSystem.MinMaxCurve(1, Curve(range.highKeys)),
            "curves" => new ParticleSystem.MinMaxCurve(1, Curve(range.lowKeys), Curve(range.highKeys)),
            _ => new ParticleSystem.MinMaxCurve(range.high),
        };

        static Gradient Shades(Shade shade)
        {
            var gradient = new Gradient();
            var colors = Enumerable.Range(0, Mathf.Min(8, shade.colors.Length / 4)).Select(index => new GradientColorKey(new Color(shade.colors[index * 4 + 1], shade.colors[index * 4 + 2], shade.colors[index * 4 + 3]), shade.colors[index * 4]));
            var alphas = Enumerable.Range(0, Mathf.Min(8, shade.alphas.Length / 2)).Select(index => new GradientAlphaKey(shade.alphas[index * 2 + 1], shade.alphas[index * 2]));
            gradient.SetKeys(colors.ToArray(), alphas.ToArray());
            return gradient;
        }

        static ParticleSystem.MinMaxCurve[] Axes(Range[] ranges)
        {
            // All axes of a module must use the same kind of value.
            var made = ranges.Select(Curve).ToArray();
            if (made.Select(curve => curve.mode).Distinct().Count() == 1) return made;
            return ranges.Select(range => new ParticleSystem.MinMaxCurve(1, Curve(range.lowKeys is { Length: > 0 } ? range.lowKeys : range.highKeys is { Length: > 0 } ? range.highKeys : new[] { 0, range.low, 1, range.low }),
                Curve(range.highKeys is { Length: > 0 } ? range.highKeys : new[] { 0, range.high, 1, range.high }))).ToArray();
        }

        static void AddParticles(GameObject made, ParticleRow row)
        {
            var system = made.AddComponent<ParticleSystem>();
            system.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
            var main = system.main;
            main.duration = Mathf.Max(.05f, row.duration);
            main.loop = row.loop;
            main.prewarm = row.prewarm && row.loop;
            main.startDelay = Curve(row.delay);
            main.startLifetime = Curve(row.lifetime);
            main.startSpeed = Curve(row.speed);
            main.maxParticles = row.most;
            main.gravityModifier = row.gravity;
            main.simulationSpace = row.world ? ParticleSystemSimulationSpace.World : ParticleSystemSimulationSpace.Local;
            main.simulationSpeed = row.speedScale;
            main.scalingMode = row.scaling == 0 ? ParticleSystemScalingMode.Hierarchy : row.scaling == 1 ? ParticleSystemScalingMode.Local : ParticleSystemScalingMode.Shape;
            main.playOnAwake = row.play;
            if (row.size.Length == 3)
            {
                main.startSize3D = true;
                (main.startSizeX, main.startSizeY, main.startSizeZ) = (Curve(row.size[0]), Curve(row.size[1]), Curve(row.size[2]));
            }
            else main.startSize = Curve(row.size[0]);
            if (row.rotation.Length == 3)
            {
                main.startRotation3D = true;
                (main.startRotationX, main.startRotationY, main.startRotationZ) = (Curve(row.rotation[0]), Curve(row.rotation[1]), Curve(row.rotation[2]));
            }
            else main.startRotation = Curve(row.rotation[0]);
            var first = new Color(row.color[0], row.color[1], row.color[2], row.color[3]);
            main.startColor = row.color.Length > 4 ? new ParticleSystem.MinMaxGradient(first, new Color(row.color[4], row.color[5], row.color[6], row.color[7])) : new ParticleSystem.MinMaxGradient(first);
            if (row.seed != 0)
            {
                system.useAutoRandomSeed = false;
                system.randomSeed = unchecked((uint)row.seed);
            }
            var emission = system.emission;
            emission.enabled = row.emits;
            emission.rateOverTime = row.rate;
            emission.SetBursts(Enumerable.Range(0, row.bursts.Length / 3).Select(index => new ParticleSystem.Burst(row.bursts[index * 3], (short)row.bursts[index * 3 + 1], (short)row.bursts[index * 3 + 2])).ToArray());
            var shape = system.shape;
            shape.enabled = row.shape.Length > 0;
            foreach (var form in row.shape)
            {
                shape.shapeType = (ParticleSystemShapeType)form.kind;
                shape.angle = form.angle;
                shape.radius = Mathf.Max(.0001f, form.radius);
                shape.radiusThickness = form.shell ? 0 : 1;
                shape.length = form.length;
                shape.arc = form.arc;
                if (form.kind == 5) shape.scale = Three(form.box);
                shape.randomDirectionAmount = form.random ? 1 : 0;
            }
            if (row.colorOver.Length > 0)
            {
                var color = system.colorOverLifetime;
                color.enabled = true;
                color.color = row.colorOver.Length > 1 ? new ParticleSystem.MinMaxGradient(Shades(row.colorOver[1]), Shades(row.colorOver[0])) : new ParticleSystem.MinMaxGradient(Shades(row.colorOver[0]));
            }
            if (row.sizeOver.Length > 0)
            {
                var size = system.sizeOverLifetime;
                size.enabled = true;
                var axes = Axes(row.sizeOver);
                size.separateAxes = axes.Length == 3;
                if (axes.Length == 3) (size.x, size.y, size.z) = (axes[0], axes[1], axes[2]);
                else size.size = axes[0];
            }
            if (row.velocityOver.Length == 3)
            {
                var velocity = system.velocityOverLifetime;
                velocity.enabled = true;
                velocity.space = row.velocityWorld ? ParticleSystemSimulationSpace.World : ParticleSystemSimulationSpace.Local;
                var axes = Axes(row.velocityOver);
                (velocity.x, velocity.y, velocity.z) = (axes[0], axes[1], axes[2]);
            }
            if (row.rotationOver.Length > 0)
            {
                var rotation = system.rotationOverLifetime;
                rotation.enabled = true;
                var axes = Axes(row.rotationOver);
                rotation.separateAxes = axes.Length == 3;
                if (axes.Length == 3) (rotation.x, rotation.y, rotation.z) = (axes[0], axes[1], axes[2]);
                else rotation.z = axes[0];
            }
            foreach (var picture in row.sheet)
            {
                var sheet = system.textureSheetAnimation;
                sheet.enabled = true;
                (sheet.numTilesX, sheet.numTilesY) = (picture.tiles[0], picture.tiles[1]);
                sheet.frameOverTime = Curve(picture.frame);
                sheet.startFrame = Curve(picture.start);
                sheet.cycleCount = Mathf.Max(1, picture.cycles);
            }
            var shown = made.GetComponent<ParticleSystemRenderer>();
            foreach (var look in row.renderer)
            {
                shown.renderMode = look.mode switch
                {
                    1 => ParticleSystemRenderMode.Stretch, 2 => ParticleSystemRenderMode.HorizontalBillboard, 3 => ParticleSystemRenderMode.VerticalBillboard, 4 => ParticleSystemRenderMode.Mesh,
                    _ => ParticleSystemRenderMode.Billboard,
                };
                shown.lengthScale = look.stretch;
                shown.velocityScale = look.stretchSpeed;
                shown.sortingFudge = look.order;
                if (look.mode == 4) shown.alignment = look.align switch { 1 => ParticleSystemRenderSpace.World, 2 => ParticleSystemRenderSpace.Local, _ => ParticleSystemRenderSpace.Local };
                shown.sharedMaterial = Load<Material>(look.material);
                if (!string.IsNullOrEmpty(look.mesh)) shown.mesh = Load<Mesh>(look.mesh);
            }
        }

        // Prefabs and scenes --------------------------------------------------------------------------------------------

        static void MakePrefab(PrefabRow row)
        {
            var objects = Create(row.nodes);
            Folder(row.path);
            PrefabUtility.SaveAsPrefabAsset(objects[0], row.path, out var saved);
            if (!saved) Note(row.path, "The Prefab was not saved");
            Object.DestroyImmediate(objects[0]);
        }

        static void MakeScene(SceneRow row)
        {
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            RenderSettings.ambientMode = AmbientMode.Flat;
            RenderSettings.ambientLight = new Color(row.ambient[0], row.ambient[1], row.ambient[2]);
            RenderSettings.fog = row.fog;
            RenderSettings.fogMode = FogMode.Linear;
            RenderSettings.fogColor = new Color(row.fogColor[0], row.fogColor[1], row.fogColor[2]);
            (RenderSettings.fogStartDistance, RenderSettings.fogEndDistance) = (row.fogStart, row.fogStart + row.fogRange);
            Create(row.nodes);
            if (row.lightmaps.Length > 0) new GameObject("Baked light").AddComponent<BakedLightmaps>().Set(row.lightmaps.Select(Load<Texture2D>).ToArray());
            Folder(row.path);
            if (!EditorSceneManager.SaveScene(scene, row.path)) Note(row.path, "The scene was not saved");
        }

        // Checking ------------------------------------------------------------------------------------------------------

        static void Verify()
        {
            var plan = JsonUtility.FromJson<Plan>(File.ReadAllText(PlanPath));
            foreach (var row in plan.prefabs)
            {
                if (result.prefabs % 400 == 399) EditorUtility.UnloadUnusedAssetsImmediate();
                var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(row.path);
                if (!prefab) Note(row.path, "The Prefab does not open");
                else Check(row.path, prefab);
                result.prefabs++;
            }
            foreach (var row in plan.scenes)
            {
                foreach (var root in EditorSceneManager.OpenScene(row.path, OpenSceneMode.Single).GetRootGameObjects()) Check(row.path, root);
                result.scenes++;
            }
            // Errors only show once a shader is compiled, which nothing did so far without a window.
            foreach (var group in plan.materials.Select(row => AssetDatabase.LoadAssetAtPath<Material>(row.path)).Where(material => material).GroupBy(material => material.shader))
            {
                for (var pass = 0; pass < group.First().passCount; pass++) ShaderUtil.CompilePass(group.First(), pass, true);
                foreach (var message in ShaderUtil.GetShaderMessages(group.Key).Where(message => message.severity == UnityEditor.Rendering.ShaderCompilerMessageSeverity.Error))
                    Note(AssetDatabase.GetAssetPath(group.Key), $"Line {message.line}: {message.message}");
            }
            result.materials = plan.materials.Length;
        }

        static void Check(string path, GameObject root)
        {
            foreach (var part in root.GetComponentsInChildren<Transform>(true))
            {
                result.nodes++;
                result.missingScripts += GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(part.gameObject);
                foreach (var component in part.GetComponents<Component>())
                {
                    if (!component) continue;
                    var property = new SerializedObject(component).GetIterator();
                    while (property.Next(true))
                        if (property.propertyType == SerializedPropertyType.ObjectReference && !property.objectReferenceValue && property.objectReferenceEntityIdValue != EntityId.None)
                        {
                            result.missingReferences++;
                            Note(path, $"{part.name}: {component.GetType().Name}.{property.propertyPath} points to nothing");
                        }
                }
            }
        }
    }
}
