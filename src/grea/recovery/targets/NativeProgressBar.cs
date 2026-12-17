// Native progress bar for exported Creator ProgressBar controls (no source runtime).
using UnityEngine;
using UnityEngine.UI;

[DisallowMultipleComponent]
public sealed class NativeProgressBar : MonoBehaviour
{
    public enum Mode { Horizontal, Vertical, Filled }

    [SerializeField] RectTransform bar;
    [SerializeField] Image fill;
    [SerializeField] Mode mode;
    [SerializeField] bool reverse;
    [SerializeField] float totalLength = 1;
    [SerializeField, Range(0, 1)] float progress = .1f;

    public float Progress
    {
        get => progress;
        set { progress = Mathf.Clamp01(value); Apply(); }
    }

    public float TotalLength
    {
        get => totalLength;
        set { totalLength = value; Apply(); }
    }

    public void Configure(RectTransform barRect, Image filledImage, Mode barMode, bool reversed, float length, float value)
    {
        bar = barRect; fill = filledImage; mode = barMode; reverse = reversed; totalLength = length; progress = Mathf.Clamp01(value);
        Apply();
    }

    void OnValidate() => Apply();

    /// <summary>Creator sizes the bar to totalLength * progress along its axis; reverse grows from the far edge.</summary>
    void Apply()
    {
        if (mode == Mode.Filled)
        {
            if (fill == null) return;
            fill.type = Image.Type.Filled;
            fill.fillAmount = reverse ? 1 - progress : progress;
            return;
        }
        if (bar == null) return;
        var axis = mode == Mode.Horizontal ? 0 : 1;
        var pivot = bar.pivot;
        pivot[axis] = reverse ? 1 : 0;
        bar.pivot = pivot;
        bar.SetSizeWithCurrentAnchors(axis == 0 ? RectTransform.Axis.Horizontal : RectTransform.Axis.Vertical, totalLength * progress);
    }
}
