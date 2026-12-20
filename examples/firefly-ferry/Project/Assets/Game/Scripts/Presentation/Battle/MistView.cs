using Ferry.Battle;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // One mist on the river. RiverView places it; it only knows how to look.
    public sealed class MistView : MonoBehaviour
    {
        public Image picture, shade, aura; public UiBar bar; public RectTransform look;
        static readonly Color Slowed = new Color(.62f, .86f, 1f), Marked = new Color(.86f, .7f, 1f), Burning = new Color(1f, .87f, .74f);
        float flash, born, phase;
        public int Id { get; private set; }
        public float Size { get; private set; }

        public void Set(App app, MistUnit unit)
        {
            Id = unit.Id; phase = unit.Id * 1.7f; born = 0; flash = 0;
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

        public void Hit(bool critical) => flash = critical ? 1.4f : 1;

        public void Show(MistUnit unit, Vector2 place, float seconds, float time)
        {
            born = Mathf.Min(1, born + seconds * 3); flash = Mathf.MoveTowards(flash, 0, seconds * 7);
            ((RectTransform)transform).anchoredPosition = place;
            float bob = unit.StillLeft > 0 ? 0 : Mathf.Sin(time * 3.1f + phase);
            look.anchoredPosition = new Vector2(Mathf.Sin(time * 1.7f + phase) * 5, bob * Size * .045f);
            look.localScale = new Vector3(1 + flash * .12f, 1 - flash * .08f + bob * .02f, 1) * (.5f + .5f * Motion.Out(born));
            look.localRotation = Quaternion.Euler(0, 0, Mathf.Sin(time * 2.3f + phase) * 3.5f);
            var tint = unit.MarkLeft > 0 ? Marked : unit.BurnLeft > 0 ? Burning : unit.SlowLeft > 0 || unit.StillLeft > 0 ? Slowed : Color.white;
            tint = Color.Lerp(tint, new Color(1f, .55f, .4f), Mathf.Clamp01(flash) * .6f); tint.a = born;
            picture.color = tint;
            shade.color = new Color(.02f, .06f, .12f, .35f * born);
            bool hurt = unit.Health < unit.Full && !unit.IsBoss;
            if (bar.gameObject.activeSelf != hurt) bar.gameObject.SetActive(hurt);
            if (hurt) bar.Set((float)unit.Health / unit.Full);
        }
    }
}
