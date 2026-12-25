// One page on several screens: opt-in with GREA_STEPS_SCREENS, a settings file "grea qa progression-suite --screens"
// writes. Wherever a scenario photographs a page, the emulated viewport (qa viewport-stage) takes each screen's size and
// safe area in turn, and every screen gets a picture and one line in screens.jsonl: where texts, buttons and backgrounds
// lie. Nothing is judged here; Python does that, with the project's limits. A problem never changes a step's result.
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace GreaDevelopment.Steps
{
    public sealed partial class GreaStepRunner
    {
        /// <summary>The settings file: {"settleSeconds", "shapes": [{"id", "width", "height", "safe": [left, top, right, bottom]}]}.</summary>
        public const string ScreensEnv = "GREA_STEPS_SCREENS";
        const string ScreensContract = "grea-screens/1";
        const float SeenAlpha = 0.05f;
        /// <summary>A picture this strong in front of a text hides it, or dims it like the page behind a window.</summary>
        const float CoverAlpha = 0.3f;
        const float CoverShare = 0.9f;
        const float PlateShare = 0.01f;
        const int MostNodes = 600, ShownLetters = 40, TapsAcross = 3;

        sealed class ScreenShape
        {
            public string Id;
            public int Width, Height;
            public float[] Safe;
        }

        List<ScreenShape> shapes;
        float shapeSettle;
        MethodInfo turnScreen;
        string screensProblem;

        bool HasScreens()
        {
            var file = Environment.GetEnvironmentVariable(ScreensEnv);
            if (string.IsNullOrEmpty(file))
                return false;
            if (shapes != null)
                return true;
            shapes = new List<ScreenShape>();
            try
            {
                var raw = (IDictionary<string, object>)GreaStepJson.Parse(File.ReadAllText(file, Encoding.UTF8));
                shapeSettle = Num(raw, "settleSeconds", 0.5f);
                foreach (var item in ((IEnumerable)raw["shapes"]).Cast<IDictionary<string, object>>())
                    shapes.Add(new ScreenShape
                    {
                        Id = Str(item, "id"), Width = (int)Num(item, "width", 0), Height = (int)Num(item, "height", 0),
                        Safe = item.TryGetValue("safe", out var safe)
                            ? ((IEnumerable)safe).Cast<object>().Select(Convert.ToSingle).ToArray() : new float[4],
                    });
                turnScreen = FindType("GreaDevelopment.Tools.GreaViewportScreen")?.GetMethod("Set",
                    BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(int), typeof(int), typeof(Rect) }, null);
                if (turnScreen == null)
                    screensProblem = "the Player has no viewport runtime that changes its screen: stage it again with qa viewport-stage and rebuild";
            }
            catch (Exception error)
            {
                screensProblem = $"the screens file cannot be used: {error.Message}";
            }
            return true;
        }

        bool Turn(ScreenShape shape) => (bool)turnScreen.Invoke(null, new object[] { shape.Width, shape.Height,
            new Rect(shape.Safe[0], shape.Safe[3], shape.Width - shape.Safe[0] - shape.Safe[2], shape.Height - shape.Safe[1] - shape.Safe[3]) });

        /// <summary>Show the page that was just photographed on every screen, then go back to the first one.</summary>
        IEnumerator CaptureScreens(int index, GreaStep step)
        {
            if (!HasScreens())
                yield break;
            var page = string.IsNullOrEmpty(step.Observe) ? step.Root : step.Observe;
            foreach (var shape in shapes)
            {
                if (screensProblem == null && !Turn(shape))
                    screensProblem = "the emulated viewport is not active: GREA_VIEWPORT is not set";
                if (screensProblem != null)
                    break;
                yield return new WaitForSecondsRealtime(shapeSettle);
                yield return null;
                try
                {
                    var root = Root(page);
                    if (root == null)
                        NoteScreen(index, page, step.Label, shape, "\"problem\":" + GreaStepJson.Quote("the page went away before this picture"));
                    else
                        NoteScreen(index, page, step.Label, shape, PhotographScreen(index, shape) + "," + MeasurePage(root));
                }
                catch (Exception error)
                {
                    NoteScreen(index, page, step.Label, shape, "\"problem\":" + GreaStepJson.Quote($"{error.GetType().Name}: {error.Message}"));
                }
            }
            if (screensProblem != null)
            {
                Log("screens skipped detail=" + screensProblem);
                yield break;
            }
            Turn(shapes[0]);
            yield return new WaitForSecondsRealtime(shapeSettle);
        }

        void NoteScreen(int index, string page, string label, ScreenShape shape, string rest)
        {
            var run = Environment.GetEnvironmentVariable("GREA_PROGRESSION_RUN");
            var folder = string.IsNullOrEmpty(run) ? Environment.GetEnvironmentVariable(CaptureEnv) : run;
            File.AppendAllText(System.IO.Path.Combine(folder, "screens.jsonl"),
                $"{{\"contract\":\"{ScreensContract}\",\"scenario\":{GreaStepJson.Quote(scope.Split(' ')[0])},\"step\":{index}," +
                $"\"page\":{GreaStepJson.Quote(page)},\"label\":{GreaStepJson.Quote(label)},\"screen\":{GreaStepJson.Quote(shape.Id)}," +
                $"\"size\":[{shape.Width},{shape.Height}],{rest}}}\n", new UTF8Encoding(false));
        }

        string PhotographScreen(int index, ScreenShape shape)
        {
            var frame = ViewportCapture() ?? throw new InvalidOperationException("the viewport gave no picture");
            try
            {
                if (frame.width != shape.Width || frame.height != shape.Height)
                    throw new InvalidOperationException($"the picture is {frame.width}x{frame.height}");
                var png = Optional("UnityEngine.ImageConversion, UnityEngine.ImageConversionModule", "EncodeToPNG", new[] { typeof(Texture2D) })
                    ?.Invoke(null, new object[] { frame }) as byte[] ?? throw new InvalidOperationException("encoding needs the Image Conversion module");
                var folder = Environment.GetEnvironmentVariable(CaptureEnv);
                Directory.CreateDirectory(folder);
                var path = System.IO.Path.Combine(folder, $"screen-{index:D2}-{shape.Id}-{DateTime.UtcNow:yyyyMMddTHHmmssfffffffZ}.png");
                File.WriteAllBytes(path, png);
                return "\"picture\":" + GreaStepJson.Quote(path);
            }
            finally
            {
                Destroy(frame);
            }
        }

        // ---------- what lies where ----------

        static readonly Vector3[] fourCorners = new Vector3[4];

        static string MeasurePage(GameObject page)
        {
            var screen = new Rect(0, 0, ScreenWide, ScreenHigh);
            var drawn = Resources.FindObjectsOfTypeAll<Graphic>()
                .Where(graphic => graphic.gameObject.scene.IsValid() && graphic.isActiveAndEnabled && graphic.canvas != null &&
                    graphic.canvas.isActiveAndEnabled && !graphic.canvasRenderer.cull && AlphaOf(graphic) > SeenAlpha)
                .OrderBy(graphic => SortingLayer.GetLayerValueFromID(graphic.canvas.sortingLayerID))
                .ThenBy(graphic => graphic.canvas.sortingOrder).ThenBy(graphic => graphic.canvas.renderOrder)
                .ThenBy(graphic => graphic.canvasRenderer.absoluteDepth).ToArray();
            var plates = drawn.Select((graphic, at) => (graphic, at)).Where(one => !IsText(one.graphic) && !IsLetters(one.graphic))
                .Select(one => (one.graphic, one.at, area: Inside(Cut(one.graphic.transform, AreaOf(one.graphic.rectTransform)), screen)))
                .Where(one => one.area.width > 0 && one.area.height > 0).ToArray();
            var texts = new List<string>();
            for (int at = 0; at < drawn.Length && texts.Count < MostNodes; at++)
                if (drawn[at].transform.IsChildOf(page.transform) && IsText(drawn[at]) && !string.IsNullOrWhiteSpace(DisplayedText(drawn[at])))
                {
                    var letters = LettersOf(drawn[at], out var isCut);
                    var seen = Cut(drawn[at].transform, letters);
                    if (seen.width <= 1 || seen.height <= 1 ||
                        plates.Any(plate => plate.at > at && AlphaOf(plate.graphic) >= CoverAlpha && Share(plate.area, seen) >= CoverShare))
                        continue;
                    var frame = FrameOf(drawn[at].transform);
                    texts.Add($"{{\"node\":{NameOf(drawn[at].transform)},\"text\":{Words(drawn[at])},\"letters\":{Box(letters)},\"seen\":{Box(seen)}," +
                        $"\"box\":{Box(AreaOf(drawn[at].rectTransform))},\"cut\":{(isCut ? "true" : "false")}" +
                        (frame == null ? "}" : $",\"frame\":{Box(AreaOf(frame.rectTransform))},\"frameNode\":{NameOf(frame.transform)}}}"));
                }
            // What a window puts over the whole screen to dim it: buttons drawn before it cannot be tapped on purpose.
            var shade = plates.LastOrDefault(plate => plate.graphic.raycastTarget && plate.area.width >= screen.width * 0.98f && plate.area.height >= screen.height * 0.98f);
            var behind = new HashSet<Graphic>(shade.graphic == null ? Array.Empty<Graphic>() : drawn.Take(shade.at));
            var buttons = Tappable(page).Take(MostNodes).Select(node => MeasureButton(node, screen, behind, shade.graphic)).Where(row => row != null);
            var large = plates.Where(plate => plate.area.width * plate.area.height >= screen.width * screen.height * PlateShare).Take(MostNodes)
                .Select(plate => $"{{\"node\":{NameOf(plate.graphic.transform)},\"area\":{Box(plate.area)}," +
                    $"\"page\":{(plate.graphic.transform.IsChildOf(page.transform) ? "true" : "false")}}}");
            return $"\"texts\":[{string.Join(",", texts)}],\"buttons\":[{string.Join(",", buttons)}],\"plates\":[{string.Join(",", large)}]";
        }

        // The runner may live in an assembly whose Screen reads are not retargeted, so it asks the viewport itself.
        static int ScreenWide => ViewportTarget().width;
        static int ScreenHigh => ViewportTarget().height;

        static RenderTexture ViewportTarget() => FindType("GreaDevelopment.Tools.GreaViewportScreen")
            .GetProperty("Target", BindingFlags.Public | BindingFlags.Static).GetValue(null) as RenderTexture;

        static float AlphaOf(Graphic graphic) => graphic.color.a * graphic.canvasRenderer.GetColor().a * graphic.canvasRenderer.GetInheritedAlpha();

        static bool IsText(Graphic graphic) => graphic is Text || IsTmp(graphic);

        static bool IsTmp(Graphic graphic)
        {
            DisplayedText(graphic); // finds the type
            return tmpText != null && tmpText != typeof(void) && tmpText.IsInstanceOfType(graphic);
        }

        // The extra meshes TextMeshPro draws for a second font are part of a text, not pictures.
        static bool IsLetters(Graphic graphic) => graphic.GetType().Name == "TMP_SubMeshUI";

        static string Words(Component node)
        {
            var words = System.Text.RegularExpressions.Regex.Replace(DisplayedText(node) ?? "", "</?[a-zA-Z]+(?:=[^>]*)?>", "").Replace('\n', ' ').Trim();
            return GreaStepJson.Quote(words.Length > ShownLetters ? words.Substring(0, ShownLetters) + "…" : words);
        }

        static string NameOf(Transform node) => GreaStepJson.Quote(PathOf(node, null));

        /// <summary>Where the letters are drawn, in screen points, and whether some are left out for want of room.</summary>
        static Rect LettersOf(Graphic graphic, out bool isCut)
        {
            isCut = false;
            Vector2 low, high;
            if (graphic is Text text)
            {
                var made = text.cachedTextGenerator;
                var scale = 1f / text.pixelsPerUnit;
                (low, high) = (new Vector2(float.MaxValue, float.MaxValue), new Vector2(float.MinValue, float.MinValue));
                var points = made.verts;
                int quads = 0;
                for (int at = 0; at + 3 < points.Count; at += 4)
                {
                    if (points[at].position == points[at + 2].position)
                        continue; // a space, a tag or the end
                    quads++;
                    for (int corner = at; corner < at + 4; corner++)
                        (low, high) = (Vector2.Min(low, points[corner].position * scale), Vector2.Max(high, points[corner].position * scale));
                }
                isCut = text.verticalOverflow == VerticalWrapMode.Truncate && made.characterCountVisible < text.text.TrimEnd().Length;
                if (quads == 0)
                    return AreaOf(text.rectTransform);
            }
            else
            {
                (low, high) = InkOf(graphic);
                // Truncate is the only mode that drops letters without a sign; an ellipsis is meant to be seen.
                isCut = tmpText.GetProperty("overflowMode").GetValue(graphic).ToString() == "Truncate" &&
                    (bool)tmpText.GetProperty("isTextTruncated").GetValue(graphic);
                if (high.x <= low.x || high.y <= low.y)
                    return AreaOf(graphic.rectTransform);
            }
            var matrix = graphic.transform.localToWorldMatrix;
            (fourCorners[0], fourCorners[1], fourCorners[2], fourCorners[3]) = (matrix.MultiplyPoint3x4(low), matrix.MultiplyPoint3x4(new Vector2(low.x, high.y)),
                matrix.MultiplyPoint3x4(high), matrix.MultiplyPoint3x4(new Vector2(high.x, low.y)));
            return Around(CameraOf(graphic.canvas));
        }

        // textBounds of TextMeshPro counts the whole line, with room above and below that no letter fills.
        static (Vector2 low, Vector2 high) InkOf(Graphic graphic)
        {
            var (low, high) = (new Vector2(float.MaxValue, float.MaxValue), new Vector2(float.MinValue, float.MinValue));
            var made = tmpText.GetProperty("textInfo").GetValue(graphic);
            if (made == null)
                return (Vector2.zero, Vector2.zero);
            var letters = (Array)made.GetType().GetField("characterInfo").GetValue(made);
            var count = Mathf.Min((int)made.GetType().GetField("characterCount").GetValue(made), letters?.Length ?? 0);
            if (count == 0)
                return (Vector2.zero, Vector2.zero);
            var letter = letters.GetType().GetElementType();
            var (isVisible, bottomLeft, topRight) = (letter.GetField("isVisible"), letter.GetField("bottomLeft"), letter.GetField("topRight"));
            for (int at = 0; at < count; at++)
            {
                var one = letters.GetValue(at);
                if (!(bool)isVisible.GetValue(one))
                    continue;
                (low, high) = (Vector2.Min(low, (Vector3)bottomLeft.GetValue(one)), Vector2.Max(high, (Vector3)topRight.GetValue(one)));
            }
            return high.x < low.x ? (Vector2.zero, Vector2.zero) : (low, high);
        }

        /// <summary>The picture a text stands on: the nearest one above it in the hierarchy.</summary>
        static Graphic FrameOf(Transform text)
        {
            for (var node = text.parent; node != null; node = node.parent)
                if (node.GetComponent<RectMask2D>() != null || node.GetComponent<Mask>() != null)
                    return null; // the window of a list cuts its rows on purpose
                else if (node.GetComponent<Graphic>() is Graphic graphic && graphic.isActiveAndEnabled && !IsText(graphic) && AlphaOf(graphic) > SeenAlpha)
                    return graphic;
            return null;
        }

        /// <summary>Everything a tap does something on, except what is switched off or lets taps through.</summary>
        static IEnumerable<RectTransform> Tappable(GameObject page) => page.GetComponentsInChildren<RectTransform>(false).Where(node =>
        {
            var click = node.GetComponents<IPointerClickHandler>().OfType<MonoBehaviour>().Any(item => item.isActiveAndEnabled);
            if (!click && SourcePointer(node.gameObject)?.transform != node)
                return false;
            if (node.GetComponent<Selectable>() is Selectable control && !control.IsInteractable())
                return false;
            foreach (var group in node.GetComponentsInParent<CanvasGroup>())
            {
                if (!group.blocksRaycasts || !group.interactable)
                    return false;
                if (group.ignoreParentGroups)
                    break;
            }
            return true;
        });

        static string MeasureButton(RectTransform node, Rect screen, HashSet<Graphic> behind, Graphic shade)
        {
            var canvas = node.GetComponentInParent<Canvas>();
            if (canvas == null)
                return null;
            var own = node.GetComponentsInChildren<Graphic>(false).Where(graphic => graphic.isActiveAndEnabled && graphic.raycastTarget &&
                ClickHandler(graphic.gameObject) == node.gameObject).ToArray();
            var area = own.Length == 0 ? AreaOf(node) : own.Select(graphic => AreaOf(graphic.rectTransform)).Aggregate(Union);
            var seen = Cut(node, area);
            var tapped = Inside(seen, screen);
            int hit = 0, tries = 0;
            var fronts = new List<string>();
            if (tapped.width > 0 && tapped.height > 0)
                for (int row = 0; row < TapsAcross; row++)
                    for (int column = 0; column < TapsAcross; column++, tries++)
                    {
                        var front = Front(new Vector2(tapped.x + tapped.width * (column + 0.5f) / TapsAcross, tapped.y + tapped.height * (row + 0.5f) / TapsAcross));
                        if (front != null && front.transform.IsChildOf(node))
                            hit++;
                        else
                            fronts.Add(front == null ? "" : PathOf(front.transform, null));
                    }
            var over = fronts.GroupBy(name => name).OrderByDescending(group => group.Count()).Select(group => group.Key).FirstOrDefault();
            return $"{{\"node\":{NameOf(node)},\"text\":{GreaStepJson.Quote(string.Join(" ", VisibleText(node.gameObject, null, null).Take(3)))}," +
                $"\"area\":{Box(area)},\"seen\":{Box(seen)},\"hit\":{hit},\"tries\":{tries},\"over\":{GreaStepJson.Quote(over)}" +
                (own.Length > 0 && own.All(behind.Contains) ? $",\"behind\":{NameOf(shade.transform)}}}" : "}");
        }

        static GameObject Front(Vector2 point)
        {
            var system = EventSystem.current;
            if (system == null)
                return null;
            var found = new List<RaycastResult>();
            system.RaycastAll(new PointerEventData(system) { position = point }, found);
            return found.Select(hit => hit.gameObject).FirstOrDefault(hit => !PassesTouch(hit));
        }

        // ---------- rectangles, in screen points from the lower left ----------

        static Camera CameraOf(Canvas canvas) => canvas.rootCanvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : canvas.rootCanvas.worldCamera;

        static Rect AreaOf(RectTransform node)
        {
            node.GetWorldCorners(fourCorners);
            return Around(CameraOf(node.GetComponentInParent<Canvas>()));
        }

        static Rect Around(Camera camera)
        {
            var points = fourCorners.Select(corner => RectTransformUtility.WorldToScreenPoint(camera, corner)).ToArray();
            return Rect.MinMaxRect(points.Min(at => at.x), points.Min(at => at.y), points.Max(at => at.x), points.Max(at => at.y));
        }

        /// <summary>Without what the masks around a node cut away.</summary>
        static Rect Cut(Transform node, Rect area)
        {
            for (var at = node; at != null; at = at.parent)
            {
                var masked = at.GetComponent<RectMask2D>() is RectMask2D clip && clip.isActiveAndEnabled ||
                    at != node && at.GetComponent<Mask>() is Mask mask && mask.isActiveAndEnabled;
                if (masked)
                    area = Inside(area, AreaOf((RectTransform)at));
            }
            return area;
        }

        static Rect Inside(Rect one, Rect other)
        {
            float left = Mathf.Max(one.xMin, other.xMin), low = Mathf.Max(one.yMin, other.yMin);
            return new Rect(left, low, Mathf.Max(0, Mathf.Min(one.xMax, other.xMax) - left), Mathf.Max(0, Mathf.Min(one.yMax, other.yMax) - low));
        }

        static Rect Union(Rect one, Rect other) => Rect.MinMaxRect(Mathf.Min(one.xMin, other.xMin), Mathf.Min(one.yMin, other.yMin),
            Mathf.Max(one.xMax, other.xMax), Mathf.Max(one.yMax, other.yMax));

        static float Share(Rect cover, Rect area)
        {
            var both = Inside(cover, area);
            return both.width * both.height / Mathf.Max(area.width * area.height, 0.01f);
        }

        /// <summary>[left, top, right, bottom] from the upper left, as in the picture.</summary>
        static string Box(Rect area)
        {
            string One(float value) => value.ToString("0.#", System.Globalization.CultureInfo.InvariantCulture);
            return $"[{One(area.xMin)},{One(ScreenHigh - area.yMax)},{One(area.xMax)},{One(ScreenHigh - area.yMin)}]";
        }
    }
}
