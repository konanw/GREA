using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using FairyGUI;
using Game.Presentation;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Grea
{
    /// <summary>Opens an empty scene and starts Play mode; InterfaceCompare does the rest.</summary>
    public static class InterfaceCompareStart
    {
        public static void Run()
        {
            EditorSceneManager.NewScene(NewSceneSetup.EmptyScene);
            EditorSettings.enterPlayModeOptionsEnabled = true;
            EditorSettings.enterPlayModeOptions = EnterPlayModeOptions.DisableDomainReload;
            EditorApplication.EnterPlaymode();
        }
    }

    /// <summary>Draws every view twice at the same moment and size: the source with the official runtime, and the converted Prefab.
    /// It only takes pictures. It runs in a copy of the project that is thrown away, so the project never holds this file or the runtime.</summary>
    public sealed class InterfaceCompare : MonoBehaviour
    {
        const string Folder = "Comparison/";
        const int Margin = 30, Smallest = 4, Largest = 2048, UiLayer = 5;
        const float Wider = 1.25f, Taller = 1.15f;

        [Serializable] sealed class Job { public View[] views; public FontRow[] fonts; public int pages; }
        [Serializable] sealed class View { public string source, path; }
        [Serializable] sealed class FontRow { public string name, asset; public string[] families; }
        [Serializable] sealed class Row { public int view, width, height, controller, page; public string size, controllerName, pageName, id, error; public bool cropped; }

        StreamWriter rows, problems;
        Camera eye;
        Canvas canvas;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Begin() => DontDestroyOnLoad(new GameObject("Compare", typeof(InterfaceCompare)));

        IEnumerator Start()
        {
            Application.runInBackground = true;
            QualitySettings.antiAliasing = 0;
            rows = new StreamWriter(Folder + "rows.jsonl") { AutoFlush = true };
            problems = new StreamWriter(Folder + "problems.txt") { AutoFlush = true };
            Application.logMessageReceived += (message, _, type) =>
            {
                if (type == LogType.Error || type == LogType.Exception) problems.WriteLine(message.Replace('\n', ' '));
            };
            var job = JsonUtility.FromJson<Job>(File.ReadAllText(Folder + "job.json"));
            foreach (var font in job.fonts) UseFont(font);
            foreach (var file in Directory.GetFiles(Folder + "packages", "*.bytes").OrderBy(file => file, StringComparer.Ordinal)) Open(file);
            Prepare();
            yield return null;
            Save("background", Smallest, Smallest, () => eye.cullingMask = 0);
            eye.cullingMask = 1 << UiLayer;
            for (var index = 0; index < job.views.Length; index++)
            {
                yield return Compare(index, job.views[index], false, job.pages);
                yield return Compare(index, job.views[index], true, 0);
            }
            rows.Close();
            File.WriteAllText(Folder + "finished.txt", job.views.Length.ToString());
            EditorApplication.Exit(0);
        }

        // Setting up ---------------------------------------------------------------------------------------------------

        static void UseFont(FontRow row)
        {
            var name = string.IsNullOrEmpty(row.name) ? "InterfaceDefault" : row.name;
            if (!string.IsNullOrEmpty(row.asset)) FontManager.RegisterFont(new DynamicFont(name, AssetDatabase.LoadAssetAtPath<Font>(row.asset)), name);
            else
            {
                var installed = new HashSet<string>(Font.GetOSInstalledFontNames());
                name = row.families.FirstOrDefault(installed.Contains) ?? row.families.Last();
            }
            if (string.IsNullOrEmpty(row.name)) UIConfig.defaultFont = name;
        }

        static void Open(string file)
        {
            var pictures = Path.ChangeExtension(file, null);
            UIPackage.AddPackage(File.ReadAllBytes(file), "", (string name, string extension, Type type, out DestroyMethod destroy) =>
            {
                destroy = DestroyMethod.Unload;
                var path = $"{pictures}/{name.TrimStart('_')}.png";
                if (type != typeof(Texture) || !File.Exists(path)) return null;
                var texture = new Texture2D(2, 2, TextureFormat.RGBA32, false) { wrapMode = TextureWrapMode.Clamp };
                texture.LoadImage(File.ReadAllBytes(path));
                return texture;
            });
        }

        void Prepare()
        {
            eye = new GameObject("Eye").AddComponent<Camera>();
            eye.orthographic = true;
            eye.clearFlags = CameraClearFlags.SolidColor;
            eye.backgroundColor = new Color(0.35f, 0.45f, 0.55f, 1);
            eye.enabled = eye.allowMSAA = false;
            eye.nearClipPlane = -1000;
            eye.farClipPlane = 1000;
            GRoot.inst.SetContentScaleFactor(1);
            canvas = new GameObject("Canvas", typeof(Canvas)) { layer = UiLayer }.GetComponent<Canvas>();
            canvas.renderMode = RenderMode.WorldSpace;
            canvas.additionalShaderChannels = (AdditionalCanvasShaderChannels)31;
            // Far from the views of the source, so that neither side is ever in the picture of the other.
            canvas.transform.position = new Vector3(50000, 50000, 0);
            ((RectTransform)canvas.transform).sizeDelta = new Vector2(100, 100);
        }

        // One view -----------------------------------------------------------------------------------------------------

        IEnumerator Compare(int index, View view, bool stretched, int pages)
        {
            GObject source = null;
            GameObject holder = null;
            var row = new Row { view = index, size = stretched ? "stretched" : "own", controller = -1, page = -1 };
            RectTransform own = null;
            try
            {
                (source, holder, own) = Create(view, stretched);
            }
            catch (Exception problem)
            {
                row.error = $"{problem.GetType().Name}: {problem.Message}";
            }
            if (row.error == null)
            {
                // Texts settle in the first frame, layouts that follow them in the second.
                yield return null;
                yield return null;
                row.width = Mathf.Clamp(Mathf.CeilToInt(source.width), Smallest, Largest);
                row.height = Mathf.Clamp(Mathf.CeilToInt(source.height), Smallest, Largest);
                row.cropped = source.width > Largest || source.height > Largest;
                Shoot(row, own);
                var states = own.GetComponent<ViewStates>();
                if (states && source is GComponent component && states.GroupCount == component.Controllers.Count)
                    foreach (var (group, page) in Pages(component).Take(pages))
                    {
                        var controller = component.Controllers[group];
                        var before = controller.selectedIndex;
                        controller.selectedIndex = page;
                        states.SetPage(group, page);
                        yield return null;
                        yield return null;
                        (row.controller, row.page, row.controllerName, row.pageName) = (group, page, controller.name, controller.GetPageName(page));
                        Shoot(row, own);
                        controller.selectedIndex = before;
                        states.SetPage(group, before);
                        yield return null;
                    }
            }
            else rows.WriteLine(JsonUtility.ToJson(row));
            source?.Dispose();
            if (holder) Destroy(holder);
            yield return null;
        }

        (GObject, GameObject, RectTransform) Create(View view, bool stretched)
        {
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(view.path);
            if (!prefab) throw new InvalidOperationException("The Prefab is not in the project");
            // The first instance only loads the pictures it needs.
            UIPackage.CreateObjectFromURL(view.source)?.Dispose();
            var source = UIPackage.CreateObjectFromURL(view.source) ?? throw new InvalidOperationException("The runtime made nothing from " + view.source);
            Still(source);
            GRoot.inst.AddChild(source);
            // Bars place their parts when the value changes, not when they are created.
            if (source is GProgressBar bar) bar.Update(bar.value);
            if (source is GSlider slider)
            {
                slider.value += 1;
                slider.value -= 1;
            }
            var holder = new GameObject("Holder", typeof(RectTransform));
            holder.SetActive(false);
            holder.transform.SetParent(canvas.transform, false);
            var own = (RectTransform)Instantiate(prefab, holder.transform).transform;
            foreach (var motion in own.GetComponentsInChildren<ViewMotion>(true)) DestroyImmediate(motion);
            foreach (var player in own.GetComponentsInChildren<Animator>(true)) DestroyImmediate(player);
            own.anchorMin = own.anchorMax = new Vector2(0.5f, 0.5f);
            if (stretched)
            {
                var size = new Vector2(Mathf.Round(source.width * Wider), Mathf.Round(source.height * Taller));
                source.SetSize(size.x, size.y);
                own.sizeDelta = size;
            }
            own.anchoredPosition = Vector2.zero;
            holder.SetActive(true);
            source.SetXY(source.pivotAsAnchor ? source.pivotX * source.width : 0, source.pivotAsAnchor ? source.pivotY * source.height : 0);
            return (source, holder, own);
        }

        /// <summary>Animations stand at their first frame on both sides; only the still picture is compared.</summary>
        static void Still(GObject item)
        {
            if (item is GMovieClip clip) clip.playing = false;
            if (item is GLoader loader) loader.playing = false;
            if (item is not GComponent component) return;
            foreach (var transition in component.Transitions) transition.SetAutoPlay(false, 0, 0);
            for (var index = 0; index < component.numChildren; index++) Still(component.GetChildAt(index));
        }

        static IEnumerable<(int, int)> Pages(GComponent component)
        {
            for (var group = 0; group < component.Controllers.Count; group++)
            {
                var controller = component.Controllers[group];
                // The pages of a button follow the pointer.
                if (controller.name == "button") continue;
                for (var page = 0; page < controller.pageCount; page++)
                    if (page != controller.selectedIndex) yield return (group, page);
            }
        }

        // Pictures -----------------------------------------------------------------------------------------------------

        void Shoot(Row row, RectTransform own)
        {
            int width = row.width + Margin * 2, height = row.height + Margin * 2;
            row.id = $"{row.view:D5}-{row.size}" + (row.controller < 0 ? "" : $"-{row.controller}-{row.page}");
            Save(row.id + "-source", width, height, () =>
            {
                var root = GRoot.inst.displayObject.cachedTransform;
                var unit = root.lossyScale.x;
                eye.orthographicSize = height / 2f * unit;
                eye.transform.position = root.position + new Vector3(row.width / 2f, -row.height / 2f, 0) * unit;
            });
            Save(row.id + "-converted", width, height, () =>
            {
                var area = own.rect;
                var corner = own.localPosition + new Vector3(-own.pivot.x * area.width, (1 - own.pivot.y) * area.height, 0);
                eye.orthographicSize = height / 2f;
                eye.transform.position = canvas.transform.position + corner + new Vector3(row.width / 2f, -row.height / 2f, 0);
            });
            rows.WriteLine(JsonUtility.ToJson(row));
        }

        void Save(string name, int width, int height, Action place)
        {
            place();
            Canvas.ForceUpdateCanvases();
            var target = RenderTexture.GetTemporary(width, height, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
            eye.targetTexture = target;
            eye.aspect = (float)width / height;
            eye.Render();
            var active = RenderTexture.active;
            RenderTexture.active = target;
            var picture = new Texture2D(width, height, TextureFormat.RGB24, false);
            picture.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            RenderTexture.active = active;
            eye.targetTexture = null;
            RenderTexture.ReleaseTemporary(target);
            File.WriteAllBytes($"{Folder}pictures/{name}.png", picture.EncodeToPNG());
            Destroy(picture);
        }
    }
}
