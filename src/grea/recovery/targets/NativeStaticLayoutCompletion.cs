using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;

// Source-backed Cocos Creator Layout / Widget completion carrier.
// Layout uses CCLayout.js (2.4.15) and the grid in layout.ts (3.8.8).
// This component never edits a prefab pose during import or in Edit Mode. Start/Update
// apply constraints only in Play Mode; validation should call ApplyNow on a disposable clone.
[DisallowMultipleComponent, RequireComponent(typeof(RectTransform))]
public sealed class NativeStaticLayoutCompletion : MonoBehaviour
{
    [Serializable]
    public sealed class LayoutSlot
    {
        public string sourceComponentId;
        public int componentOrder;
        public bool sourceEnabled;
        public int layoutType, resize, startAxis, horizontalDirection, verticalDirection;
        public bool affectedByScale;
        public Vector4 padding; // left, bottom, right, top; fractional and negative values are preserved.
        public Vector2 spacingXY, cellSize, sourceLayoutCacheSize;
        public bool hasSourceLayoutCacheSize;
        public string[] sourceFieldPresence, unknownSourceFields;
        internal bool Creator38Grid { get; set; }
        internal int Constraint { get; set; }
        internal int ConstraintNum { get; set; } = 2;
    }

    [Serializable]
    public sealed class WidgetSlot
    {
        public string sourceComponentId;
        public int componentOrder;
        public bool sourceEnabled;
        public int alignFlags, alignMode;
        public Vector4 margins; // left, bottom, right, top.
        public Vector4 absoluteMargins; // left, bottom, right, top, each 0/1.
        public Vector2 center;
        public Vector2 centerAbsolute;
        public RectTransform target;
        public string targetSourceNodeId;
        public bool targetUsesParentWhenNull;
        public Vector2 sourceOriginalSize;
        public bool hasSourceOriginalWidth, hasSourceOriginalHeight;
        public string[] sourceFieldPresence, unknownSourceFields;
    }

    [Serializable]
    public sealed class SlotReadback
    {
        public string sourceComponentId;
        public int componentOrder;
        public bool sourceEnabled;
        public bool nativeComponentPresent;
        public bool savedReferenceVerified;
        public LayoutSlot layoutValue;
        public WidgetSlot widgetValue;
    }

    public LayoutSlot[] layouts = Array.Empty<LayoutSlot>();
    public WidgetSlot widget;
    public string sourceNodeId;
    public bool sourceContractConfigured;
    internal static Func<RectTransform, Rect?> SceneWidgetBounds;
    internal static Action<RectTransform> SourcePositionChanged;

    RectTransform Rect => (RectTransform)transform;
    static void PlaceNode(RectTransform node, Vector3 position)
    {
        if (node.localPosition.Equals(position)) return;
        node.localPosition = position;
        SourcePositionChanged?.Invoke(node);
    }

    bool applying;
    bool widgetInitialized;
    Vector2 widgetViewport;

    void Start() { if (Application.isPlaying && enabled) ApplyRuntime(false); }
    void LateUpdate() { if (Application.isPlaying && enabled) ApplyRuntime(false); }

    public void Configure(string sourceNode, LayoutSlot[] layoutSlots, WidgetSlot widgetSlot)
    {
        sourceNodeId = sourceNode;
        layouts = layoutSlots ?? Array.Empty<LayoutSlot>();
        Array.Sort(layouts, (a, b) => a.componentOrder.CompareTo(b.componentOrder));
        widget = widgetSlot;
        sourceContractConfigured = true;
        enabled = HasEnabledConstraint();
    }

    bool HasEnabledConstraint()
    {
        foreach (var slot in layouts) if (slot != null && slot.sourceEnabled && IsSupported(slot)) return true;
        return widget != null && widget.sourceEnabled && IsSupported(widget);
    }

    static bool IsSupported(LayoutSlot s) => s.layoutType == 0 && s.resize == 0 ||
        s.layoutType >= 1 && s.layoutType <= 3 && s.resize >= 0 && s.resize <= 2;
    static bool IsSupported(WidgetSlot s) => s.alignFlags >= 0 && s.alignFlags <= 63 && s.alignMode >= 0 && s.alignMode <= 2;

    public void InvalidateWidget()
    {
        widgetInitialized = false;
        enabled = HasEnabledConstraint();
    }

    public void AlignWidgetNow()
    {
        var parent = transform.parent;
        if (parent) {
            var ancestors = parent.GetComponentsInParent<NativeStaticLayoutCompletion>(true);
            for (int i = ancestors.Length - 1; i >= 0; --i)
                if (ancestors[i].widget != null) ancestors[i].ApplyWidget(ancestors[i].widget);
        }
        if (widget != null) ApplyWidget(widget);
    }

    public void ApplyNow()
    {
        ApplyRuntime(true);
    }

    void ApplyRuntime(bool force)
    {
        if (!sourceContractConfigured || applying) return;
        applying = true;
        try
        {
            foreach (var slot in layouts)
            {
                if (slot == null || !slot.sourceEnabled || !IsSupported(slot)) continue;
                ApplyLayout(slot);
            }
            AlignPendingWidget(new Vector2(Screen.width, Screen.height), force);
        }
        finally { applying = false; }
    }

    void AlignPendingWidget(Vector2 viewport, bool force)
    {
        if (widget == null || !widget.sourceEnabled || !IsSupported(widget)) return;
        bool needsInitialization = !widgetInitialized || (widget.alignMode == 1 && viewport != widgetViewport);
        if (!force && !needsInitialization && widget.alignMode != 2) return;
        // Unity does not guarantee Start or LateUpdate order for different instances.
        if (needsInitialization && transform.parent &&
            transform.parent.TryGetComponent<NativeStaticLayoutCompletion>(out var parent))
            parent.AlignPendingWidget(viewport, false);
        ApplyWidget(widget);
        widgetInitialized = true;
        widgetViewport = viewport;
    }

    void ApplyLayout(LayoutSlot slot)
    {
        if (slot.layoutType == 0 && slot.resize == 0) return;
        var owner = Rect;
        var children = new List<RectTransform>();
        foreach (Transform child in transform)
        {
            var rect = child as RectTransform;
            if (rect != null && child.gameObject.activeInHierarchy && !IsIgnoredLayoutChild(rect)) children.Add(rect);
        }
        if (children.Count == 0) return;
        if (slot.layoutType == 3) {
            ApplyGrid(owner, slot, children);
            return;
        }
        int axis = slot.layoutType == 1 ? 0 : 1;
        bool horizontal = axis == 0;
        float before = horizontal ? slot.padding.x : slot.padding.y;
        float after = horizontal ? slot.padding.z : slot.padding.w;
        float gap = slot.spacingXY[axis];
        float length = owner.rect.size[axis];
        if (slot.resize == 1)
        {
            length = before + after + gap * (children.Count - 1);
            foreach (var child in children)
                length += child.rect.size[axis] * (slot.affectedByScale ? Mathf.Abs(child.localScale[axis]) : 1f);
            owner.SetSizeWithCurrentAnchors((RectTransform.Axis)axis, length);
        }
        if (slot.resize == 2)
        {
            float available = length - before - after - gap * (children.Count - 1);
            foreach (var child in children)
            {
                float scale = slot.affectedByScale ? Mathf.Abs(child.localScale[axis]) : 1f;
                if (scale == 0) continue;
                child.SetSizeWithCurrentAnchors((RectTransform.Axis)axis, available / children.Count / scale);
            }
        }
        bool reverse = horizontal ? slot.horizontalDirection == 1 : slot.verticalDirection == 1;
        float sign = reverse ? -1f : 1f;
        float ownerAnchor = owner.pivot[axis];
        float cursor = (reverse ? (1f - ownerAnchor) * length : -ownerAnchor * length) + sign * ((reverse ? after : before) - gap);
        foreach (var child in children)
        {
            float factor = slot.affectedByScale ? Mathf.Abs(child.localScale[axis]) : 1f;
            float extent = child.rect.size[axis] * factor;
            float anchor = child.pivot[axis];
            if (reverse) anchor = 1f - anchor;
            var p = child.localPosition;
            cursor += sign * anchor * extent + sign * gap;
            p[axis] = cursor;
            PlaceNode(child, p);
            cursor += sign * (1f - anchor) * extent;
        }
    }

    readonly struct GridAxis
    {
        internal readonly int Index, Sign;
        internal readonly float Near, Far, Spacing;

        internal GridAxis(LayoutSlot slot, int index)
        {
            Index = index;
            bool reverse = (index == 0 ? slot.horizontalDirection : slot.verticalDirection) == 1;
            Sign = reverse ? -1 : 1;
            Near = slot.padding[index + (reverse ? 2 : 0)];
            Far = slot.padding[index + (reverse ? 0 : 2)];
            Spacing = slot.spacingXY[index];
        }

        internal float Origin(Vector2 size, Vector2 pivot) => ((Sign < 0 ? 1 : 0) - pivot[Index]) * size[Index];
        internal float End(Vector2 size, Vector2 pivot) => Origin(size, pivot) + Sign * size[Index];
    }

    static void ApplyGrid(RectTransform owner, LayoutSlot slot, List<RectTransform> children)
    {
        var main = new GridAxis(slot, slot.startAxis == 1 ? 1 : 0);
        var cross = new GridAxis(slot, 1 - main.Index);
        if (slot.resize == 2) {
            foreach (var child in children) {
                for (int axis = 0; axis < 2; ++axis) {
                    float scale = slot.affectedByScale ? Mathf.Abs(child.localScale[axis]) : 1f;
                    if (scale != 0)
                        child.SetSizeWithCurrentAnchors((RectTransform.Axis)axis, slot.cellSize[axis] / scale);
                }
            }
        }

        var size = owner.rect.size;
        var pivot = owner.pivot;
        var layout = slot.Creator38Grid ? (GridPass)Grid38 : Grid24;
        if (slot.resize == 1) {
            size[cross.Index] = layout(children, slot, main, cross, size, pivot, false);
            if (size[cross.Index] != owner.rect.size[cross.Index])
                ResizeGridContainer(owner, cross, size[cross.Index]);
        }
        layout(children, slot, main, cross, size, pivot, true);
    }

    static void ResizeGridContainer(RectTransform owner, GridAxis axis, float length)
    {
        // Cocos changes the container dimensions without moving unplaced child nodes.
        var positions = new List<(RectTransform child, Vector3 position)>();
        foreach (Transform child in owner)
            if (child is RectTransform rect && !IsIgnoredLayoutChild(rect))
                positions.Add((rect, rect.localPosition));
        owner.SetSizeWithCurrentAnchors((RectTransform.Axis)axis.Index, length);
        foreach (var entry in positions) entry.child.localPosition = entry.position;
    }

    delegate float GridPass(List<RectTransform> children, LayoutSlot slot, GridAxis main, GridAxis cross,
        Vector2 size, Vector2 pivot, bool place);

    static Vector2 GridSize(RectTransform child, LayoutSlot slot)
    {
        var size = child.rect.size;
        return slot.affectedByScale
            ? Vector2.Scale(size, new Vector2(Mathf.Abs(child.localScale.x), Mathf.Abs(child.localScale.y)))
            : size;
    }

    static void PlaceGridChild(RectTransform child, GridAxis main, GridAxis cross, float along, float across)
    {
        var position = child.localPosition;
        position[main.Index] = along;
        position[cross.Index] = across;
        PlaceNode(child, position);
    }

    // Creator 24 derives the container size from the furthest positioned edge in a dry pass.
    static float Grid24(List<RectTransform> children, LayoutSlot slot, GridAxis main, GridAxis cross,
        Vector2 size, Vector2 pivot, bool place)
    {
        float start = main.Origin(size, pivot) + main.Sign * main.Near;
        float limit = main.End(size, pivot);
        float crossOrigin = cross.Origin(size, pivot);
        float cursor = start - main.Sign * main.Spacing;
        float largest = 0, second = 0, largestAnchor = 0, lineOffset = 0, furthest = 0;
        int line = 0;
        foreach (var child in children) {
            var extent = GridSize(child, slot);
            float along = extent[main.Index], across = extent[cross.Index];
            float crossAnchor = child.pivot[cross.Index];
            largest = Mathf.Max(largest, second);
            if (across >= largest) {
                second = largest;
                largest = across;
                largestAnchor = crossAnchor;
            }

            float anchor = main.Sign < 0 ? 1 - child.pivot[main.Index] : child.pivot[main.Index];
            cursor += main.Sign * (anchor * along + main.Spacing);
            float trailing = main.Sign * (1 - anchor) * along;
            if (main.Sign * (cursor + trailing + main.Sign * main.Far - limit) > 0) {
                if (across >= largest) {
                    lineOffset += second == 0 ? largest : second;
                    second = largest;
                } else {
                    lineOffset += largest;
                    second = across;
                    largest = 0;
                }
                cursor = start + main.Sign * anchor * along;
                ++line;
            }

            float crossPosition = crossOrigin + cross.Sign * (lineOffset + crossAnchor * across +
                cross.Near + line * cross.Spacing);
            if (place && along + main.Near + main.Far <= size[main.Index])
                PlaceGridChild(child, main, cross, cursor, crossPosition);
            if (furthest == 0) furthest = -cross.Sign * size[cross.Index];
            float edge = crossPosition + cross.Sign * ((largest == 0 ? across : largest) * largestAnchor + cross.Far);
            furthest = cross.Sign > 0 ? Mathf.Max(furthest, edge) : Mathf.Min(furthest, edge);
            cursor += trailing;
        }
        return Mathf.Abs(crossOrigin - furthest);
    }

    // Creator 38 accumulates track dimensions and also supports fixed row or column counts.
    static float Grid38(List<RectTransform> children, LayoutSlot slot, GridAxis main, GridAxis cross,
        Vector2 size, Vector2 pivot, bool place)
    {
        float start = main.Origin(size, pivot) + main.Sign * main.Near;
        float limit = Mathf.Abs(main.End(size, pivot));
        float crossOrigin = cross.Origin(size, pivot);
        float cursor = start - main.Sign * main.Spacing;
        float largest = 0, lineSize = 0, largestCompleted = 0, lineOffset = 0;
        bool wrap = false;
        int itemsPerLine = 0;
        if (slot.Constraint != 0 && slot.ConstraintNum > 0)
            itemsPerLine = slot.Constraint == main.Index + 1
                ? Mathf.CeilToInt((float)children.Count / slot.ConstraintNum)
                : slot.ConstraintNum;
        for (int index = 0; index < children.Count; ++index) {
            var child = children[index];
            var extent = GridSize(child, slot);
            float along = extent[main.Index], across = extent[cross.Index];
            if (across > largest) {
                largestCompleted = Mathf.Max(largest, largestCompleted);
                lineSize = largest == 0 ? across : largest;
                largest = across;
            }

            float anchor = main.Sign < 0 ? 1 - child.pivot[main.Index] : child.pivot[main.Index];
            cursor += main.Sign * (anchor * along + main.Spacing);
            float trailing = main.Sign * (1 - anchor) * along;
            if (itemsPerLine > 0) {
                wrap = index > 0 && index % itemsPerLine == 0;
                if (wrap && largest > (main.Index == 0 ? across : along)) lineSize = largest;
            } else if (along > size[main.Index] - main.Near - main.Far) {
                if (cursor > start + main.Sign * anchor * along) wrap = true;
            } else {
                wrap = Mathf.Abs(cursor + trailing + main.Sign * main.Far) > limit;
            }
            if (wrap) {
                cursor = start + main.Sign * anchor * along;
                if (across != largest) lineSize = largest;
                lineOffset += lineSize + cross.Spacing;
                lineSize = largest = across;
            }

            float crossPosition = crossOrigin + cross.Sign *
                (lineOffset + (1 - child.pivot[cross.Index]) * across + cross.Near);
            if (place) PlaceGridChild(child, main, cross, cursor, crossPosition);
            cursor += trailing;
        }
        return Mathf.Max(largestCompleted, lineOffset + Mathf.Max(lineSize, largest)) + cross.Near + cross.Far;
    }

    public static bool IsIgnoredLayoutChild(Component child)
    {
        if (child == null) return false;
        var ignorers=child.GetComponents(typeof(ILayoutIgnorer));
        if(ignorers.Length==0)return false;
        foreach(var component in ignorers)if(!((ILayoutIgnorer)component).ignoreLayout)return false;
        return true;
    }

    void ApplyWidget(WidgetSlot s)
    {
        RectTransform target = s.target != null ? s.target : s.targetUsesParentWhenNull ? transform.parent as RectTransform : null;
        if (target == null) return;
        var owner = Rect;
        var ownerParent = owner.parent as RectTransform;
        var sceneBounds = SceneWidgetBounds?.Invoke(target);
        var targetRect = sceneBounds ?? target.rect;
        var position = owner.localPosition;
        for (int axis = 0; axis < 2; axis++)
        {
            int lowBit = axis == 0 ? 8 : 4, highBit = axis == 0 ? 32 : 1, centerBit = axis == 0 ? 16 : 2;
            if ((s.alignFlags & (lowBit | highBit | centerBit)) == 0) continue;
            float sourceTargetLength = targetRect.size[axis];
            float targetLength = sourceTargetLength;
            int lowIndex = axis == 0 ? 0 : 1, highIndex = axis == 0 ? 2 : 3;
            float lowMargin = s.margins[lowIndex] * (s.absoluteMargins[lowIndex] != 0 ? 1f : targetLength);
            float highMargin = s.margins[highIndex] * (s.absoluteMargins[highIndex] != 0 ? 1f : targetLength);
            float low = targetRect.min[axis] + lowMargin;
            float high = targetRect.max[axis] - highMargin;
            float targetMiddle = targetRect.center[axis];
            if (ownerParent != null && target != ownerParent)
            {
                low = ConvertTargetAxis(target, ownerParent, axis, low);
                high = ConvertTargetAxis(target, ownerParent, axis, high);
                targetMiddle = ConvertTargetAxis(target, ownerParent, axis, targetMiddle);
                float targetEnd = ConvertTargetAxis(target, ownerParent, axis, targetLength);
                targetLength = Mathf.Abs(targetEnd - ConvertTargetAxis(target, ownerParent, axis, 0));
            }
            float scale = owner.localScale[axis];
            float anchor = owner.pivot[axis];
            if (scale < 0) { anchor = 1f - anchor; scale = -scale; }
            bool stretch = (s.alignFlags & lowBit) != 0 && (s.alignFlags & highBit) != 0;
            bool centered = (s.alignFlags & centerBit) != 0;
            if (stretch)
            {
                float extent = high - low;
                if (scale != 0) owner.SetSizeWithCurrentAnchors((RectTransform.Axis)axis, extent / scale);
                position[axis] = low + anchor * extent;
            }
            else
            {
                float extent = owner.rect.size[axis] * scale;
                if (centered)
                {
                    int offsetIndex = axis;
                    float offset = s.center[offsetIndex] * (s.centerAbsolute[offsetIndex] != 0 ? 1f : sourceTargetLength);
                    if (ownerParent != null && target != ownerParent)
                        offset = ConvertTargetAxis(target,ownerParent,axis,offset)-ConvertTargetAxis(target,ownerParent,axis,0);
                    position[axis] = targetMiddle + (anchor - 0.5f) * extent + offset;
                }
                else if ((s.alignFlags & lowBit) != 0) position[axis] = low + anchor * extent;
                else position[axis] = high + (anchor - 1f) * extent;
            }
        }
        PlaceNode(owner, position);
    }

    static float ConvertTargetAxis(RectTransform target, RectTransform localParent, int axis, float value)
    {
        // Creator's WidgetManager converts only XY translation and scale.
        // A valid 2D node can have scale.z == 0, so a 3D matrix inverse is not
        // an equivalent operation here (and may be singular).
        var chain = new System.Collections.Generic.List<RectTransform>();
        for (var cursor = localParent; cursor != target; cursor = cursor.parent as RectTransform)
        {
            if (cursor == null) throw new InvalidOperationException("STATIC_WIDGET_TARGET_NOT_ANCESTOR");
            chain.Add(cursor);
        }
        for (int index = chain.Count - 1; index >= 0; index--)
        {
            var node = chain[index];
            var scale = node.localScale[axis];
            if (scale == 0) throw new InvalidOperationException("STATIC_WIDGET_ZERO_ANCESTOR_XY_SCALE_UNSUPPORTED");
            value = (value - node.localPosition[axis]) / scale;
        }
        return value;
    }

    public SlotReadback[] Readback()
    {
        var result = new System.Collections.Generic.List<SlotReadback>();
        foreach (var s in layouts)
            result.Add(new SlotReadback { sourceComponentId=s.sourceComponentId, componentOrder=s.componentOrder,
                sourceEnabled=s.sourceEnabled, nativeComponentPresent=true, savedReferenceVerified=true,
                layoutValue=s });
        if (widget != null)
            result.Add(new SlotReadback { sourceComponentId=widget.sourceComponentId, componentOrder=widget.componentOrder,
                sourceEnabled=widget.sourceEnabled, nativeComponentPresent=true, savedReferenceVerified=true,
                widgetValue=widget });
        return result.ToArray();
    }
}
