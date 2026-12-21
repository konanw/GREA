using System.Collections.Generic;
using Ferry.Battle;
using UnityEngine;

namespace Ferry.Presentation
{
    // How blows look where they land. The rules decide a blow at once, but a light or an arrow needs a moment to get there: what the blow does is shown when
    // it arrives. Only the picture waits, never the rules.
    public sealed partial class RiverView
    {
        enum Blow { None, Lamp, Light, Pillar }

        struct Later { public Happening What; public float Left; public Blow By; }

        static readonly Color Gold = new Color(1f, .62f, .16f), Cream = new Color(1f, .93f, .7f), Foam = new Color(.78f, .97f, 1f), MistBlue = new Color(.62f, .78f, 1f);

        readonly List<Later> later = new List<Later>();
        readonly Dictionary<int, KeyValuePair<float, Blow>> landing = new Dictionary<int, KeyValuePair<float, Blow>>();   // Of this step: when the last shot at a mist arrives.
        float all, held, jolt; Blow allBy;     // all: when a skill that strikes everybody arrives.

        void BeginEffects()
        {
            var canvas = GetComponentInParent<Canvas>().rootCanvas; canvas.additionalShaderChannels |= AdditionalCanvasShaderChannels.TexCoord1;
            ground.Begin(app.Content); air.Begin(app.Content);
            later.Clear(); landing.Clear(); held = jolt = 0;
            BeginCrew(); BeginBoss();
        }

        void StepEffects() { landing.Clear(); all = 0; allBy = Blow.None; }

        void Arrives(int target, float wait, Blow by) => landing[target] = new KeyValuePair<float, Blow>(wait, by);

        // Whether the picture of a happening waits for the blow that causes it.
        bool Waits(Happening one)
        {
            if (one.Kind != Sight.Hit && one.Kind != Sight.Critical && one.Kind != Sight.Parry && one.Kind != Sight.Fall && one.Kind != Sight.Knock && one.Kind != Sight.Mark) return false;
            float wait = all; var by = allBy;
            if (landing.TryGetValue(one.Target, out var own)) { wait = own.Key; by = own.Value; }
            if (wait <= 0) { if (by == Blow.None) return false; Show(one, by); return true; }
            if (one.Kind == Sight.Fall && View(one.Target) is MistView falling) falling.Falling = true;
            later.Add(new Later { What = one, Left = wait, By = by });
            return true;
        }

        // True while a heavy blow holds the picture.
        public bool Hold(float seconds) { if (held <= 0) return false; held -= seconds; return true; }

        // quick: effects never stand still; rules: how far the battle went.
        void Effects(float quick, float rules)
        {
            for (int i = 0; i < later.Count; i++)
            {
                var one = later[i]; one.Left -= quick; later[i] = one;
                if (one.Left > 0) continue;
                later.RemoveAt(i--);
                if (one.What.Kind == Sight.Fall && View(one.What.Target) is MistView falling) falling.Falling = false;
                Show(one.What, one.By);
            }
            jolt = Mathf.MoveTowards(jolt, 0, quick * 2.4f);
            CrewFrame(quick, rules); BossFrame(quick, rules);
            ground.Advance(quick); air.Advance(quick);
        }

        static Vector2 Way(float degrees) => new Vector2(Mathf.Cos(degrees * Mathf.Deg2Rad), Mathf.Sin(degrees * Mathf.Deg2Rad));

        // Glowing bits that fly off and sink. toward: degrees, 90 is up.
        void Chips(Vector2 at, Color color, int count, float speed, float size, float toward, float spread, float sink = 900)
        {
            for (int i = 0; i < count; i++)
            {
                ref var one = ref air.Add(Fx.Ray, at, Random.Range(.22f, .42f), 0, 0, color);
                one.SizeFrom = new Vector2(size * .55f, size); one.SizeTo = new Vector2(size * .1f, size * .3f);
                one.Speed = Way(toward + Random.Range(-spread, spread)) * speed * Random.Range(.45f, 1.1f); one.Pull = new Vector2(0, -sink); one.Drag = 2.5f; one.Along = true; one.FadeIn = 0;
            }
        }

        static Fx AnyPuff => Fx.Puff1 + Random.Range(0, 4);

        // Mist that is torn loose.
        void Torn(Vector2 at, int count, float far, float size, Color color, float up = 60)
        {
            for (int i = 0; i < count; i++)
            {
                ref var one = ref air.Add(i % 2 == 0 ? Fx.Shreds : AnyPuff, at + Random.insideUnitCircle * size * .2f, Random.Range(.4f, .7f), size * .5f, size * Random.Range(.9f, 1.3f), color);
                one.Speed = Random.insideUnitCircle.normalized * far * Random.Range(1.2f, 2.4f) + new Vector2(0, up); one.Drag = 3; one.Cover = .8f; one.Angle = Random.Range(0, 360); one.Spin = Random.Range(-90, 90); one.FadeOut = .8f;
            }
        }

        void Struck(Happening one, Vector2 at, Blow by)
        {
            bool critical = one.Kind == Sight.Critical; var view = View(one.Target); float size = view ? Mathf.Min(170, view.Size) : 100;
            if (view) view.Hit(critical, by == Blow.Pillar ? 26 : critical ? 14 : by == Blow.None ? 4 : 8);
            at.y -= size * .1f;
            switch (by)
            {
                case Blow.Pillar:
                    air.Add(Fx.Burst, at, .26f, size * .7f, size * 1.7f, new Color(1, .85f, .5f, .7f)).Angle = Random.Range(0, 90);
                    air.Add(Fx.Flash, at, .22f, size * .4f, size * 1.15f, new Color(1, .6f, .2f, .6f)).Angle = Random.Range(0, 360);
                    air.Add(Fx.Shock, at, .4f, size * .6f, size * 1.9f, new Color(1, .55f, .15f, .8f)).Angle = Random.Range(0, 360);
                    Chips(at, Amber, 5, 950, 56, 90, 80); Torn(at, 2, 130, size * .8f, MistBlue, 160);
                    break;
                case Blow.Light:
                    air.Add(Fx.Flash, at, .17f, size * .3f, size * .85f, new Color(1, .66f, .24f, .75f)).Angle = Random.Range(0, 360);
                    ref var fan = ref air.Add(Fx.Sparks, at, .28f, size * .5f, size * 1.35f, new Color(1, .7f, .25f, .85f)); fan.Pivot = new Vector2(.5f, .08f); fan.Angle = Random.Range(-18, 18);
                    Chips(at, Amber, 4, 620, 40, 90, 70); Torn(at, 1, 70, size * .7f, MistBlue);
                    break;
                case Blow.Lamp: air.Add(Fx.Flash, at, .13f, size * .22f, size * .5f, new Color(1, .62f, .2f, .7f)).Angle = Random.Range(0, 360); Chips(at, Amber, 2, 420, 28, 90, 80); break;
                default: Chips(at, Pale, 2, 420, 28, 90, 90); break;
            }
            if (!critical) return;
            air.Add(Fx.Burst, at, .2f, size * .6f, size * 1.5f, new Color(1, .85f, .5f, .8f)).Angle = Random.Range(0, 90);
            ref var cut = ref air.Add(Fx.Slash, at, .24f, size * .9f, size * 1.7f, Amber); cut.Angle = Random.Range(-70, 70); cut.FadeIn = 0;
            Chips(at, Amber, 4, 800, 48, 90, 180);
        }

        // A mist is gone: it comes apart into shreds and lets its light go.
        void ComeApart(int target, Vector2 at, bool boss)
        {
            var view = View(target); float size = view ? view.Size : 110;
            ref var hoop = ref ground.Add(Fx.MistRing, at - new Vector2(0, size * .3f), boss ? 1.1f : .55f, size * .5f, size * (boss ? 3.4f : 1.9f), MistBlue); hoop.SizeFrom.y *= .5f; hoop.SizeTo.y *= .5f; hoop.Cover = .7f;
            Torn(at, boss ? 16 : 4, boss ? 260 : 80, size * (boss ? .8f : .85f), new Color(.75f, .88f, 1f, .8f), boss ? 120 : 90);
            air.Add(Fx.Glow, at, .35f, size * .8f, size * 1.6f, new Color(.4f, .7f, 1f, .45f));
        }

        // The mist reached the ferry.
        void Bite(float x, int amount)
        {
            shake = Mathf.Max(shake, .8f); jolt = Mathf.Max(jolt, .6f);
            var at = new Vector2(x, BoatHeight + 40);
            air.Add(Fx.Flash, at, .22f, 90, 240, new Color(1, .4f, .3f, .7f)).Angle = Random.Range(0, 360);
            ref var crown = ref air.Add(Fx.CrownTall, at - new Vector2(0, 30), .45f, 130, 250, Foam); crown.Cover = 1; crown.Pivot = new Vector2(.5f, .1f);
            ground.Add(Fx.Foam, at - new Vector2(0, 60), .7f, 120, 330, Foam).Cover = .9f;
            Splinters(at, 5);
            Word(at + new Vector2(0, 70), "-" + amount, Coral); app.Sounds.Play("bite");
        }

        void Splinters(Vector2 at, int count)
        {
            for (int i = 0; i < count; i++)
            {
                ref var one = ref air.Add(Fx.Splinter, at, Random.Range(.5f, .8f), 44, 30, Color.white);
                one.Speed = Way(90 + Random.Range(-70, 70)) * Random.Range(320, 620); one.Pull = new Vector2(0, -1500); one.Spin = Random.Range(-700, 700); one.Angle = Random.Range(0, 360); one.Cover = 1; one.FadeOut = .25f; one.FadeIn = 0;
            }
        }
    }
}
