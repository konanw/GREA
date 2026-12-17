// Native page dots for exported Creator PageViewIndicator controls (no source runtime).
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;

/// <summary>One image per page, centred on this node along the axis; the current page is opaque, the others half.</summary>
[DisallowMultipleComponent]
public sealed class NativePageIndicator : MonoBehaviour
{
    public enum Direction { Horizontal, Vertical }

    [SerializeField] Sprite frame;
    [SerializeField] Direction direction;
    [SerializeField] Vector2 cellSize = new Vector2(20, 20);
    [SerializeField] float spacing;
    readonly List<Image> marks = new List<Image>();

    public int Count => marks.Count;

    public void Configure(Sprite sprite, Direction axis, Vector2 size, float gap)
    {
        frame = sprite; direction = axis; cellSize = size; spacing = gap;
    }

    public void Show(int pages, int current)
    {
        while (marks.Count > Mathf.Max(0, pages))
        {
            var extra = marks[marks.Count - 1];
            marks.RemoveAt(marks.Count - 1);
            if (extra != null) Destroy(extra.gameObject);
        }
        while (marks.Count < pages) marks.Add(Create());
        Place();
        for (var i = 0; i < marks.Count; i++) marks[i].color = new Color(1, 1, 1, i == current ? 1 : .5f);
    }

    Image Create()
    {
        var node = new GameObject("indicator", typeof(RectTransform)) { layer = gameObject.layer };
        node.transform.SetParent(transform, false);
        var image = node.AddComponent<Image>();
        image.sprite = frame; image.raycastTarget = false;
        image.rectTransform.sizeDelta = cellSize;
        return image;
    }

    void Place()
    {
        // The node grows to its marks, as Creator's container layout does.
        var axis = (int)direction;
        var rect = (RectTransform)transform;
        var length = marks.Count * cellSize[axis] + Mathf.Max(0, marks.Count - 1) * spacing;
        rect.SetSizeWithCurrentAnchors(direction == Direction.Horizontal ? RectTransform.Axis.Horizontal : RectTransform.Axis.Vertical, length);
        var sign = direction == Direction.Horizontal ? 1 : -1;
        for (var i = 0; i < marks.Count; i++)
        {
            var position = rect.rect.center;
            position[axis] += sign * (i * (cellSize[axis] + spacing) + (cellSize[axis] - length) / 2);
            marks[i].rectTransform.localPosition = position;
        }
    }
}
