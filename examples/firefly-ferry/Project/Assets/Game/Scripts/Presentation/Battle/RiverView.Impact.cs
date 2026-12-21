using System.Collections.Generic;
using Ferry.Battle;
using UnityEngine;

namespace Ferry.Presentation
{
    // How blows look where they land. The rules decide a blow at once, but a light or an arrow needs a moment to get there: what the blow does is shown when
    // it arrives. Only the picture waits, never the rules.
    public sealed partial class RiverView
    {
        enum Blow { None, Lamp, Light, Pillar, Net, Arrow, Rain, Drum, Sting, Swarm, Eye }

        struct Later { public Happening What; public float Left; public Blow By; }

        static readonly Color Gold = new Color(1f, .62f, .16f), Cream = new Color(1f, .93f, .7f), Foam = new Color(.78f, .97f, 1f), MistBlue = new Color(.62f, .78f, 1f);

        readonly List<Later> later = new List<Later>();
        readonly Dictionary<int, KeyValuePair<float, Blow>> landing = new Dictionary<int, KeyValuePair<float, Blow>>();   // Of this step: when the last shot at a mist arrives.
        float all, held, jolt, punch; Blow allBy;     // all: when a skill that strikes everybody arrives.

        void BeginEffects()
        {
            var canvas = GetComponentInParent<Canvas>().rootCanvas; canvas.additionalShaderChannels |= AdditionalCanvasShaderChannels.TexCoord1;
            ground.Begin(app.Content); air.Begin(app.Content);
            later.Clear(); landing.Clear(); held = jolt = punch = 0;
            BeginCrew(); BeginBoss(); BeginMoments();
        }

        void StepEffects() { landing.Clear(); all = 0; allBy = Blow.None; rain = -1; }

        void Arrives(int target, float wait, Blow by) => landing[target] = new KeyValuePair<float, Blow>(wait, by);

        // Whether the picture of a happening waits for the blow that causes it.
        bool Waits(Happening one)
        {
            if (one.Kind != Sight.Hit && one.Kind != Sight.Critical && one.Kind != Sight.Parry && one.Kind != Sight.Fall && one.Kind != Sight.Knock && one.Kind != Sight.Mark) return false;
            float wait = all; var by = allBy;
            if (landing.TryGetValue(one.Target, out var own)) { wait = own.Key; by = own.Value; }
            // The end comes after every blow that is still on its way.
            if (one.Kind == Sight.Fall) foreach (var other in later) if (other.What.Target == one.Target) wait = Mathf.Max(wait, other.Left);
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
            jolt = Mathf.MoveTowards(jolt, 0, quick * 2.4f); punch = Mathf.MoveTowards(punch, 0, quick * 5);
            CrewFrame(quick, rules); BossFrame(quick, rules); MomentsFrame(quick);
            ground.Advance(quick); air.Advance(quick);
        }

        // ---- the whole picture ----

        // A blow the whole river feels: the picture jumps closer, lights up and stands still for a blink.
        void Slam(Color color, float strength, float hold = 0)
        {
            punch = Mathf.Max(punch, strength); shake = Mathf.Max(shake, strength * 1.2f); held = Mathf.Max(held, hold);
            ref var light = ref air.Add(Fx.Dot, new Vector2(0, 660), .2f, 3400, 3400, new Color(color.r, color.g, color.b, .2f * Mathf.Min(1.2f, strength))); light.Cover = .1f; light.FadeIn = 0; light.FadeOut = 1;
        }

        void Dark(float seconds, float strength, Color color)
        {
            ref var dark = ref ground.Add(Fx.Dot, new Vector2(0, 700), seconds, 3400, 3400, new Color(color.r, color.g, color.b, strength)); dark.Cover = 1; dark.FadeIn = .15f; dark.FadeOut = .5f;
        }

        // ---- pieces that many effects are made of ----

        static Vector2 Way(float degrees) => new Vector2(Mathf.Cos(degrees * Mathf.Deg2Rad), Mathf.Sin(degrees * Mathf.Deg2Rad));
        static Color Alpha(Color color, float alpha) => new Color(color.r, color.g, color.b, alpha);
        static Fx AnyPuff => Fx.Puff1 + Random.Range(0, 4);

        // Glowing bits that fly off and sink. toward: degrees, 90 is up.
        void Chips(Vector2 at, Color color, int count, float speed, float size, float toward, float spread, float sink = 900, float wait = 0)
        {
            if (air.Crowded) count = (count + 1) / 2;
            for (int i = 0; i < count; i++)
            {
                ref var one = ref air.Add(Fx.Ray, at, Random.Range(.25f, .5f), 0, 0, color, wait);
                one.SizeFrom = new Vector2(size * .55f, size); one.SizeTo = new Vector2(size * .1f, size * .3f);
                one.Speed = Way(toward + Random.Range(-spread, spread)) * speed * Random.Range(.45f, 1.1f); one.Pull = new Vector2(0, -sink); one.Drag = 2.5f; one.Along = true; one.FadeIn = 0;
            }
        }

        // Mist that is torn loose.
        void Torn(Vector2 at, int count, float far, float size, Color color, float up = 60)
        {
            if (air.Crowded) count = Mathf.Min(count, 1);
            for (int i = 0; i < count; i++)
            {
                ref var one = ref air.Add(i % 2 == 0 ? Fx.Shreds : AnyPuff, at + Random.insideUnitCircle * size * .2f, Random.Range(.4f, .7f), size * .5f, size * Random.Range(.9f, 1.3f), color);
                one.Speed = Random.insideUnitCircle.normalized * far * Random.Range(1.2f, 2.4f) + new Vector2(0, up); one.Drag = 3; one.Cover = .8f; one.Angle = Random.Range(0, 360); one.Spin = Random.Range(-90, 90); one.FadeOut = .8f;
            }
        }

        // A ring on the water, seen a little from the side.
        void Wave(Fx picture, Vector2 at, float seconds, float from, float to, Color color, float cover = .4f, float wait = 0, float spin = 0)
        {
            ref var one = ref ground.Add(picture, at, seconds, from, to, color, wait); one.Cover = cover; one.Angle = Random.Range(0, 360); one.Spin = spin;
        }

        // An upright shaft of light.
        void Shaft(Vector2 from, float far, Color color, float wide, float narrow, float life, float wait = 0)
        {
            ref var ray = ref air.Add(Fx.Ray, from, life, 0, 0, color, wait); ray.Pivot = new Vector2(.5f, .08f); ray.FadeIn = 0; ray.FadeOut = .6f;
            ray.SizeFrom = new Vector2(wide * 2, far * .55f); ray.SizeTo = new Vector2(narrow * 2, far * 1.3f);
        }

        void Water(Fx picture, Vector2 at, float seconds, float from, float to, float wait = 0)
        {
            ref var one = ref air.Add(picture, at, seconds, from, to, Foam, wait); one.Cover = 1; one.Pivot = new Vector2(.5f, .1f); one.FadeIn = 0;
        }

        void Embers(Vector2 at, Vector2 spread, int count, Color color, float up)
        {
            for (int i = 0; i < count; i++)
            {
                ref var ember = ref air.Add(i % 3 == 0 ? Fx.Spark : Fx.Glow, at + new Vector2(Random.Range(-spread.x, spread.x), Random.Range(-spread.y, spread.y)), Random.Range(.8f, 1.6f), Random.Range(26, 50), 8, color, Random.Range(0, .4f));
                ember.Speed = new Vector2(Random.Range(-60, 60), Random.Range(.3f, 1f) * up); ember.Pull = new Vector2(Random.Range(-60, 60), 40); ember.Drag = .8f; ember.Quick = false;
            }
        }

        void Splinters(Vector2 at, int count)
        {
            for (int i = 0; i < count; i++)
            {
                ref var one = ref air.Add(Fx.Splinter, at, Random.Range(.5f, .8f), 44, 30, Color.white);
                one.Speed = Way(90 + Random.Range(-70, 70)) * Random.Range(320, 620); one.Pull = new Vector2(0, -1500); one.Spin = Random.Range(-700, 700); one.Angle = Random.Range(0, 360); one.Cover = 1; one.FadeOut = .25f; one.FadeIn = 0;
            }
        }

        // ---- blows ----

        void Struck(Happening one, Vector2 at, Blow by)
        {
            bool critical = one.Kind == Sight.Critical; var view = View(one.Target); float size = view ? Mathf.Min(170, view.Size) : 100;
            if (view) view.Hit(critical, by == Blow.Pillar || by == Blow.Drum ? 26 : critical ? 14 : by == Blow.None ? 4 : 8);
            at.y -= size * .1f;
            void Flash(Color color, float from, float to, float life = .17f) => air.Add(Fx.Flash, at, life, size * from, size * to, color).Angle = Random.Range(0, 360);
            void Star(Color color, float from, float to, float life = .24f) => air.Add(Fx.Burst, at, life, size * from, size * to, color).Angle = Random.Range(0, 90);
            void Ring(Fx picture, Color color, float from, float to, float life = .4f) => air.Add(picture, at, life, size * from, size * to, color).Angle = Random.Range(0, 360);
            void Fan(Color color, float to, float angle = 0) { ref var fan = ref air.Add(Fx.Sparks, at, .3f, size * .5f, size * to, color); fan.Pivot = new Vector2(.5f, .08f); fan.Angle = angle + Random.Range(-18, 18); }
            bool full = air.Crowded;
            switch (by)
            {
                case Blow.Pillar: Star(new Color(1, .85f, .5f, .7f), .7f, 1.9f); Flash(new Color(1, .6f, .2f, .6f), .4f, 1.2f, .22f); Ring(Fx.Shock, new Color(1, .55f, .15f, .8f), .6f, 2.1f); Chips(at, Amber, 6, 1000, 60, 90, 80); if (!full) Torn(at, 2, 130, size * .8f, MistBlue, 160); break;
                case Blow.Light: Flash(new Color(1, .66f, .24f, .75f), .3f, .95f); Fan(new Color(1, .7f, .25f, .9f), 1.6f); Ring(Fx.Shock, new Color(1, .6f, .2f, .5f), .3f, 1.3f, .28f); Chips(at, Amber, 4, 680, 44, 90, 70); if (!full) Torn(at, 1, 70, size * .7f, MistBlue); break;
                case Blow.Lamp: Flash(new Color(1, .62f, .2f, .7f), .25f, .6f, .13f); Chips(at, Amber, 3, 480, 32, 90, 80); break;
                case Blow.Net:
                    ref var net = ref air.Add(Fx.Net, at, .55f, size * 1.9f, size * 1.15f, Color.white); net.Cover = 1; net.FadeIn = 0; net.FadeOut = .5f; net.Angle = Random.Range(0, 360); net.Spin = 60;
                    Water(Fx.CrownSmall, at - new Vector2(0, size * .4f), .4f, size * .8f, size * 1.7f); Ring(Fx.Foam, new Color(.45f, .9f, 1, .7f), .5f, 1.7f); Chips(at, Tide, 3, 480, 34, 90, 80); break;
                case Blow.Arrow: Star(Alpha(Gale, .9f), .35f, 1.25f, .2f); Flash(Alpha(Gale, .6f), .2f, .6f, .13f); Chips(at, Gale, 5, 760, 46, 90, 50); break;
                case Blow.Rain: Star(Alpha(Gale, .9f), .4f, 1.5f, .22f); Ring(Fx.Shock, Alpha(Gale, .6f), .3f, 1.5f, .3f); if (!full) Water(Fx.CrownSmall, at - new Vector2(0, size * .4f), .36f, size * .6f, size * 1.4f); Chips(at, Gale, 4, 820, 50, 90, 80); break;
                case Blow.Drum: Flash(new Color(1, .5f, .25f, .45f), .3f, .9f, .16f); Ring(Fx.Shock, Alpha(Beat, .9f), .4f, 1.9f, .36f); Fan(Alpha(Beat, .9f), 1.5f); Chips(at, Beat, 4, 760, 46, 90, 60); if (!full) Torn(at, 1, 140, size * .8f, MistBlue, 180); break;
                case Blow.Sting: Star(Alpha(Fire, .85f), .3f, .95f, .18f); air.Add(Fx.Glow, at, .25f, size * .4f, size * 1.1f, Alpha(Fire, .5f)); Chips(at, Fire, 3, 520, 32, 90, 120); break;
                case Blow.Swarm: Star(Alpha(Fire, .8f), .5f, 1.5f); Flash(new Color(1, .7f, .2f, .6f), .3f, .9f); Burns(at); if (!full) Burns(at + new Vector2(size * .25f, size * .1f)); Chips(at, Fire, 4, 720, 44, 90, 150); break;
                case Blow.Eye: Ring(Fx.Crack, Alpha(Violet, .95f), .6f, 2, .34f); Flash(new Color(.75f, .45f, 1, .6f), .3f, .9f, .2f); Ring(Fx.Shock, Alpha(Violet, .6f), 1.5f, .3f, .35f); Chips(at, Violet, 3, 560, 40, 90, 160, 200); break;
                default: Chips(at, Pale, 2, 420, 28, 90, 90); break;
            }
            if (!critical) return;
            Star(new Color(1, .85f, .5f, .85f), .6f, 1.9f, .22f); punch = Mathf.Max(punch, .22f);
            ref var cut = ref air.Add(Fx.Slash, at, .26f, size, size * 2, Amber); cut.Angle = Random.Range(-70, 70); cut.FadeIn = 0;
            if (!full) { ref var cross = ref air.Add(Fx.Slash, at, .26f, size * .8f, size * 1.7f, Cream, .04f); cross.Angle = Random.Range(110, 250); cross.FadeIn = 0; }
            Chips(at, Amber, 5, 900, 54, 90, 180);
        }

        // A parasol turns a blow aside.
        void Deflect(Vector2 at)
        {
            ref var arc = ref air.Add(Fx.Slash, at - new Vector2(0, 26), .24f, 90, 170, Pale); arc.Angle = 180 + Random.Range(-15, 15); arc.FadeIn = 0;
            air.Add(Fx.Ring, at, .26f, 40, 160, Alpha(Pale, .7f)); Chips(at - new Vector2(0, 30), Pale, 3, 620, 40, 270, 80, 200);
            if (air.Crowded) return;
            ref var scrap = ref air.Add(Fx.Scrap, at, .6f, 34, 26, Color.white); scrap.Speed = Way(Random.Range(30, 150)) * 280; scrap.Pull = new Vector2(0, -500); scrap.Spin = Random.Range(-400, 400); scrap.Cover = 1; scrap.FadeIn = 0; scrap.FadeOut = .4f;
        }

        void Marked(int target, Vector2 at)
        {
            float size = View(target) is MistView view ? Mathf.Min(150, view.Size) : 100;
            ref var eye = ref air.Add(Fx.Eye, at + new Vector2(0, size * .62f), .75f, size * .95f, size * .55f, Color.white); eye.Cover = 1; eye.FadeIn = .1f; eye.FadeOut = .35f;
        }

        void Pushed(int target, Vector2 at)
        {
            View(target)?.Push(26); if (air.Crowded) return;
            ref var arcs = ref air.Add(Fx.Waves, at - new Vector2(0, 50), .3f, 60, 130, Alpha(Pale, .8f)); arcs.Angle = 180; arcs.Speed = new Vector2(0, 220);
        }

        void Burns(Vector2 at)
        {
            ref var flame = ref air.Add(Fx.Flame, at + new Vector2(Random.Range(-26, 26), Random.Range(-20, 10)), Random.Range(.35f, .55f), 46, Random.Range(80, 120), new Color(1, Random.Range(.4f, .62f), .12f, .85f)); flame.Speed = new Vector2(0, 90); flame.Angle = Random.Range(-14, 14); flame.Pivot = new Vector2(.5f, .15f);
        }

        // Light jumps from one mist to the next.
        void Leap(Vector2 from, Vector2 at, int target)
        {
            var way = at - from; float angle = Mathf.Atan2(-way.x, way.y) * Mathf.Rad2Deg;
            for (int i = 0; i < 2; i++) { ref var ray = ref air.Add(Fx.Ray, from + way / 2, .2f, 0, 0, i == 0 ? new Color(1, .6f, .2f, .7f) : Cream); ray.Angle = angle; ray.FadeIn = 0; ray.SizeFrom = new Vector2(i == 0 ? 50 : 16, way.magnitude * 1.1f); ray.SizeTo = new Vector2(4, way.magnitude * 1.1f); }
            ref var spark = ref air.Add(Fx.Crack, at, .24f, 60, 150, Amber); spark.Angle = Random.Range(0, 360);
            Arrives(target, 0, Blow.Lamp);
        }

        // A mist is gone: it comes apart into shreds and lets its light go.
        void ComeApart(int target, Vector2 at)
        {
            var view = View(target); float size = view ? view.Size : 110;
            ref var hoop = ref ground.Add(Fx.MistRing, at - new Vector2(0, size * .3f), .6f, size * .5f, size * 2.1f, MistBlue); hoop.SizeFrom.y *= .5f; hoop.SizeTo.y *= .5f; hoop.Cover = .7f;
            Torn(at, 5, 95, size * .9f, new Color(.75f, .88f, 1f, .8f), 100);
            air.Add(Fx.Glow, at, .35f, size * .8f, size * 1.7f, new Color(.4f, .7f, 1f, .5f)); air.Add(Fx.Burst, at, .26f, size * .4f, size * 1.3f, new Color(.7f, .9f, 1, .6f)).Angle = Random.Range(0, 90);
            // A firefly is set free and flies to the lamp.
            if (Random.value > .6f) return;
            Firefly(at, BoatPlace + new Vector2(0, 50), Random.Range(.6f, .85f), Random.Range(-200, 200), 40, .08f);
        }

        void Firefly(Vector2 from, Vector2 to, float seconds, float bend, float size, float wait = 0)
        {
            for (int i = 1; i <= 4; i++) { ref var tail = ref air.Fly(Fx.Glow, from, to, seconds, bend, size * (1 - i * .16f), size * .3f, Alpha(Fire, .7f - i * .13f), wait + i * .022f); tail.Along = false; }
            ref var glow = ref air.Fly(Fx.Glow, from, to, seconds, bend, size * 1.7f, size * 1.2f, Alpha(Fire, .6f), wait); glow.Along = false;
            ref var fly = ref air.Fly(Fx.Firefly, from, to, seconds, bend, size, size * .8f, Color.white, wait); fly.Cover = 1;
        }

        // The mist reached the ferry.
        void Bite(float x, int amount)
        {
            shake = Mathf.Max(shake, .95f); jolt = Mathf.Max(jolt, .7f); punch = Mathf.Max(punch, .4f);
            var at = new Vector2(x, BoatHeight + 40);
            air.Add(Fx.Flash, at, .22f, 90, 260, new Color(1, .4f, .3f, .7f)).Angle = Random.Range(0, 360); air.Add(Fx.Crack, at, .3f, 120, 320, new Color(1, .35f, .3f, .7f)).Angle = Random.Range(0, 360);
            Water(Fx.CrownTall, at - new Vector2(0, 30), .5f, 150, 300); Wave(Fx.Foam, at - new Vector2(0, 60), .7f, 120, 380, Foam, .9f);
            Splinters(at, 6);
            // The edge of the picture turns red.
            for (int side = -1; side <= 1; side += 2) { ref var edge = ref air.Add(Fx.Glow, new Vector2(side * 375, 700), .4f, 0, 0, new Color(1, .1f, .1f, .55f)); edge.SizeFrom = edge.SizeTo = new Vector2(340, 1900); edge.FadeIn = 0; edge.FadeOut = 1; edge.Cover = .5f; }
            Word(at + new Vector2(0, 70), "-" + amount, Coral, 1.35f); app.Sounds.Play("bite");
        }
    }
}
