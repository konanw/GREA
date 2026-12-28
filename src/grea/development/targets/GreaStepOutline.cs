// What a scenario can name on the current screen: root canvases, buttons and texts. Opt-in: inert unless
// GREA_STEPS_OUTLINE names the file to write. It only looks; no input is sent and no scenario is needed.
// "grea workflow to-player --starter" makes the first test of a project from this file.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace GreaDevelopment.Steps
{
    public sealed class GreaStepOutline : MonoBehaviour
    {
        public const string FileEnv = "GREA_STEPS_OUTLINE";
        const float Every = 1f;
        const int MostButtons = 200, MostTexts = 200;

        string file, last;
        float next;
        readonly Dictionary<string, float> since = new Dictionary<string, float>();

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Boot()
        {
            var file = Environment.GetEnvironmentVariable(FileEnv);
            if (string.IsNullOrEmpty(file))
                return;
            var host = new GameObject(nameof(GreaStepOutline)) { hideFlags = HideFlags.HideAndDontSave };
            DontDestroyOnLoad(host);
            host.AddComponent<GreaStepOutline>().file = file;
        }

        void LateUpdate()
        {
            if (Time.realtimeSinceStartup < next)
                return;
            next = Time.realtimeSinceStartup + Every;
            var text = Describe();
            if (text == last)
                return;
            // The Player may be ended at any moment, so a reader never meets half a file.
            File.WriteAllText(file + ".tmp", text, new UTF8Encoding(false));
            if (File.Exists(file))
                File.Delete(file);
            File.Move(file + ".tmp", file);
            last = text;
        }

        string Describe()
        {
            var roots = GreaStepRunner.NamedCanvases();
            var buttons = roots.SelectMany(root => GreaStepRunner.ClickTargets(root).Select(node => (root, node))).Take(MostButtons).ToArray();
            var rows = new List<string>();
            var shown = new HashSet<string>();
            foreach (var (root, node) in buttons)
            {
                var path = GreaStepRunner.PathOf(node, root.transform);
                var key = root.name + path;
                if (!shown.Add(key))
                    continue;
                if (!since.ContainsKey(key))
                    since[key] = Mathf.Floor(Time.realtimeSinceStartup);
                var label = string.Join(" ", GreaStepRunner.VisibleText(node.gameObject, null, null)).Trim();
                rows.Add("{\"root\":" + GreaStepJson.Quote(root.name) + ",\"name\":" + GreaStepJson.Quote(node.name) +
                    ",\"path\":" + GreaStepJson.Quote(path) + ",\"text\":" + GreaStepJson.Quote(label) +
                    ",\"reachable\":" + (GreaStepRunner.InFront(node) ? "true" : "false") + ",\"since\":" + (int)since[key] + "}");
            }
            // A button that went away starts anew when it comes back.
            foreach (var gone in since.Keys.Where(key => !shown.Contains(key)).ToArray())
                since.Remove(gone);
            var texts = roots.SelectMany(root => GreaStepRunner.VisibleText(root, null, null)).Distinct().Take(MostTexts);
            return "{\"contract\":\"grea-steps-outline/1\",\"roots\":[" + string.Join(",", roots.Select(root => GreaStepJson.Quote(root.name))) +
                "],\"buttons\":[" + string.Join(",", rows) + "],\"texts\":[" + string.Join(",", texts.Select(GreaStepJson.Quote)) + "]}\n";
        }
    }

    public sealed partial class GreaStepRunner
    {
        const int HintedButtons = 8;

        /// <summary>Root canvases a scenario finds by name: active, and the object the name leads to.</summary>
        internal static GameObject[] NamedCanvases() => Resources.FindObjectsOfTypeAll<Canvas>()
            .Where(canvas => canvas.gameObject.scene.IsValid() && canvas.isActiveAndEnabled && canvas.isRootCanvas &&
                canvas.name.Length > 0 && canvas.name.IndexOf('/') < 0 && FindActive(canvas.name) == canvas.gameObject)
            .Select(canvas => canvas.gameObject).OrderBy(root => root.name, StringComparer.Ordinal).ToArray();

        internal static IEnumerable<RectTransform> ClickTargets(GameObject root) => root.GetComponentsInChildren<RectTransform>(false)
            .Where(node => node.GetComponent<Selectable>() is Selectable control
                ? control.isActiveAndEnabled && control.IsInteractable()
                : node.GetComponents<MonoBehaviour>().Any(item => item != null && item.isActiveAndEnabled && item.GetType().FullName == "Grea.CreatorNodePointer"));

        /// <summary>Whether a touch at the middle of its visible part reaches this node.</summary>
        internal static bool InFront(RectTransform node)
        {
            var system = EventSystem.current;
            var visible = VisibleScreenBounds(node);
            if (system == null || visible.width <= 0 || visible.height <= 0)
                return false;
            var found = new List<RaycastResult>();
            system.RaycastAll(new PointerEventData(system) { position = visible.center }, found);
            var front = found.Select(hit => hit.gameObject).FirstOrDefault(hit => !PassesTouch(hit));
            return front != null && front.transform.IsChildOf(node);
        }

        /// <summary>What is on screen instead of a root that was not found: the names a scenario could use.</summary>
        static string OnScreen()
        {
            var roots = NamedCanvases();
            var buttons = roots.SelectMany(ClickTargets).Where(InFront).Select(node => node.name).Distinct().Take(HintedButtons);
            return $"roots={string.Join("|", roots.Select(root => root.name))} buttons={string.Join("|", buttons)}";
        }
    }
}
