// Native trail for exported Creator MotionStreak components (no source runtime).
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;

/// <summary>
/// A ribbon through the node's recent positions, drawn as canvas geometry so it sorts and clips with the UI around it
/// (a TrailRenderer is invisible on an overlay canvas). Positions are sampled in the root canvas, whose units are the
/// source's; a sample fades over <c>fadeTime</c> seconds and the ribbon is <c>stroke</c> wide.
/// </summary>
[DisallowMultipleComponent]
public sealed class NativeMotionStreak : MaskableGraphic
{
    sealed class Sample { public Vector2 point, direction; public float time; }

    [SerializeField] Texture streakTexture;
    [SerializeField] float fadeTime = 1;
    [SerializeField] float minSegment = 1;
    [SerializeField] float stroke = 64;
    readonly List<Sample> samples = new List<Sample>();

    public override Texture mainTexture => streakTexture != null ? streakTexture : s_WhiteTexture;
    public int SampleCount => samples.Count;

    public void Configure(Texture texture, float fade, float segment, float width)
    {
        streakTexture = texture; fadeTime = Mathf.Max(0, fade); minSegment = segment; stroke = width;
        raycastTarget = false;
        SetAllDirty();
    }

    public void Clear() { samples.Clear(); SetVerticesDirty(); }

    protected override void OnEnable() { base.OnEnable(); Clear(); }

    Transform Space => canvas != null ? canvas.rootCanvas.transform : transform.root;

    void LateUpdate()
    {
        if (!Application.isPlaying) return;
        Vector2 now = Space.InverseTransformPoint(transform.position);
        // The source compares the squared distance with minSeg, and keeps moving the newest sample until it is passed.
        var head = samples.Count > 1 && (samples[0].point - now).sqrMagnitude < minSegment ? samples[0] : null;
        if (head == null) samples.Insert(0, head = new Sample());
        head.point = now; head.time = fadeTime + Time.deltaTime;
        if (samples.Count > 1) head.direction = samples[1].direction = (head.point - samples[1].point).normalized;
        for (var i = samples.Count - 1; i >= 0; i--)
        {
            samples[i].time -= Time.deltaTime;
            if (samples[i].time < 0) samples.RemoveAt(i);
        }
        SetVerticesDirty();
    }

    protected override void OnPopulateMesh(VertexHelper mesh)
    {
        mesh.Clear();
        if (samples.Count < 2 || fadeTime <= 0) return;
        var space = Space;
        for (var i = samples.Count - 1; i >= 0; i--)
        {
            var sample = samples[i];
            var progress = Mathf.Clamp01(sample.time / fadeTime);
            var point = sample.point;
            // The oldest end slides toward the next sample as it fades.
            if (i == samples.Count - 1) point = samples[i - 1].point - sample.direction * progress;
            var side = new Vector2(-sample.direction.y, sample.direction.x) * (stroke / 2);
            Color tint = color; tint.a *= progress;
            // Source v grows downward in the image.
            mesh.AddVert(transform.InverseTransformPoint(space.TransformPoint(point + side)), tint, new Vector2(1, 1 - progress));
            mesh.AddVert(transform.InverseTransformPoint(space.TransformPoint(point - side)), tint, new Vector2(0, 1 - progress));
            var count = mesh.currentVertCount;
            if (count < 4) continue;
            mesh.AddTriangle(count - 4, count - 2, count - 3);
            mesh.AddTriangle(count - 3, count - 2, count - 1);
        }
    }
}
