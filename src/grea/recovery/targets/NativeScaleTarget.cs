// Creator scale transition on a node other than the control's own (no source runtime).
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

/// <summary>
/// Creator Button/Toggle <c>Transition.SCALE</c> whose target is another node: while the control is pressed the
/// target scales to <c>original * zoomScale</c>, and back on release or exit, over <c>duration</c> seconds.
/// A Selectable's own Animation transition can only animate its own node, so the control keeps
/// <c>Transition.None</c> and this component drives the target.
/// </summary>
[DisallowMultipleComponent]
public sealed class NativeScaleTarget : MonoBehaviour, IPointerDownHandler, IPointerUpHandler, IPointerExitHandler, IPointerEnterHandler
{
    [SerializeField] Transform target;
    [SerializeField] float zoomScale = 1.2f;
    [SerializeField] float duration = .1f;
    Vector3 original;
    Vector3 from, to;
    float elapsed = -1;
    bool pressed;
    Selectable owner;

    public Transform Target => target;
    public float ZoomScale => zoomScale;
    public float Duration => duration;

    public void Configure(Transform scaled, float zoom, float seconds)
    {
        target = scaled; zoomScale = zoom; duration = seconds;
    }

    void Awake()
    {
        owner = GetComponent<Selectable>();
        if (target != null) original = target.localScale;
    }

    bool Interactable => owner == null || owner.IsInteractable();

    void Zoom(bool down)
    {
        if (target == null) return;
        from = target.localScale;
        to = down ? original * zoomScale : original;
        elapsed = 0;
        if (duration <= 0) { target.localScale = to; elapsed = -1; }
    }

    public void OnPointerDown(PointerEventData eventData)
    {
        if (eventData.button != PointerEventData.InputButton.Left || !Interactable) return;
        pressed = true; Zoom(true);
    }

    public void OnPointerUp(PointerEventData eventData)
    {
        if (!pressed) return;
        pressed = false; Zoom(false);
    }

    public void OnPointerExit(PointerEventData eventData)
    {
        if (pressed) Zoom(false);
    }

    public void OnPointerEnter(PointerEventData eventData)
    {
        if (pressed && Interactable) Zoom(true);
    }

    void OnDisable()
    {
        pressed = false;
        if (target != null && elapsed >= 0) target.localScale = original;
        elapsed = -1;
    }

    void Update()
    {
        if (elapsed < 0 || target == null) return;
        elapsed += Time.unscaledDeltaTime;
        var t = Mathf.Clamp01(elapsed / duration);
        target.localScale = Vector3.Lerp(from, to, t);
        if (t >= 1) elapsed = -1;
    }
}
