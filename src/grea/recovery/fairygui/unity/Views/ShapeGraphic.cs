using System;
using UnityEngine;
using UnityEngine.UI;

namespace Game.Presentation
{
    /// <summary>A filled and outlined rectangle with rounded corners, ellipse or polygon.</summary>
    [RequireComponent(typeof(CanvasRenderer))]
    public sealed class ShapeGraphic : MaskableGraphic
    {
        public enum Kind { Rectangle, Ellipse, Polygon, RegularPolygon }

        [SerializeField] Kind kind;
        [SerializeField] float lineWidth;
        [SerializeField] Color lineColor = Color.black;
        [SerializeField] Color fillColor = Color.white;
        [Tooltip("Radius of the top left, top right, bottom left and bottom right corner.")]
        [SerializeField] Vector4 corners;
        [Tooltip("Corners of a polygon from the top left, y pointing down.")]
        [SerializeField] Vector2[] points = Array.Empty<Vector2>();
        [SerializeField] int sides = 3;
        [SerializeField] float startAngle;
        [SerializeField] float[] distances = Array.Empty<float>();
        [Tooltip("The size the corners of the polygon were drawn for.")]
        [SerializeField] Vector2 drawnSize;

        public Color FillColor { get => fillColor; set { fillColor = value; SetVerticesDirty(); } }
        public Color LineColor { get => lineColor; set { lineColor = value; SetVerticesDirty(); } }

        protected override void OnPopulateMesh(VertexHelper mesh)
        {
            mesh.Clear();
            var rect = GetPixelAdjustedRect();
            if (rect.width <= 0 || rect.height <= 0) return;
            var outer = Outline(rect, 0);
            if (outer.Length < 3) return;
            var line = Mathf.Min(lineWidth, Mathf.Min(rect.width, rect.height) / 2);
            var inner = line > 0 ? Outline(rect, line) : outer;
            if (fillColor.a > 0)
            {
                if (kind == Kind.Polygon) Triangles(mesh, inner, fillColor * color);
                else
                {
                    var first = mesh.currentVertCount;
                    mesh.AddVert(rect.center, fillColor * color, Vector4.zero);
                    foreach (var point in inner) mesh.AddVert(point, fillColor * color, Vector4.zero);
                    for (var index = 0; index < inner.Length; index++) mesh.AddTriangle(first, first + 1 + index, first + 1 + (index + 1) % inner.Length);
                }
            }
            if (line <= 0 || lineColor.a <= 0) return;
            var start = mesh.currentVertCount;
            for (var index = 0; index < outer.Length; index++)
            {
                mesh.AddVert(outer[index], lineColor * color, Vector4.zero);
                mesh.AddVert(inner[index], lineColor * color, Vector4.zero);
            }
            for (var index = 0; index < outer.Length; index++)
            {
                int here = start + index * 2, next = start + (index + 1) % outer.Length * 2;
                mesh.AddTriangle(here, next, next + 1);
                mesh.AddTriangle(next + 1, here + 1, here);
            }
        }

        /// <summary>The border of the shape, moved inwards. The number of points does not depend on how far.</summary>
        Vector2[] Outline(Rect rect, float inset)
        {
            var radius = rect.size / 2;
            switch (kind)
            {
                case Kind.Ellipse:
                {
                    var count = Mathf.Clamp(Mathf.CeilToInt(Mathf.PI * (radius.x + radius.y) / 4), 40, 800);
                    var result = new Vector2[count];
                    for (var index = 0; index < count; index++)
                    {
                        var angle = index * 2 * Mathf.PI / count;
                        result[index] = rect.center + new Vector2(Mathf.Cos(angle) * (radius.x - inset), Mathf.Sin(angle) * (radius.y - inset));
                    }
                    return result;
                }
                case Kind.RegularPolygon:
                {
                    var result = new Vector2[Mathf.Max(3, sides)];
                    var length = Mathf.Min(radius.x, radius.y);
                    var center = new Vector2(rect.xMin + length, rect.yMax - length);
                    for (var index = 0; index < result.Length; index++)
                    {
                        var angle = -(startAngle + index * 360f / result.Length) * Mathf.Deg2Rad;
                        var reach = length * (index < distances.Length ? distances[index] : 1) - inset;
                        result[index] = center + new Vector2(Mathf.Cos(angle), Mathf.Sin(angle)) * reach;
                    }
                    return result;
                }
                case Kind.Polygon:
                {
                    var result = new Vector2[points.Length];
                    var scale = new Vector2(drawnSize.x > 0 ? rect.width / drawnSize.x : 1, drawnSize.y > 0 ? rect.height / drawnSize.y : 1);
                    for (var index = 0; index < points.Length; index++) result[index] = new Vector2(rect.xMin + points[index].x * scale.x, rect.yMax - points[index].y * scale.y);
                    return inset > 0 ? Inset(result, inset) : result;
                }
                default:
                {
                    var result = new System.Collections.Generic.List<Vector2>();
                    var largest = Mathf.Min(radius.x, radius.y);
                    // Counterclockwise from the right end of the top edge.
                    Corner(result, new Vector2(rect.xMax, rect.yMax), new Vector2(-1, -1), 0, Mathf.Min(corners.y, largest), inset);
                    Corner(result, new Vector2(rect.xMin, rect.yMax), new Vector2(1, -1), 90, Mathf.Min(corners.x, largest), inset);
                    Corner(result, new Vector2(rect.xMin, rect.yMin), new Vector2(1, 1), 180, Mathf.Min(corners.z, largest), inset);
                    Corner(result, new Vector2(rect.xMax, rect.yMin), new Vector2(-1, 1), 270, Mathf.Min(corners.w, largest), inset);
                    return result.ToArray();
                }
            }
        }

        static void Corner(System.Collections.Generic.List<Vector2> result, Vector2 corner, Vector2 inwards, float from, float radius, float inset)
        {
            if (radius <= 0)
            {
                result.Add(corner + inwards * inset);
                return;
            }
            var center = corner + inwards * radius;
            var steps = Mathf.Max(1, Mathf.CeilToInt(Mathf.PI * radius / 8)) + 1;
            for (var index = 0; index <= steps; index++)
            {
                var angle = (from + 90f * index / steps) * Mathf.Deg2Rad;
                result.Add(center + new Vector2(Mathf.Cos(angle), Mathf.Sin(angle)) * (radius - inset));
            }
        }

        static Vector2[] Inset(Vector2[] border, float distance)
        {
            var area = 0f;
            for (var index = 0; index < border.Length; index++)
            {
                Vector2 here = border[index], next = border[(index + 1) % border.Length];
                area += here.x * next.y - next.x * here.y;
            }
            var side = area > 0 ? 1 : -1;
            var result = new Vector2[border.Length];
            for (var index = 0; index < border.Length; index++)
            {
                var before = (border[index] - border[(index + border.Length - 1) % border.Length]).normalized;
                var after = (border[(index + 1) % border.Length] - border[index]).normalized;
                Vector2 first = new Vector2(-before.y, before.x) * side, second = new Vector2(-after.y, after.x) * side;
                result[index] = border[index] + (first + second) / Mathf.Max(0.2f, 1 + Vector2.Dot(first, second)) * distance;
            }
            return result;
        }

        static void Triangles(VertexHelper mesh, Vector2[] border, Color32 tint)
        {
            var start = mesh.currentVertCount;
            foreach (var point in border) mesh.AddVert(point, tint, Vector4.zero);
            var area = 0f;
            for (var index = 0; index < border.Length; index++) area += Cross(Vector2.zero, border[index], border[(index + 1) % border.Length]);
            var left = new System.Collections.Generic.List<int>();
            for (var index = 0; index < border.Length; index++) left.Add(area > 0 ? index : border.Length - 1 - index);
            for (var guard = border.Length * border.Length; left.Count > 2 && guard > 0; guard--)
            {
                var cut = false;
                for (var index = 0; index < left.Count && !cut; index++)
                {
                    int a = left[(index + left.Count - 1) % left.Count], b = left[index], c = left[(index + 1) % left.Count];
                    if (Cross(border[a], border[b], border[c]) <= 0) continue;
                    var free = true;
                    foreach (var other in left)
                        if (other != a && other != b && other != c && Cross(border[a], border[b], border[other]) >= 0 && Cross(border[b], border[c], border[other]) >= 0 && Cross(border[c], border[a], border[other]) >= 0)
                            free = false;
                    if (!free) continue;
                    mesh.AddTriangle(start + a, start + b, start + c);
                    left.RemoveAt(index);
                    cut = true;
                }
                if (!cut) break;
            }
        }

        static float Cross(Vector2 a, Vector2 b, Vector2 c) => (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
    }
}
