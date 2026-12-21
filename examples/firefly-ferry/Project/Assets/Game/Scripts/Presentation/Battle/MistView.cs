using Ferry.Battle;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // One mist on the river. RiverView places it; it only knows how to look.
    public sealed class MistView : MonoBehaviour
    {
        public Image picture, shade, aura; public UiBar bar; public RectTransform look; public MistSkin skin;
        static readonly Color Slowed = new Color(.62f, .86f, 1f), Marked = new Color(.86f, .7f, 1f), Burning = new Color(1f, .87f, .74f);
        const float Leaving = .42f;
        float flash, born, phase, left, shove;
        public MistUnit Unit { get; private set; }
        public bool Falling { get; set; }        // Its end is on the way: it stays until the blow that ends it is seen.
        public float Swell { get; set; }         // A boss takes breath (up to 1) and strikes (below 0).
        public bool Gone => left >= Leaving;
        public int Id { get; private set; }
        public float Size { get; private set; }

        public void Set(App app, MistUnit unit)
        {
            Unit = unit; Id = unit.Id; phase = unit.Id * 1.7f; born = flash = left = shove = Swell = 0; Falling = false; skin.Set(0, 0);
            Size = 112f * unit.Record.Size / 100 * (unit.Elite ? 1.45f : 1);
            picture.sprite = app.Content.Picture("Mists/" + (unit.IsBoss ? "boss-" : "") + unit.Record.Id);
            picture.preserveAspect = true; look.sizeDelta = Vector2.one * Size;
            shade.rectTransform.sizeDelta = new Vector2(Size * .9f, Size * .3f); shade.rectTransform.anchoredPosition = new Vector2(0, -Size * .46f);
            aura.gameObject.SetActive(unit.Elite || unit.IsBoss); aura.rectTransform.sizeDelta = Vector2.one * Size * 1.7f;
            aura.color = unit.IsBoss ? new Color(.75f, .5f, 1f, .55f) : new Color(1f, .7f, .25f, .6f);
            var barRect = (RectTransform)bar.transform; barRect.sizeDelta = new Vector2(Mathf.Clamp(Size * .75f, 56, 130), 10); barRect.anchoredPosition = new Vector2(0, Size * .56f);
            bar.gameObject.SetActive(false);
            gameObject.SetActive(true);
        }

        public void Hit(bool critical, float push = 0) { flash = critical ? 1.5f : 1; shove = Mathf.Max(shove, push); }

        public void Push(float far) => shove = Mathf.Max(shove, far);

        public void Show(Vector2 place, float seconds, float time)
        {
            var unit = Unit;
            born = Mathf.Min(1, born + seconds * 3); flash = Mathf.MoveTowards(flash, 0, seconds * 11); shove = Mathf.MoveTowards(shove, 0, seconds * 90);
            if (!unit.Alive && !Falling) left += seconds;
            float leaving = left / Leaving;
            ((RectTransform)transform).anchoredPosition = place;
            float bob = unit.StillLeft > 0 ? 0 : Mathf.Sin(time * 3.1f + phase);
            look.anchoredPosition = new Vector2(Mathf.Sin(time * 1.7f + phase) * 5, bob * Size * .045f + shove + leaving * Size * .22f);
            look.localScale = new Vector3(1 + flash * .14f + Mathf.Abs(Swell) * .1f + leaving * .18f, 1 - flash * .1f + bob * .02f + Swell * .14f + leaving * .1f, 1) * (.5f + .5f * Motion.Out(born));
            look.localRotation = Quaternion.Euler(0, 0, Mathf.Sin(time * 2.3f + phase) * 3.5f);
            var tint = unit.MarkLeft > 0 ? Marked : unit.BurnLeft > 0 ? Burning : unit.SlowLeft > 0 || unit.StillLeft > 0 ? Slowed : Color.white;
            tint.a = born;
            picture.color = tint; skin.Set(Mathf.Clamp01(flash * flash) * (unit.IsBoss ? .3f : .7f), leaving);
            shade.color = new Color(.02f, .06f, .12f, .35f * born * (1 - leaving));
            if (leaving > 0 && aura.gameObject.activeSelf) aura.gameObject.SetActive(false);
            bool hurt = unit.Health < unit.Full && unit.Alive && !unit.IsBoss;
            if (bar.gameObject.activeSelf != hurt) bar.gameObject.SetActive(hurt);
            if (hurt) bar.Set((float)unit.Health / unit.Full);
        }
    }
}
