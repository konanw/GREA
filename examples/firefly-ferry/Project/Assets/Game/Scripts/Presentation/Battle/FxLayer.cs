using System;
using Ferry.Services;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The pictures in Content/Images/Fx, in the order of FxLayer.Names.
    public enum Fx
    {
        Arrow, Burst, Chevron, Column, Comet, Crack, CrownSmall, CrownTall, Curl, Dot, Drops, Eye, Firefly, Flame, Flash, Foam, Glow, Leaf, Lotus, MistRing, Net, Puff1, Puff2, Puff3, Puff4,
        Ray, Ring, Scrap, Seal, Shock, Shreds, Slash, Spark, Sparks, Splinter, Spray, Stone, Swirl, Vortex, Wave, Waves, Wisp, Coin, Pearl,
    }

    // One moving picture of an effect. Everything is in the canvas' units and in seconds.
    public struct Spark
    {
        public Fx Picture;
        public Vector2 At, Speed, Pull, SizeFrom, SizeTo;   // Pull: how the speed changes in a second.
        public float Drag, Angle, Spin, Age, Life;          // Age below 0: waits.
        public float FadeIn, FadeOut;                       // Shares of the life.
        public Color From, To;
        public float Cover;                                 // 0: light that brightens what is behind it; 1: covers it.
        public bool Along, Quick;                           // Along: points where it flies. Quick: grows fast at first.
        public Vector2 Pivot;                               // Of the picture, 0..1.

        public Spark Size(float from, float to) { SizeFrom = new Vector2(from, from); SizeTo = new Vector2(to, to); return this; }
    }

    // Draws up to Most pictures as one mesh with one material. No objects are made and nothing is allocated while a battle runs.
    public sealed class FxLayer : MaskableGraphic
    {
        public const int Most = 560;
        static readonly string[] Names =
        {
            "arrow", "burst", "chevron", "column", "comet", "crack", "crown-small", "crown-tall", "curl", "dot", "drops", "eye", "firefly", "flame", "flash", "foam", "glow", "leaf", "lotus", "mist-ring", "net", "puff-1", "puff-2", "puff-3", "puff-4",
            "ray", "ring", "scrap", "seal", "shock", "shreds", "slash", "spark", "sparks", "splinter", "spray", "stone", "swirl", "vortex", "wave", "waves", "wisp", "coin", "pearl",
        };

        struct Look { public Vector4 Uv; public Vector2 Shape; }   // Shape: width and height where the longer side is 1.
        readonly Spark[] sparks = new Spark[Most];
        Look[] looks; Texture sheet; int count;

        public int Count => count;
        public Spark this[int place] => sparks[place];
        public override Texture mainTexture => sheet ? sheet : base.mainTexture;

        public void Begin(IContent content)
        {
            count = 0; raycastTarget = false;
            if (looks == null)
            {
                looks = new Look[Names.Length];
                for (int i = 0; i < Names.Length; i++)
                {
                    var sprite = content.Picture("Fx/" + Names[i]); var size = sprite.rect.size;
                    looks[i] = new Look { Uv = UnityEngine.Sprites.DataUtility.GetOuterUV(sprite), Shape = size / Mathf.Max(size.x, size.y) };
                    sheet = sprite.texture;
                }
            }
            SetAllDirty();
        }

        // A spark that may still be changed until the next one is asked for. When there is no room it takes the place of the newest.
        public ref Spark Add(Fx picture, Vector2 at, float life, float sizeFrom, float sizeTo, Color color, float wait = 0)
        {
            int place = count < Most ? count++ : Most - 1;
            sparks[place] = new Spark
            {
                Picture = picture, At = at, Life = life, Age = -wait, SizeFrom = new Vector2(sizeFrom, sizeFrom), SizeTo = new Vector2(sizeTo, sizeTo), From = color, To = color,
                FadeIn = .08f, FadeOut = .6f, Quick = true, Cover = .4f, Pivot = new Vector2(.5f, .5f),
            };
            return ref sparks[place];
        }

        // The same, on its way to a place where it ends. bend: how far the way swings out to the side.
        public ref Spark Fly(Fx picture, Vector2 from, Vector2 to, float seconds, float bend, float sizeFrom, float sizeTo, Color color, float wait = 0)
        {
            var way = to - from; var side = new Vector2(-way.y, way.x).normalized * bend;
            ref var one = ref Add(picture, from, seconds, sizeFrom, sizeTo, color, wait);
            one.Speed = (way + side * 4) / seconds; one.Pull = side * (-8 / (seconds * seconds)); one.Along = true; one.Quick = false; one.FadeIn = .05f; one.FadeOut = .12f;
            return ref one;
        }

        // Too much is on the screen to add what is only pretty.
        public bool Crowded => count > Most * 6 / 10;

        public void Clear() { count = 0; SetVerticesDirty(); }

        public void Advance(float seconds)
        {
            if (count == 0) return;
            int kept = 0;
            for (int i = 0; i < count; i++)
            {
                ref var one = ref sparks[i];
                one.Age += seconds;
                if (one.Age >= one.Life) continue;
                if (one.Age > 0)
                {
                    one.At += one.Speed * seconds + one.Pull * (.5f * seconds * seconds);
                    one.Speed += one.Pull * seconds; one.Speed *= Mathf.Exp(-one.Drag * seconds); one.Angle += one.Spin * seconds;
                }
                if (kept != i) sparks[kept] = one;
                kept++;
            }
            count = kept;
            SetVerticesDirty();
        }

        protected override void OnPopulateMesh(VertexHelper mesh)
        {
            mesh.Clear();
            if (looks == null) return;
            var origin = rectTransform.rect.min; origin.x += rectTransform.rect.width / 2;   // Places count from the middle of the lower edge.
            var point = UIVertex.simpleVert; int first = 0;
            for (int i = 0; i < count; i++)
            {
                ref var one = ref sparks[i];
                if (one.Age < 0) continue;
                float t = one.Age / one.Life, strength = Mathf.Min(1, Mathf.Min(one.FadeIn > 0 ? t / one.FadeIn : 1, one.FadeOut > 0 ? (1 - t) / one.FadeOut : 1));
                var color = Color.LerpUnclamped(one.From, one.To, t); strength *= color.a;
                if (strength <= .004f) continue;
                ref var look = ref looks[(int)one.Picture];
                float grown = one.Quick ? 1 - (1 - t) * (1 - t) * (1 - t) : t;
                var size = Vector2.LerpUnclamped(one.SizeFrom, one.SizeTo, grown); size.x *= look.Shape.x; size.y *= look.Shape.y;
                float angle = (one.Along ? Mathf.Atan2(-one.Speed.x, one.Speed.y) * Mathf.Rad2Deg : 0) + one.Angle;
                float sin = Mathf.Sin(angle * Mathf.Deg2Rad), cos = Mathf.Cos(angle * Mathf.Deg2Rad);
                Vector2 right = new Vector2(cos, sin) * size.x, up = new Vector2(-sin, cos) * size.y, corner = origin + one.At - right * one.Pivot.x - up * one.Pivot.y;
                point.color = new Color(color.r * strength, color.g * strength, color.b * strength, strength * one.Cover);
                point.position = corner; point.uv0 = new Vector4(look.Uv.x, look.Uv.y); mesh.AddVert(point);
                point.position = corner + up; point.uv0 = new Vector4(look.Uv.x, look.Uv.w); mesh.AddVert(point);
                point.position = corner + up + right; point.uv0 = new Vector4(look.Uv.z, look.Uv.w); mesh.AddVert(point);
                point.position = corner + right; point.uv0 = new Vector4(look.Uv.z, look.Uv.y); mesh.AddVert(point);
                mesh.AddTriangle(first, first + 1, first + 2); mesh.AddTriangle(first + 2, first + 3, first); first += 4;
            }
        }
    }
}
