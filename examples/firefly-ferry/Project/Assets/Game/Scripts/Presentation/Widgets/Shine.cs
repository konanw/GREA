using UnityEngine;

namespace Ferry.Presentation
{
    // Light over the windows: what is won, bought or raised is celebrated where it is shown.
    public sealed class Shine : MonoBehaviour
    {
        public FxLayer layer;
        static readonly Color Gold = new Color(1, .75f, .3f), Cream = new Color(1, .95f, .75f);
        float party;

        public void Begin(Services.IContent content) => layer.Begin(content);

        void Update()
        {
            float seconds = Mathf.Min(.05f, Time.unscaledDeltaTime);
            if (party > 0)
            {
                float before = party; party -= seconds;
                if ((int)(before / .24f) != (int)(party / .24f)) RiverView.Firework(layer, new Vector2(Random.Range(-300, 300), Random.Range(.55f, .95f) * layer.rectTransform.rect.height), Color.HSVToRGB(Random.value, .5f, 1), Random.Range(.8f, 1.2f));
            }
            layer.Advance(seconds);
        }

        // The middle of something in a window, in the places of the layer.
        Vector2 At(RectTransform target)
        {
            var rect = layer.rectTransform.rect; Vector2 at = layer.rectTransform.InverseTransformPoint(target.TransformPoint(target.rect.center));
            return at - new Vector2(rect.center.x, rect.yMin);
        }

        void Chips(Vector2 at, Color color, int count, float speed, float size)
        {
            for (int i = 0; i < count; i++)
            {
                ref var one = ref layer.Add(Fx.Ray, at, Random.Range(.4f, .8f), 0, 0, i % 3 == 0 ? Cream : color); one.SizeFrom = new Vector2(size * .4f, size); one.SizeTo = new Vector2(size * .1f, size * .3f); float way = Random.Range(0, Mathf.PI * 2);
                one.Speed = new Vector2(Mathf.Cos(way), Mathf.Sin(way)) * speed * Random.Range(.4f, 1.1f); one.Pull = new Vector2(0, -900); one.Drag = 2.5f; one.Along = true; one.FadeIn = 0;
            }
        }

        public void Party(float seconds) => party = seconds;

        // A star falls into its place.
        public void Star(RectTransform target)
        {
            var at = At(target); layer.Add(Fx.Burst, at, .4f, 120, 460, Cream); layer.Add(Fx.Shock, at, .5f, 90, 420, Gold); layer.Add(Fx.Glow, at, .5f, 160, 380, new Color(1, .7f, .25f, .6f)); Chips(at, Gold, 16, 900, 60);
        }

        // Something got stronger: light runs up through it. big: a star more.
        public void Raise(RectTransform target, Color color, bool big = false)
        {
            var at = At(target); float size = Mathf.Clamp(Mathf.Max(target.rect.width, target.rect.height), 120, 460) * (big ? 1.25f : 1); var foot = at - new Vector2(0, size * .5f);
            ref var seal = ref layer.Add(Fx.Seal, foot, .9f, size * .5f, size * 1.5f, color); seal.SizeFrom.y *= .4f; seal.SizeTo.y *= .4f;
            for (int i = 0; i < 2; i++) { ref var ray = ref layer.Add(Fx.Ray, foot, .7f, 0, 0, i == 0 ? new Color(color.r, color.g, color.b, .5f) : new Color(1, 1, .9f, .6f)); ray.Pivot = new Vector2(.5f, .08f); ray.SizeFrom = new Vector2(size * (i == 0 ? 1.6f : .7f), size * .6f); ray.SizeTo = new Vector2(size * (i == 0 ? 1f : .15f), size * 1.8f); ray.FadeIn = 0; }
            layer.Add(Fx.Shock, at, .5f, size * .4f, size * 1.7f, color); layer.Add(Fx.Burst, at, .35f, size * .5f, size * 1.4f, new Color(1, .95f, .8f, .8f));
            for (int i = 0; i < (big ? 26 : 14); i++) { ref var up = ref layer.Add(i % 3 == 0 ? Fx.Spark : Fx.Ray, foot + new Vector2(Random.Range(-.5f, .5f) * size, Random.Range(0, .3f) * size), Random.Range(.4f, .8f), 0, 0, i % 2 == 0 ? color : Cream, i * .015f); up.SizeFrom = i % 3 == 0 ? new Vector2(44, 44) : new Vector2(12, 90); up.SizeTo = up.SizeFrom * .4f; up.Speed = new Vector2(0, Random.Range(300, 800)); }
            if (big) RiverView.Firework(layer, at, color, size / 330);
        }

        // Goods: a flash, a ring and coins or pearls that jump out.
        public void Loot(RectTransform target, bool pearls = false, float size = 1)
        {
            var at = At(target); layer.Add(Fx.Burst, at, .4f, 140 * size, 620 * size, new Color(1, .85f, .5f, .9f)); layer.Add(Fx.Shock, at, .5f, 100 * size, 560 * size, Gold); ref var turn = ref layer.Add(Fx.Swirl, at, .7f, 120 * size, 480 * size, new Color(1, .7f, .3f, .7f)); turn.Spin = 300;
            Chips(at, Gold, 16, 1000 * size, 60);
            for (int i = 0; i < 16; i++) { ref var coin = ref layer.Add(pearls ? Fx.Pearl : Fx.Coin, at, Random.Range(.7f, 1.1f), 54, 40, Color.white, i * .012f); coin.Speed = new Vector2(Random.Range(-420, 420), Random.Range(500, 1050)) * size; coin.Pull = new Vector2(0, -2300); coin.Spin = Random.Range(-600, 600); coin.Cover = 1; coin.FadeIn = 0; coin.FadeOut = .2f; }
        }

        // A soft light behind something that arrives.
        public void Arrive(RectTransform target, Color color, float strength)
        {
            var at = At(target); layer.Add(Fx.Shock, at, .5f, 160, 380 + strength * 120, new Color(color.r, color.g, color.b, .5f + strength * .2f)); layer.Add(Fx.Glow, at, .45f, 240, 420 + strength * 120, new Color(color.r, color.g, color.b, .35f)); Chips(at, color, 3 + (int)(strength * 5), 600, 50);
        }
    }
}
