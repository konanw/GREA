// Conversion-only Editor adapter: native-mode controls and export-time persistent calls.
// The plan (targets/native_controls.py) decides every value; this file only writes UGUI/TMP components.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEditor.Events;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.UI;

public static class GreaNativeControls
{
    [Serializable] public class Colors { public float[] normalColor, hoverColor, pressedColor, disabledColor; }
    [Serializable] public class Sprites { public string normalSprite, hoverSprite, pressedSprite, disabledSprite; }
    [Serializable] public class Spec
    {
        public string kind, policy, targetNode, checkMarkNode, group, contentNode, viewportNode, barNode, mode, handleNode, direction, scaleTarget;
        public string textNode, placeholderNode, text, contentType, lineType, backgroundSprite;
        public int transition, characterLimit;
        public bool interactable = true, isOn, allowSwitchOff, horizontal, vertical, inertia, elastic, reverse, contentAssignedByCode;
        public float zoomScale, duration, elasticity, decelerationRate, progress, totalLength;
        public string[] clips; public string defaultClip; public bool playOnLoad;
        public string indicatorNode, frame, clearFlags;
        public bool freeSize, orthographic;
        public float scrollThreshold, autoPageTurningThreshold, pageTurningSpeed, pageTurningEventTiming, brake, spacing;
        public float fadeTime, minSegment, stroke, lineWidth, orthoHeight, fieldOfView, near, far, depth;
        public float[] cellSize, color, strokeColor, fillColor;
        public string skeleton, skin, animation; public bool loop, premultipliedAlpha; public float timeScale = 1;
        public Colors colors; public Sprites sprites;
    }
    [Serializable] public class Call
    {
        public string @event, status, targetNode, targetComponent, sourceClass, typeName, method, mode, argument;
        public int ordinal;
    }

    static Color ToColor(float[] value) =>
        value == null || value.Length != 4 ? Color.white : new Color(value[0] / 255f, value[1] / 255f, value[2] / 255f, value[3] / 255f);

    static GameObject Node(IDictionary<string, GameObject> nodes, string id) =>
        !string.IsNullOrEmpty(id) && nodes.TryGetValue(id, out var go) ? go : null;

    static Sprite Frame(IDictionary<string, Sprite> sprites, string id) =>
        !string.IsNullOrEmpty(id) && sprites.TryGetValue(id, out var sprite) ? sprite : null;

    /// <summary>Creator Button/Toggle transitions on a UGUI Selectable. Scale (3) is left to the caller's controller.</summary>
    public static void ConfigureSelectable(Selectable selectable, Spec spec, GameObject owner, IDictionary<string, GameObject> nodes,
                                           IDictionary<string, Sprite> sprites)
    {
        var target = Node(nodes, spec.targetNode) ?? owner;
        selectable.interactable = spec.interactable;
        selectable.targetGraphic = target.GetComponent<Graphic>();
        selectable.navigation = new Navigation { mode = Navigation.Mode.None };
        switch (spec.transition)
        {
            case 1:
                selectable.transition = Selectable.Transition.ColorTint;
                var normal = ToColor(spec.colors?.normalColor);
                selectable.colors = new ColorBlock
                {
                    normalColor = normal, highlightedColor = ToColor(spec.colors?.hoverColor), pressedColor = ToColor(spec.colors?.pressedColor),
                    selectedColor = normal, disabledColor = ToColor(spec.colors?.disabledColor), colorMultiplier = 1, fadeDuration = spec.duration,
                };
                break;
            case 2:
                selectable.transition = Selectable.Transition.SpriteSwap;
                selectable.spriteState = new SpriteState
                {
                    highlightedSprite = Frame(sprites, spec.sprites?.hoverSprite), pressedSprite = Frame(sprites, spec.sprites?.pressedSprite),
                    selectedSprite = Frame(sprites, spec.sprites?.hoverSprite), disabledSprite = Frame(sprites, spec.sprites?.disabledSprite),
                };
                var image = selectable.targetGraphic as Image;
                var normalFrame = Frame(sprites, spec.sprites?.normalSprite);
                if (image != null && normalFrame != null) image.sprite = normalFrame;
                break;
            default:
                selectable.transition = Selectable.Transition.None;
                break;
        }
    }

    /// <summary>Add the native component of one planned control; returns it, or null for kinds written elsewhere.</summary>
    public static Component Apply(Spec spec, bool enabled, GameObject go, IDictionary<string, GameObject> nodes,
                                  IDictionary<string, Sprite> sprites, List<string> diagnostics, string sourceId)
    {
        switch (spec.kind)
        {
            case "button":
            {
                var button = go.AddComponent<Button>();
                ConfigureSelectable(button, spec, go, nodes, sprites);
                button.enabled = enabled;
                return button;
            }
            case "toggle":
            {
                var toggle = go.AddComponent<Toggle>();
                ConfigureSelectable(toggle, spec, go, nodes, sprites);
                var mark = Node(nodes, spec.checkMarkNode);
                toggle.graphic = mark != null ? mark.GetComponent<Graphic>() : null;
                toggle.SetIsOnWithoutNotify(spec.isOn);
                toggle.enabled = enabled;
                return toggle;
            }
            case "toggleGroup":
            {
                var group = go.AddComponent<ToggleGroup>();
                group.allowSwitchOff = spec.allowSwitchOff;
                group.enabled = enabled;
                return group;
            }
            case "scrollRect":
            {
                return AddScroll(spec, enabled, go, nodes, diagnostics, sourceId);
            }
            case "pageView":
            {
                AddScroll(spec, enabled, go, nodes, diagnostics, sourceId);
                var pages = go.AddComponent<NativePageView>();
                pages.Configure(spec.direction == "vertical" ? NativePageView.Direction.Vertical : NativePageView.Direction.Horizontal,
                                spec.freeSize ? NativePageView.SizeMode.Free : NativePageView.SizeMode.Unified, spec.scrollThreshold,
                                spec.autoPageTurningThreshold, spec.pageTurningSpeed, spec.pageTurningEventTiming, spec.brake);
                pages.enabled = enabled;
                return pages;
            }
            case "pageIndicator":
            {
                var indicator = go.AddComponent<NativePageIndicator>();
                indicator.Configure(Frame(sprites, spec.frame),
                                    spec.direction == "vertical" ? NativePageIndicator.Direction.Vertical : NativePageIndicator.Direction.Horizontal,
                                    spec.cellSize != null && spec.cellSize.Length == 2 ? new Vector2(spec.cellSize[0], spec.cellSize[1]) : new Vector2(20, 20),
                                    spec.spacing);
                indicator.enabled = enabled;
                return indicator;
            }
            case "motionStreak":
            {
                var streak = go.AddComponent<NativeMotionStreak>();
                var frame = Frame(sprites, spec.frame);
                streak.Configure(frame != null ? frame.texture : null, spec.fadeTime, spec.minSegment, spec.stroke);
                streak.color = ToColor(spec.color);
                streak.enabled = enabled;
                return streak;
            }
            case "graphics":
            {
                // The drawing component ships with the source package runtime, so it is looked up by name.
                var type = ResolveType("CreatorDrawing");
                if (type == null) { diagnostics.Add("NATIVE_DRAWING_MISSING: " + sourceId); return null; }
                var drawing = (Behaviour)go.AddComponent(type);
                type.GetField("lineWidth").SetValue(drawing, spec.lineWidth);
                type.GetField("strokeColor").SetValue(drawing, (Color32)ToColor(spec.strokeColor));
                type.GetField("fillColor").SetValue(drawing, (Color32)ToColor(spec.fillColor));
                drawing.enabled = enabled;
                return drawing;
            }
            case "camera":
            {
                var camera = go.AddComponent<Camera>();
                camera.orthographic = spec.orthographic; camera.orthographicSize = spec.orthoHeight; camera.fieldOfView = spec.fieldOfView;
                camera.nearClipPlane = spec.near; camera.farClipPlane = spec.far; camera.depth = spec.depth;
                camera.backgroundColor = ToColor(spec.color);
                if (Enum.TryParse(spec.clearFlags, out CameraClearFlags clear)) camera.clearFlags = clear;
                camera.enabled = enabled;
                return camera;
            }
            case "canvas":
            {
                // A nested canvas needs its own raycaster; the launch scene sets the render mode and scaler.
                var canvas = go.AddComponent<Canvas>();
                go.AddComponent<GraphicRaycaster>();
                canvas.enabled = enabled;
                return canvas;
            }
            case "progressBar":
            {
                var bar = go.AddComponent<NativeProgressBar>();
                var barNode = Node(nodes, spec.barNode);
                var mode = spec.mode == "vertical" ? NativeProgressBar.Mode.Vertical : spec.mode == "filled" ? NativeProgressBar.Mode.Filled : NativeProgressBar.Mode.Horizontal;
                bar.Configure(barNode != null ? (RectTransform)barNode.transform : null, barNode != null ? barNode.GetComponent<Image>() : null,
                              mode, spec.reverse, spec.totalLength, spec.progress);
                bar.enabled = enabled;
                return bar;
            }
            case "slider":
            {
                var slider = go.AddComponent<NativeSlider>();
                var handle = Node(nodes, spec.handleNode);
                slider.Configure(handle != null ? (RectTransform)handle.transform : null,
                                 spec.direction == "vertical" ? NativeSlider.Direction.Vertical : NativeSlider.Direction.Horizontal, spec.progress);
                slider.enabled = enabled;
                return slider;
            }
            case "spine":
            {
                // Spine-typed adapter, installed only with the Spine 4.3 runtime.
                var adapter = SpineAdapter();
                if (adapter == null) { diagnostics.Add("NATIVE_SPINE_RUNTIME_MISSING: " + sourceId); return null; }
                return (Component)adapter.GetMethod("Apply").Invoke(null, new object[] { spec, enabled, go, diagnostics, sourceId });
            }
            case "inputField":
            {
                var input = go.AddComponent<TMPro.TMP_InputField>();
                var text = Node(nodes, spec.textNode);
                var placeholder = Node(nodes, spec.placeholderNode);
                input.textViewport = (RectTransform)go.transform;
                input.textComponent = text != null ? text.GetComponent<TMPro.TMP_Text>() : null;
                input.placeholder = placeholder != null ? placeholder.GetComponent<Graphic>() : null;
                input.characterLimit = spec.characterLimit;
                if (Enum.TryParse(spec.contentType, out TMPro.TMP_InputField.ContentType content)) input.contentType = content;
                if (Enum.TryParse(spec.lineType, out TMPro.TMP_InputField.LineType line)) input.lineType = line;
                input.SetTextWithoutNotify(spec.text ?? "");
                var background = Frame(sprites, spec.backgroundSprite);
                if (background != null)
                {
                    var image = go.GetComponent<Image>() ?? go.AddComponent<Image>();
                    image.sprite = background; image.type = Image.Type.Sliced;
                    input.targetGraphic = image;
                }
                if (input.textComponent == null) diagnostics.Add("NATIVE_INPUT_TEXT_MISSING: " + sourceId);
                input.enabled = enabled;
                return input;
            }
            default:
                return null;
        }
    }

    static ScrollRect AddScroll(Spec spec, bool enabled, GameObject go, IDictionary<string, GameObject> nodes, List<string> diagnostics, string sourceId)
    {
        var scroll = go.AddComponent<ScrollRect>();
        var content = Node(nodes, spec.contentNode);
        scroll.content = content != null ? (RectTransform)content.transform : null;
        var viewport = Node(nodes, spec.viewportNode) ?? go;
        scroll.viewport = (RectTransform)viewport.transform;
        scroll.horizontal = spec.horizontal; scroll.vertical = spec.vertical;
        scroll.movementType = spec.elastic ? ScrollRect.MovementType.Elastic : ScrollRect.MovementType.Clamped;
        scroll.elasticity = spec.elasticity; scroll.inertia = spec.inertia; scroll.decelerationRate = spec.decelerationRate;
        scroll.enabled = enabled;
        if (content == null && !spec.contentAssignedByCode) diagnostics.Add("NATIVE_SCROLL_CONTENT_MISSING: " + sourceId);
        return scroll;
    }

    /// <summary>The planned native component on its node, or null.</summary>
    public static Behaviour Find(Spec spec, GameObject go)
    {
        return spec.kind switch
        {
            "button" => go.GetComponent<Button>(),
            "toggle" => go.GetComponent<Toggle>(),
            "toggleGroup" => go.GetComponent<ToggleGroup>(),
            "scrollRect" => go.GetComponent<ScrollRect>(),
            "progressBar" => go.GetComponent<NativeProgressBar>(),
            "slider" => go.GetComponent<NativeSlider>(),
            "pageView" => go.GetComponent<NativePageView>(),
            "pageIndicator" => go.GetComponent<NativePageIndicator>(),
            "motionStreak" => go.GetComponent<NativeMotionStreak>(),
            "graphics" => ResolveType("CreatorDrawing") is Type drawing ? go.GetComponent(drawing) as Behaviour : null,
            "camera" => go.GetComponent<Camera>(),
            "canvas" => go.GetComponent<Canvas>(),
            "animation" => go.GetComponent<Animator>(),
            "spine" => SpineAdapter()?.GetMethod("Find").Invoke(null, new object[] { go }) as Behaviour,
            "inputField" => go.GetComponent<TMPro.TMP_InputField>(),
            _ => null,
        };
    }

    static Type spineAdapter;
    static bool spineAdapterResolved;

    /// <summary>The Spine 4.3 adapter class, wherever the project's generated root namespace put it; null without it.</summary>
    static Type SpineAdapter()
    {
        if (spineAdapterResolved) return spineAdapter;
        spineAdapterResolved = true;
        foreach (var assembly in AppDomain.CurrentDomain.GetAssemblies())
        {
            Type[] types;
            try { types = assembly.GetTypes(); }
            catch (ReflectionTypeLoadException error) { types = error.Types.Where(t => t != null).ToArray(); }
            spineAdapter = types.FirstOrDefault(t => t.Name == "NativeSpineControls" && t.GetMethod("Apply") != null);
            if (spineAdapter != null) break;
        }
        return spineAdapter;
    }

    /// <summary>Creator scale transition on another node: the control keeps Transition.None and scales that node.</summary>
    public static bool ConfigureScaleTarget(Spec spec, GameObject go, IDictionary<string, GameObject> nodes, List<string> diagnostics, string sourceId)
    {
        if (spec.transition != 3 || string.IsNullOrEmpty(spec.scaleTarget)) return false;
        var target = Node(nodes, spec.scaleTarget);
        if (target == null) { diagnostics.Add("NATIVE_SCALE_TARGET_MISSING: " + sourceId); return true; }
        if (!go.TryGetComponent(out NativeScaleTarget scaled)) scaled = go.AddComponent<NativeScaleTarget>();
        scaled.Configure(target.transform, spec.zoomScale, spec.duration);
        return true;
    }

    /// <summary>Saved-asset check: the planned native component exists with the source enabled flag.</summary>
    public static bool Readback(Spec spec, GameObject go, bool enabled)
    {
        var found = Find(spec, go);
        return found != null && found.enabled == enabled;
    }

    /// <summary>Join planned toggles to their ToggleGroup once every control exists.</summary>
    public static void JoinGroups(IEnumerable<KeyValuePair<string, Spec>> toggles, IDictionary<string, Component> created)
    {
        foreach (var pair in toggles)
        {
            if (string.IsNullOrEmpty(pair.Value.group)) continue;
            if (created.TryGetValue(pair.Key, out var toggle) && created.TryGetValue(pair.Value.group, out var group))
                ((Toggle)toggle).group = (ToggleGroup)group;
        }
    }

    /// <summary>Give each planned page view its indicator once every control exists.</summary>
    public static void JoinIndicators(IEnumerable<KeyValuePair<string, Spec>> pages, IDictionary<string, Component> created,
                                      IDictionary<string, GameObject> nodes, List<string> diagnostics)
    {
        foreach (var pair in pages)
        {
            if (string.IsNullOrEmpty(pair.Value.indicatorNode)) continue;
            var target = Node(nodes, pair.Value.indicatorNode);
            if (created.TryGetValue(pair.Key, out var view) && view is NativePageView pageView && target != null &&
                target.TryGetComponent(out NativePageIndicator indicator)) pageView.SetIndicator(indicator);
            else diagnostics.Add("NATIVE_PAGE_INDICATOR_MISSING: " + pair.Key);
        }
    }

    static UnityEventBase EventOf(Component control, string name)
    {
        switch (control)
        {
            case Toggle toggle when name == "onValueChanged": return toggle.onValueChanged;
            case Button button when name == "onClick": return button.onClick;
            case ScrollRect scroll when name == "onValueChanged": return scroll.onValueChanged;
            case NativePageView pages when name == "onPageTurning": return pages.OnPageTurning;
            case NativePageView pages when name == "onValueChanged": return pages.GetComponent<ScrollRect>().onValueChanged;
            case NativeSlider slider when name == "onValueChanged": return slider.OnValueChanged;
            case TMPro.TMP_InputField input:
                return name == "onSelect" ? input.onSelect : name == "onValueChanged" ? input.onValueChanged :
                       name == "onEndEdit" ? input.onEndEdit : name == "onSubmit" ? (UnityEventBase)input.onSubmit : null;
            default: return null;
        }
    }

    /// <summary>The C# type a call targets, by full or simple name across the loaded assemblies.</summary>
    public static Type ResolveType(string name)
    {
        if (string.IsNullOrEmpty(name)) return null;
        foreach (var assembly in AppDomain.CurrentDomain.GetAssemblies())
        {
            Type[] types;
            try { types = assembly.GetTypes(); }
            catch (ReflectionTypeLoadException error) { types = error.Types.Where(t => t != null).ToArray(); }
            var found = types.FirstOrDefault(t => typeof(Component).IsAssignableFrom(t) && (t.FullName == name || t.Name == name));
            if (found != null) return found;
        }
        return null;
    }

    /// <summary>Write the planned source handlers as persistent calls; unresolved ones are reported, never guessed.</summary>
    public static int BindPersistentCalls(Component control, Call[] calls, IDictionary<string, GameObject> nodes, List<string> diagnostics, string sourceId)
    {
        var bound = 0;
        foreach (var call in calls ?? Array.Empty<Call>())
        {
            if (call.status != "bound") { diagnostics.Add("PERSISTENT_CALL_PENDING: " + sourceId + " " + call.status + " " + call.method); continue; }
            var unityEvent = control != null ? EventOf(control, call.@event) : null;
            var target = Node(nodes, call.targetNode);
            var type = ResolveType(call.typeName);
            var receiver = target != null && type != null ? target.GetComponent(type) : null;
            if (unityEvent == null || receiver == null)
            {
                diagnostics.Add("PERSISTENT_CALL_TARGET_MISSING: " + sourceId + " " + call.typeName + "." + call.method);
                continue;
            }
            const BindingFlags flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
            if (call.mode == "String")
            {
                var method = type.GetMethod(call.method, flags, null, new[] { typeof(string) }, null);
                if (method == null || method.ReturnType != typeof(void)) { diagnostics.Add("PERSISTENT_CALL_SIGNATURE: " + sourceId + " " + call.method + "(string)"); continue; }
                UnityEventTools.AddStringPersistentListener(unityEvent, (UnityAction<string>)Delegate.CreateDelegate(typeof(UnityAction<string>), receiver, method), call.argument ?? "");
            }
            else
            {
                var method = type.GetMethod(call.method, flags, null, Type.EmptyTypes, null);
                if (method == null || method.ReturnType != typeof(void)) { diagnostics.Add("PERSISTENT_CALL_SIGNATURE: " + sourceId + " " + call.method + "()"); continue; }
                UnityEventTools.AddVoidPersistentListener(unityEvent, (UnityAction)Delegate.CreateDelegate(typeof(UnityAction), receiver, method));
            }
            bound++;
        }
        return bound;
    }
}
