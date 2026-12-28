// Measures what single looks at a 3D scene cost while the game runs: triangles, draws, layers of see-through things,
// shadows, memory and time, each with a picture and the things it comes from; and how many frames are drawn when nobody
// touches the game. Inert unless a settings file names views; "grea qa progression-suite --scene-budget" writes one.
//
// In a step scenario the views of a step are measured after its picture (GreaStepRunner.MeasureScene). On a device
// without a runner, a TextAsset Resources/grea-scene-views.json starts it: a view then waits for its "scene". Results
// go to views.jsonl and, without pictures, to the log as lines that begin with "GREA-SCENE ".
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using Unity.Profiling;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;
using Debug = UnityEngine.Debug;

namespace GreaDevelopment.Steps
{
    public sealed partial class GreaStepRunner
    {
        /// <summary>Measure the views the budget places at this step. A problem is written down and never changes the step's result.</summary>
        IEnumerator MeasureScene(int index, GreaStep step)
        {
            var file = Environment.GetEnvironmentVariable(GreaSceneMeter.Variable);
            if (string.IsNullOrEmpty(file))
                yield break;
            var run = Environment.GetEnvironmentVariable("GREA_PROGRESSION_RUN");
            var folder = System.IO.Path.Combine(string.IsNullOrEmpty(run) ? Environment.GetEnvironmentVariable(CaptureEnv) ?? "." : run, "scene");
            yield return GreaSceneMeter.For(file, folder).At(step.Label, scope.Split(' ')[0], index);
        }
    }

    public sealed class GreaSceneMeter : MonoBehaviour
    {
        /// <summary>The settings file: {"settleSeconds", "samples", "solid", "views": [...], "idle": {...}}.</summary>
        public const string Variable = "GREA_STEPS_SCENE";
        public const string Asset = "grea-scene-views";
        const string Contract = "grea-scene-views/1", Mark = "GREA-SCENE ";
        const int Skipped = 3, MostParts = 40;
        /// <summary>Counters of Unity's profiler. They hold the whole frame: the interface and the shadows as well.</summary>
        static readonly (string Name, string Counter)[] Counters =
        {
            ("triangles", "Triangles Count"), ("draws", "Draw Calls Count"), ("passes", "SetPass Calls Count"),
        };

        sealed class View
        {
            public string Id, At, Scene, Camera;
            public float After, FieldOfView;
            public float[] Position, Rotation;
        }

        static GreaSceneMeter instance;
        readonly List<View> views = new List<View>();
        readonly HashSet<string> solid = new HashSet<string>(), done = new HashSet<string>();
        float settle, idleAfter, idleSeconds;
        string idleAt, idleScene, folder, problem;
        int samples;
        Camera held;
        Vector3 heldPosition;
        Quaternion heldRotation;
        float heldField;

        // ---------- start ----------

        public static GreaSceneMeter For(string file, string folder)
        {
            if (instance == null)
            {
                instance = Host();
                instance.folder = folder;
                try { instance.Read(File.ReadAllText(file, Encoding.UTF8)); }
                catch (Exception error) { instance.problem = $"the settings cannot be used: {error.Message}"; }
            }
            return instance;
        }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Boot()
        {
            var settings = Resources.Load<TextAsset>(Asset);
            if (settings == null || !string.IsNullOrEmpty(Environment.GetEnvironmentVariable(Variable)))
                return;
            instance = Host();
            instance.folder = Path.Combine(Application.persistentDataPath, "grea-scene");
            instance.Read(settings.text);
            instance.StartCoroutine(instance.Alone());
        }

        static GreaSceneMeter Host()
        {
            var host = new GameObject("GreaSceneMeter") { hideFlags = HideFlags.HideAndDontSave };
            DontDestroyOnLoad(host);
            return host.AddComponent<GreaSceneMeter>();
        }

        void Read(string text)
        {
            var raw = (IDictionary<string, object>)GreaStepJson.Parse(text);
            settle = Number(raw, "settleSeconds", 1);
            samples = (int)Number(raw, "samples", 20);
            foreach (var name in raw.TryGetValue("solid", out var names) ? ((IEnumerable)names).Cast<string>() : Array.Empty<string>())
                solid.Add(name);
            foreach (var row in ((IEnumerable)raw["views"]).Cast<IDictionary<string, object>>())
                views.Add(new View
                {
                    Id = Text(row, "id"), At = Text(row, "at"), Scene = Text(row, "scene"), Camera = Text(row, "camera"), After = Number(row, "after", 0),
                    Position = Numbers(row, "position"), Rotation = Numbers(row, "rotation"), FieldOfView = Number(row, "fieldOfView", 0),
                });
            if (raw.TryGetValue("idle", out var idle) && idle is IDictionary<string, object> rest)
                (idleAt, idleScene, idleAfter, idleSeconds) = (Text(rest, "at"), Text(rest, "scene"), Number(rest, "after", 10), Number(rest, "seconds", 10));
        }

        static string Text(IDictionary<string, object> row, string key) => row.TryGetValue(key, out var value) ? value as string : null;

        static float Number(IDictionary<string, object> row, string key, float instead) =>
            row.TryGetValue(key, out var value) && value != null ? Convert.ToSingle(value, CultureInfo.InvariantCulture) : instead;

        static float[] Numbers(IDictionary<string, object> row, string key) => row.TryGetValue(key, out var value) && value is IEnumerable list
            ? list.Cast<object>().Select(one => Convert.ToSingle(one, CultureInfo.InvariantCulture)).ToArray() : null;

        /// <summary>All views of one step, and the idle frames when they belong to it.</summary>
        public IEnumerator At(string label, string scenario, int step)
        {
            var place = $"\"scenario\":{GreaStepJson.Quote(scenario)},\"step\":{step},";
            if (problem != null)
            {
                Note($"{place}\"problem\":{GreaStepJson.Quote(problem)}");
                yield break;
            }
            foreach (var view in views.Where(view => !string.IsNullOrEmpty(view.At) && view.At == label))
                yield return Measure(view, place);
            if (idleSeconds > 0 && !string.IsNullOrEmpty(idleAt) && idleAt == label)
                yield return Rest(place);
        }

        IEnumerator Alone()
        {
            foreach (var view in views.Where(view => !string.IsNullOrEmpty(view.Scene)))
            {
                yield return new WaitUntil(() => SceneManager.GetSceneByName(view.Scene).isLoaded);
                yield return new WaitForSecondsRealtime(view.After);
                yield return Measure(view, "");
            }
            if (idleSeconds > 0 && !string.IsNullOrEmpty(idleScene))
                yield return Rest("");
            Debug.Log(Mark + "{\"contract\":\"" + Contract + "\",\"finished\":true}");
        }

        // ---------- one view ----------

        IEnumerator Measure(View view, string place)
        {
            if (!done.Add(view.Id))
                yield break;
            var name = place + "\"view\":" + GreaStepJson.Quote(view.Id) + ",";
            var camera = Find(view);
            if (camera == null)
            {
                Note(name + "\"problem\":\"no camera draws the scene" + (view.Camera == null ? "\"" : ", or none is called " + view.Camera.Replace("\"", "'") + "\""));
                yield break;
            }
            var (position, rotation, field, speed) = (camera.transform.position, camera.transform.rotation, camera.fieldOfView, Time.timeScale);
            heldPosition = view.Position == null ? position : new Vector3(view.Position[0], view.Position[1], view.Position[2]);
            heldRotation = view.Rotation == null ? rotation : Quaternion.Euler(view.Rotation[0], view.Rotation[1], view.Rotation[2]);
            heldField = view.FieldOfView > 0 ? view.FieldOfView : field;
            held = camera;
            Application.onBeforeRender += Hold;
            yield return new WaitForSecondsRealtime(settle);
            Time.timeScale = 0;    // nothing moves while it is counted, so that two runs count the same
            var recorders = Counters.Select(row => ProfilerRecorder.StartNew(ProfilerCategory.Render, row.Counter)).ToArray();
            var counts = Counters.Select(_ => new List<long>()).ToArray();
            // Without a window nothing is presented, so Unity has no times of the graphics chip; only the drawing itself is timed.
            var (draws, processors, graphics) = (new List<double>(), new List<double>(), new List<double>());
            var timings = new FrameTiming[1];
            ulong last = 0;
            for (var turn = 0; turn < samples + Skipped; turn++)
            {
                var watch = Stopwatch.StartNew();
                DrawNow();
                watch.Stop();
                FrameTimingManager.CaptureFrameTimings();
                yield return null;
                if (turn < Skipped)
                    continue;
                for (var at = 0; at < recorders.Length; at++)
                    if (recorders[at].Valid)
                        counts[at].Add(recorders[at].LastValue);
                if (Application.isBatchMode)
                    draws.Add(watch.Elapsed.TotalMilliseconds);
                else if (FrameTimingManager.GetLatestTimings(1, timings) > 0 && timings[0].frameStartTimestamp != last)
                {
                    last = timings[0].frameStartTimestamp;
                    processors.Add(timings[0].cpuMainThreadFrameTime);
                    graphics.Add(timings[0].gpuFrameTime);
                }
            }
            string rest;
            try
            {
                foreach (var recorder in recorders)
                    recorder.Dispose();
                rest = Describe(view, camera, counts) + $",\"ms\":{{\"draw\":{All(draws)},\"processor\":{All(processors)},\"graphics\":{All(graphics)}}}";
            }
            catch (Exception error)
            {
                rest = "\"problem\":" + GreaStepJson.Quote($"{error.GetType().Name}: {error.Message}");
            }
            Application.onBeforeRender -= Hold;
            held = null;
            Time.timeScale = speed;
            if (camera != null)
            {
                camera.transform.SetPositionAndRotation(position, rotation);
                camera.fieldOfView = field;
            }
            Note(name + rest);
        }

        /// <summary>The camera of that name, or the main one, or the one that draws most of the scene.</summary>
        static Camera Find(View view)
        {
            var cameras = Camera.allCameras.Where(camera => camera.cullingMask != 0 && camera.name != "GreaDevelopmentViewport").ToList();
            if (view.Camera != null)
                return cameras.FirstOrDefault(camera => camera.name == view.Camera);
            return cameras.Contains(Camera.main) ? Camera.main : cameras.OrderByDescending(camera => GreaSceneParts.Seen(camera, Array.Empty<string>()).Count).FirstOrDefault();
        }

        void Hold()
        {
            if (held == null)
                return;
            held.transform.SetPositionAndRotation(heldPosition, heldRotation);
            held.fieldOfView = heldField;
        }

        /// <summary>A Player without a window draws only when it is told to.</summary>
        void DrawNow()
        {
            Hold();
            if (!Application.isBatchMode)
                return;
            Canvas.ForceUpdateCanvases();
            foreach (var camera in Camera.allCameras.OrderBy(camera => camera.depth))
                camera.Render();
        }

        string Describe(View view, Camera camera, List<long>[] counts)
        {
            DrawNow();
            var parts = GreaSceneParts.Seen(camera, solid);
            var lights = GreaSceneParts.ShadowLights();
            var casters = lights.Count == 0 ? new List<GreaScenePart>() : GreaSceneParts.Casters(camera, solid);
            var textures = GreaSceneParts.Textures(parts);
            var meshes = parts.Where(part => part.Mesh != null).Select(part => part.Mesh).Distinct().Sum(GreaSceneParts.SizeOf);
            int wide = camera.pixelWidth, high = camera.pixelHeight;
            var picture = Photograph(view.Id);
            var layers = "null";
            using (var map = GreaSceneLayers.For(camera, parts))
                if (map != null)
                    layers = Save(view.Id + "-layers.png", wide / 2, high / 2, map.Draw(wide / 2, high / 2));
            var text = new StringBuilder();
            text.Append("\"scene\":").Append(GreaStepJson.Quote(SceneManager.GetActiveScene().name)).Append($",\"size\":[{wide},{high}],\"camera\":{{\"name\":{GreaStepJson.Quote(camera.name)},")
                .Append($"\"position\":[{Say(heldPosition.x)},{Say(heldPosition.y)},{Say(heldPosition.z)}],\"rotation\":[{Say(heldRotation.eulerAngles.x)},{Say(heldRotation.eulerAngles.y)},")
                .Append($"{Say(heldRotation.eulerAngles.z)}],\"fieldOfView\":{Say(heldField)}}},\"picture\":{picture},\"layers\":{layers},\"counters\":{{");
            text.Append(string.Join(",", Counters.Select((row, at) => $"\"{row.Name}\":{(counts[at].Count == 0 ? "null" : $"[{counts[at].Min()},{counts[at].Max()}]")}"))).Append("},");
            text.Append($"\"seen\":{{\"triangles\":{parts.Sum(part => part.Triangles)},\"draws\":{parts.Sum(part => part.Draws)}," +
                $"\"particles\":{parts.Where(part => part.Kind == "particles").Sum(part => part.Triangles)}}},");
            text.Append("\"parts\":[").Append(string.Join(",", Group(parts))).Append("],\"shadows\":{\"lights\":[")
                .Append(string.Join(",", lights.Select(light => GreaStepJson.Quote(GreaSceneParts.PathOf(light.transform))))).Append($"],\"count\":{casters.Count},")
                .Append($"\"triangles\":{casters.Sum(part => part.Triangles)},\"parts\":[").Append(string.Join(",", Group(casters))).Append("]},");
            text.Append($"\"materials\":{parts.SelectMany(part => part.Materials).Where(GreaSceneParts.IsDrawn).Distinct().Count()},\"textureBytes\":{textures.Sum(row => row.Bytes)},\"meshBytes\":{meshes},\"textures\":[")
                .Append(string.Join(",", textures.Take(MostParts).Select(row => $"{{\"name\":{GreaStepJson.Quote(row.Texture.name)},\"bytes\":{row.Bytes},\"size\":[{row.Texture.width},{row.Texture.height}]}}")))
                .Append("],").Append(Device());
            return text.ToString();
        }

        /// <summary>Equal things in one entry: those with most triangles, draws and layers.</summary>
        static IEnumerable<string> Group(List<GreaScenePart> parts)
        {
            var groups = parts.GroupBy(part => (part.Mesh, part.Clear, Alone: part.Mesh == null ? part.Name : null)).Select(group => (Name: Typical(group), First: group.First(),
                Count: group.Count(), Triangles: group.Sum(part => part.Triangles), Draws: group.Sum(part => part.Draws), Covers: group.Sum(part => part.Covers))).ToList();
            var chosen = groups.OrderByDescending(row => row.Triangles).ThenBy(row => row.Name, StringComparer.Ordinal).Take(MostParts)
                .Union(groups.OrderByDescending(row => row.Draws).ThenBy(row => row.Name, StringComparer.Ordinal).Take(MostParts / 2)).Union(groups.OrderByDescending(row => row.Covers).Take(MostParts / 2));
            foreach (var row in chosen)
                yield return $"{{\"name\":{GreaStepJson.Quote(row.Name)},\"kind\":\"{row.First.Kind}\",\"count\":{row.Count},\"triangles\":{row.Triangles},\"draws\":{row.Draws}," +
                    $"\"clear\":{(row.First.Clear ? "true" : "false")},\"covers\":{Say(row.Covers)}}}";
        }

        /// <summary>Many things share a simple mesh; the name of most of them says what they are.</summary>
        static string Typical(IEnumerable<GreaScenePart> parts) => parts.GroupBy(part => part.Name.TrimEnd("0123456789 ()".ToCharArray())).OrderByDescending(group => group.Count())
            .ThenBy(group => group.Key, StringComparer.Ordinal).First().OrderBy(part => part.Name.Length).ThenBy(part => part.Name, StringComparer.Ordinal).First().Name;

        // ---------- nobody touches the game ----------

        IEnumerator Rest(string place)
        {
            if (!done.Add("(idle)"))
                yield break;
            yield return new WaitForSecondsRealtime(idleAfter);
            var (frame, start) = (Time.frameCount, Time.realtimeSinceStartupAsDouble);
            yield return new WaitForSecondsRealtime(idleSeconds);
            var rate = (Time.frameCount - frame) / (Time.realtimeSinceStartupAsDouble - start) / OnDemandRendering.renderFrameInterval;
            Note($"{place}\"idle\":{{\"framesPerSecond\":{Say(rate)},\"after\":{Say(idleAfter)},\"seconds\":{Say(idleSeconds)},\"targetFrameRate\":{Application.targetFrameRate}," +
                $"\"vSyncCount\":{QualitySettings.vSyncCount},\"drawnEvery\":{OnDemandRendering.renderFrameInterval}}},{Device()}");
        }

        // ---------- writing ----------

        static string Device() => $"\"device\":{{\"platform\":\"{Application.platform}\",\"model\":{GreaStepJson.Quote(SystemInfo.deviceModel)},\"graphics\":{GreaStepJson.Quote(SystemInfo.graphicsDeviceName)}," +
            $"\"api\":\"{SystemInfo.graphicsDeviceType}\",\"build\":\"{Application.buildGUID}\",\"development\":{(Debug.isDebugBuild ? "true" : "false")},\"window\":{(Application.isBatchMode ? "false" : "true")}," +
            $"\"quality\":{GreaStepJson.Quote(QualitySettings.names[QualitySettings.GetQualityLevel()])}}}";

        static string Say(double value) => value.ToString("0.####", CultureInfo.InvariantCulture);

        /// <summary>Every time that was measured, or null.</summary>
        static string All(List<double> values) => values.Any(value => value > 0) ? $"[{string.Join(",", values.Where(value => value > 0).Select(Say))}]" : "null";

        string Photograph(string id)
        {
            var frame = GreaStepRunner.ViewportCapture();
            if (frame == null)
                return "null";
            try
            {
                return Write(id + ".png", frame);
            }
            finally
            {
                Destroy(frame);
            }
        }

        string Save(string name, int width, int height, byte[] map)
        {
            var picture = new Texture2D(width, height, TextureFormat.R8, false, true);
            try
            {
                picture.LoadRawTextureData(map);
                picture.Apply();
                return Write(name, picture);
            }
            finally
            {
                Destroy(picture);
            }
        }

        string Write(string name, Texture2D picture)
        {
            var png = GreaStepRunner.Optional("UnityEngine.ImageConversion, UnityEngine.ImageConversionModule", "EncodeToPNG", new[] { typeof(Texture2D) })
                ?.Invoke(null, new object[] { picture }) as byte[];
            if (png == null)
                return "null";
            Directory.CreateDirectory(folder);
            File.WriteAllBytes(Path.Combine(folder, name), png);
            return GreaStepJson.Quote(name);
        }

        void Note(string rest)
        {
            var line = $"{{\"contract\":\"{Contract}\",{rest}}}";
            Debug.Log(Mark + line);
            try
            {
                Directory.CreateDirectory(folder);
                File.AppendAllText(Path.Combine(folder, "views.jsonl"), line + "\n", new UTF8Encoding(false));
            }
            catch (Exception error)
            {
                Debug.LogWarning("The scene measurement could not be saved: " + error.Message);
            }
        }
    }
}
