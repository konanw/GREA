using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

// A bounded native UI event sink. It never invokes recovered business events.
[DisallowMultipleComponent]
public sealed class NativeInputBlocker : MonoBehaviour,
    IPointerDownHandler, IPointerUpHandler, IPointerClickHandler,
    IPointerEnterHandler, IPointerExitHandler, IScrollHandler,
    IBeginDragHandler, IDragHandler, IEndDragHandler
{
    [SerializeField] private Graphic surface;
    [SerializeField] private bool previousRaycast;
    [SerializeField] private bool ownsSurface;
    [SerializeField] private bool sourceActivityOverrideConfigured;
    [SerializeField] private bool sourceEnabledAtCapture;
    [SerializeField] private bool sourceActiveAtCapture;
    private NativeInputBlockerSurface runtimeSurface;
    public Graphic Surface => surface;
    public bool OwnsSurface => ownsSurface;
    public bool PreviousRaycast => previousRaycast;

    // Import can create a hierarchy while its eventual source parents are
    // still active, then restore authored parent activity before saving.
    // Reapply source-effective input state at that boundary instead of relying
    // on an OnEnable/OnDisable callback to follow the final hierarchy.
    public bool SynchronizeSourceActivity(bool sourceEnabled, bool sourceActive)
    {
        if (surface == null || enabled != sourceEnabled) return false;
        sourceActivityOverrideConfigured = true;
        sourceEnabledAtCapture = sourceEnabled;
        sourceActiveAtCapture = sourceActive;
        Apply(sourceEnabled && sourceActive);
        var sourceEffectiveActive = sourceEnabled && sourceActive;
        return surface.raycastTarget == (sourceEffectiveActive || (!ownsSurface && previousRaycast)) &&
            (!ownsSurface || surface.enabled == sourceEffectiveActive);
    }

    public void Configure(Graphic existing)
    {
        sourceActivityOverrideConfigured = false;
        surface = existing;
        if (surface == null) {
            surface = gameObject.AddComponent<NativeInputBlockerSurface>();
            ownsSurface = true;
        }
        previousRaycast = surface.raycastTarget;
        Apply(isActiveAndEnabled);
    }
    void OnEnable() { Apply(true); }
    void OnDisable() { Apply(false); }
    void OnDestroy() { if (Application.isPlaying && runtimeSurface) Destroy(runtimeSurface.gameObject); }
    void Apply(bool active) {
        if (surface == null) return;
        if (Application.isPlaying) {
            ApplyRuntimeSurface(active);
            return;
        }
        if (sourceActivityOverrideConfigured)
            active = enabled && sourceEnabledAtCapture && sourceActiveAtCapture;
        surface.raycastTarget = active || (!ownsSurface && previousRaycast);
        if (ownsSurface) surface.enabled = active;
    }

    void ApplyRuntimeSurface(bool active)
    {
        // Creator stops propagation from this node. Its children still have
        // their own hit targets, independent of the background's render order.
        surface.raycastTarget = !active && !ownsSurface && previousRaycast;
        if (ownsSurface) surface.enabled = false;
        if (active && !runtimeSurface) {
            runtimeSurface = FindRuntimeSurface();
            if (!runtimeSurface) {
                var hit = new GameObject("Source input blocker", typeof(RectTransform), typeof(LayoutElement),
                                         typeof(NativeInputBlockerSurface), typeof(NativeInputBlockerChild));
                var rect = (RectTransform)hit.transform;
                rect.SetParent(transform, false);
                rect.SetAsFirstSibling();
                rect.anchorMin = Vector2.zero;
                rect.anchorMax = Vector2.one;
                rect.offsetMin = rect.offsetMax = Vector2.zero;
                hit.GetComponent<LayoutElement>().ignoreLayout = true;
                runtimeSurface = hit.GetComponent<NativeInputBlockerSurface>();
                runtimeSurface.canvasRenderer.cullTransparentMesh = false;
            }
        }
        if (runtimeSurface) {
            runtimeSurface.enabled = active;
            runtimeSurface.raycastTarget = active;
        }
    }

    NativeInputBlockerSurface FindRuntimeSurface()
    {
        foreach (Transform child in transform)
            if (child.TryGetComponent<NativeInputBlockerChild>(out _))
                return child.GetComponent<NativeInputBlockerSurface>();
        return null;
    }

    public void OnPointerDown(PointerEventData e) { e.Use(); }
    public void OnPointerUp(PointerEventData e) { e.Use(); }
    public void OnPointerClick(PointerEventData e) { e.Use(); }
    public void OnPointerEnter(PointerEventData e) { e.Use(); }
    public void OnPointerExit(PointerEventData e) { e.Use(); }
    public void OnScroll(PointerEventData e) { e.Use(); }
    public void OnBeginDrag(PointerEventData e) { e.Use(); }
    public void OnDrag(PointerEventData e) { e.Use(); }
    public void OnEndDrag(PointerEventData e) { e.Use(); }
}

internal sealed class NativeInputBlockerChild : MonoBehaviour, ICanvasRaycastFilter
{
    readonly List<Graphic> graphics = new List<Graphic>();

    public bool IsRaycastLocationValid(Vector2 screenPoint, Camera eventCamera)
    {
        var owner = transform.parent;
        if (!owner) return false;
        owner.GetComponentsInChildren(false, graphics);
        foreach (var graphic in graphics) {
            if (graphic.transform == owner || graphic.transform == transform ||
                !graphic.isActiveAndEnabled || !graphic.raycastTarget || graphic.depth < 0) continue;
            var target = ExecuteEvents.GetEventHandler<IPointerDownHandler>(graphic.gameObject) ??
                         ExecuteEvents.GetEventHandler<IBeginDragHandler>(graphic.gameObject);
            if (!target || target.transform == owner || !target.transform.IsChildOf(owner)) continue;
            var canvas = graphic.canvas;
            var camera = canvas && canvas.renderMode == RenderMode.ScreenSpaceOverlay
                ? null : canvas && canvas.worldCamera ? canvas.worldCamera : eventCamera;
            if (RectTransformUtility.RectangleContainsScreenPoint(graphic.rectTransform, screenPoint, camera) &&
                graphic.Raycast(screenPoint, camera)) return false;
        }
        return true;
    }
}
