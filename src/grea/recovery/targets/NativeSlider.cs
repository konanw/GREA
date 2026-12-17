// Native slider for exported Creator Slider controls (no source runtime).
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.EventSystems;

/// <summary>
/// Creator Slider semantics on uGUI events. The handle sits at <c>-size * pivot + progress * size</c> along the
/// axis of this node; a press on the track or a drag sets <c>progress = clamp01(0.5 + (local - offset) / size)</c>,
/// where <c>offset</c> is the press point inside the handle when the drag starts on it. Unlike
/// <see cref="UnityEngine.UI.Slider"/>, the handle's anchors are never driven, so the saved layout stays the source
/// layout; the handle is placed only while playing.
/// </summary>
[DisallowMultipleComponent]
public sealed class NativeSlider : MonoBehaviour, IPointerDownHandler, IInitializePotentialDragHandler, IDragHandler
{
    public enum Direction { Horizontal, Vertical }

    [System.Serializable] public sealed class SlideEvent : UnityEvent<float> { }

    [SerializeField] RectTransform handle;
    [SerializeField] Direction direction;
    [SerializeField, Range(0, 1)] float progress = .1f;
    [SerializeField] SlideEvent onValueChanged = new SlideEvent();
    Vector2 offset;

    public SlideEvent OnValueChanged => onValueChanged;
    public RectTransform Handle => handle;
    public Direction SlideDirection => direction;

    public float Progress
    {
        get => progress;
        set { progress = Mathf.Clamp01(value); Apply(); }
    }

    public void Configure(RectTransform handleRect, Direction slideDirection, float value)
    {
        handle = handleRect; direction = slideDirection; progress = Mathf.Clamp01(value);
    }

    void OnEnable()
    {
        if (Application.isPlaying) Apply();
    }

    void Apply()
    {
        if (handle == null) return;
        var rect = (RectTransform)transform;
        var axis = (int)direction;
        var size = rect.rect.size[axis];
        var position = handle.localPosition;
        position[axis] = -size * rect.pivot[axis] + progress * size;
        handle.localPosition = position;
    }

    bool OnHandle(PointerEventData eventData) =>
        handle != null && RectTransformUtility.RectangleContainsScreenPoint(handle, eventData.position, eventData.pressEventCamera);

    public void OnInitializePotentialDrag(PointerEventData eventData)
    {
        eventData.useDragThreshold = false;
        offset = Vector2.zero;
        if (OnHandle(eventData))
            RectTransformUtility.ScreenPointToLocalPointInRectangle(handle, eventData.position, eventData.pressEventCamera, out offset);
    }

    public void OnPointerDown(PointerEventData eventData)
    {
        if (eventData.button != PointerEventData.InputButton.Left || OnHandle(eventData)) return;
        offset = Vector2.zero;
        Slide(eventData);
    }

    public void OnDrag(PointerEventData eventData)
    {
        if (eventData.button == PointerEventData.InputButton.Left) Slide(eventData);
    }

    void Slide(PointerEventData eventData)
    {
        if (handle == null) return;
        var rect = (RectTransform)transform;
        if (!RectTransformUtility.ScreenPointToLocalPointInRectangle(rect, eventData.position, eventData.pressEventCamera, out var local)) return;
        var axis = (int)direction;
        var size = rect.rect.size[axis];
        if (size <= 0) return;
        Progress = 0.5f + (local[axis] - offset[axis]) / size;
        onValueChanged.Invoke(progress);
    }
}
