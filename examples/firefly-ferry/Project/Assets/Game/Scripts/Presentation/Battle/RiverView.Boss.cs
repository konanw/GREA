using Ferry.Battle;
using UnityEngine;

namespace Ferry.Presentation
{
    // The announced blow of a boss: it takes breath while the lanes it aims at are marked, throws a wave, and the wave lands in the very step in which the
    // rules strike.
    public sealed partial class RiverView
    {
        const float WaveTime = .34f;
        int warnBoss; float warnFull, chevronWait, breathWait, dying; bool thrown, queen; Vector2 deathbed;

        void BeginBoss() { warnFull = chevronWait = breathWait = 0; thrown = false; warnBoss = 0; dying = 0; queen = false; }

        void Warn(Happening one)
        {
            warnBoss = one.Source; warnLanes = one.Target; warnLeft = warnFull = one.Value / (float)Voyage.Second; chevronWait = breathWait = 0; thrown = false;
            queen = Find(warnBoss)?.Record.Id == "queen";
            for (int lane = 0; lane < 3; lane++)
            {
                if ((warnLanes >> lane & 1) == 0) continue;
                // Rings close around the place that will be struck: when they meet, it lands.
                var at = new Vector2(LaneX(lane), BoatHeight);
                ref var mark = ref ground.Add(Fx.Seal, at, warnFull, 230, 230, Coral); mark.Spin = 50; mark.FadeIn = .12f; mark.FadeOut = .04f;
                ref var close = ref ground.Add(Fx.Ring, at, warnFull, 620, 215, Coral); close.Quick = false; close.FadeIn = .3f; close.FadeOut = .04f;
            }
        }

        void BossFrame(float quick, float rules)
        {
            var boss = View(warnBoss); if (dying > 0) Dying(quick);
            if (warnLeft <= 0 || warnFull <= 0) { if (boss) boss.Swell = Mathf.MoveTowards(boss.Swell, 0, quick * 5); return; }
            if (!boss || !boss.Unit.Alive || rules <= 0 || !places.ContainsKey(warnBoss)) return;
            var place = places[warnBoss]; float ready = Mathf.Clamp01((warnFull - warnLeft) / (warnFull - WaveTime)), size = boss.Size;
            if (!thrown)
            {
                boss.Swell = ready * ready * (1 + .12f * Mathf.Sin(time * 40) * ready);
                breathWait -= rules;
                if (breathWait <= 0)
                {
                    // Mist from all around runs into it.
                    breathWait = .055f; var way = Way(Random.Range(-20, 200)); var from = place + way * size * Random.Range(1.1f, 1.7f); float life = Random.Range(.35f, .5f);
                    ref var breath = ref air.Add(Random.value < .5f ? Fx.Wisp : Fx.Curl, from, life, size * .5f, size * .12f, queen ? new Color(.8f, .55f, 1, .7f) : new Color(.6f, .9f, .8f, .6f)); breath.Speed = (place - from) / life; breath.Along = true; breath.Cover = .25f; breath.Quick = false; breath.FadeIn = .35f; breath.FadeOut = .25f;
                    ref var glow = ref air.Add(Fx.Glow, place + new Vector2(0, size * .3f), .2f, size * (.4f + ready * .7f), size * (.5f + ready * .8f), queen ? new Color(.7f, .35f, 1, .25f + ready * .4f) : new Color(1, .6f, .25f, .25f + ready * .35f)); glow.FadeIn = .3f;
                }
                if (warnLeft <= WaveTime) Throw(boss, place);
            }
            chevronWait -= rules;
            if (chevronWait > 0 || warnLeft < WaveTime) return;
            chevronWait = .15f;
            for (int lane = 0; lane < 3; lane++)
            {
                if ((warnLanes >> lane & 1) == 0) continue;
                float far = place.y - size * .3f - BoatHeight - 60;
                ref var arrow = ref ground.Add(Fx.Chevron, new Vector2(LaneX(lane), place.y - size * .3f), far / 900, 150, 150, new Color(1, .4f, .3f, .4f + ready * .5f)); arrow.Speed = new Vector2(0, -900); arrow.FadeIn = .2f; arrow.FadeOut = .25f;
            }
        }

        // The breath is let go: the bell rings out and a wave runs down every marked lane.
        void Throw(MistView boss, Vector2 place)
        {
            thrown = true; app.Sounds.Play("wave"); boss.Swell = -1.5f; shake = Mathf.Max(shake, .55f); float size = boss.Size; var mouth = place - new Vector2(0, size * .15f); var tone = queen ? new Color(.8f, .5f, 1) : new Color(1f, .68f, .3f); punch = Mathf.Max(punch, .5f);
            air.Add(Fx.Flash, mouth, .25f, size * .35f, size * .9f, Alpha(tone, .7f)).Angle = Random.Range(0, 360);
            for (int i = 0; i < 3; i++) { ref var toll = ref air.Add(Fx.Shock, place + new Vector2(0, size * .2f), .5f, size * .5f, size * (1.7f + i * .5f), Alpha(tone, .85f - i * .2f), i * .07f); toll.Angle = i * 70; }
            ref var foam = ref ground.Add(Fx.Foam, mouth - new Vector2(0, size * .2f), .7f, size * .8f, size * 2.1f, Foam); foam.SizeFrom.y *= .6f; foam.SizeTo.y *= .6f; foam.Cover = 1;
            for (int lane = 0; lane < 3; lane++)
            {
                if ((warnLanes >> lane & 1) == 0) continue;
                float x = LaneX(lane), far = mouth.y - BoatHeight - 40, speed = far / WaveTime;
                for (int i = 0; i < 3; i++)
                {
                    // Three crests behind each other, the first the highest.
                    ref var wave = ref air.Add(Fx.Wave, new Vector2(x, mouth.y + i * 46), WaveTime + .2f, 150, i == 0 ? 290 : 230, queen ? (i == 0 ? new Color(.93f, .8f, 1) : new Color(.55f, .3f, .85f, .9f)) : i == 0 ? new Color(.85f, .98f, 1f) : new Color(.35f, .75f, .85f, .85f), i * .02f);
                    wave.Speed = new Vector2(0, -speed); wave.Cover = i == 0 ? .8f : .55f; wave.FadeIn = .1f; wave.FadeOut = .35f; wave.Pivot = new Vector2(.5f, .25f);
                }
                if (queen) for (int i = 0; i < 5; i++) { ref var claw = ref air.Add(i % 2 == 0 ? Fx.Curl : Fx.Wisp, new Vector2(x + Random.Range(-60, 60), mouth.y), WaveTime + .3f, 140, 270, new Color(.75f, .5f, 1, .9f), i * .025f); claw.Speed = new Vector2(Random.Range(-60, 60), -speed); claw.Cover = .7f; claw.Spin = Random.Range(-200, 200); }
                ref var danger = ref air.Add(Fx.Glow, new Vector2(x, mouth.y), WaveTime + .12f, 220, 380, new Color(1, .35f, .25f, .6f)); danger.Speed = new Vector2(0, -speed); danger.FadeOut = .3f;
                for (int i = 0; i < 12; i++)
                {
                    float share = i / 12f, side = i % 2 == 0 ? 1 : -1; var at = new Vector2(x + side * Random.Range(50, 80), mouth.y - share * far);
                    ref var spray = ref air.Add(Fx.Spray, at, .42f, 60, 190, queen ? new Color(.85f, .7f, 1) : Foam, share * WaveTime + .03f); spray.Angle = side > 0 ? 40 : 140; spray.Speed = new Vector2(side * 200, 120); spray.Drag = 4; spray.Cover = 1; spray.FadeIn = 0;
                    if (i % 2 == 0) { ref var track = ref ground.Add(Fx.Foam, new Vector2(x, at.y), .8f, 120, 230, new Color(.7f, .95f, 1, .5f), share * WaveTime + .04f); track.Angle = Random.Range(0, 360); track.Cover = .25f; }
                }
            }
        }

        // The wave is there.
        void Land(int lanes)
        {
            warnLanes = 0; warnLeft = 0; var tone = queen ? new Color(.88f, .75f, 1) : Foam; Slam(queen ? Violet : Coral, 1.1f, .06f);
            for (int lane = 0; lane < 3; lane++)
            {
                if ((lanes >> lane & 1) == 0) continue;
                var at = new Vector2(LaneX(lane), BoatHeight - 40);
                ref var column = ref air.Add(Fx.Column, at, .6f, 230, 520, tone); column.Pivot = new Vector2(.5f, .06f); column.Cover = 1; column.FadeIn = 0; column.FadeOut = .6f;
                ref var crown = ref air.Add(Fx.CrownTall, at, .5f, 200, 430, tone, .03f); crown.Pivot = new Vector2(.5f, .1f); crown.Cover = 1; crown.FadeIn = 0;
                air.Add(Fx.Flash, at + new Vector2(0, 30), .16f, 100, 220, new Color(1, .5f, .35f, .6f)).Angle = Random.Range(0, 360);
                Wave(Fx.Foam, at, .9f, 160, 560, tone, 1); Wave(Fx.Shock, at, .5f, 120, 640, queen ? Violet : Coral); Wave(Fx.Vortex, at, 1.2f, 260, 360, Alpha(tone, .6f), 1, .1f, 160); Wave(Fx.Crack, at, .6f, 180, 520, queen ? Violet : new Color(1, .5f, .35f, .8f));
                for (int i = 0; i < 9; i++) Drop(at + new Vector2(Random.Range(-60, 60), 40), 0);
            }
            if ((lanes >> voyage.Lane & 1) != 0) { jolt = 1; Splinters(BoatPlace, 10); }
        }

        // ---- coming and going ----

        void Appears(Happening one)
        {
            var unit = Find(one.Target); if (unit == null) return;
            var at = places[one.Target] = Place(unit);
            if (!unit.IsBoss)
            {
                // Mist that is called or splits off comes out of the water in the middle of the river.
                if (unit.Distance > Voyage.Far * 9 / 10) return;
                ref var hoop = ref ground.Add(Fx.MistRing, at, .6f, 160, 60, MistBlue); hoop.Cover = .6f; Wave(Fx.Swirl, at, .5f, 40, 190, Alpha(MistBlue, .8f), .4f, 0, 500); Torn(at, 3, 60, 100, MistBlue, 110);
                return;
            }
            queen = unit.Record.Id == "queen"; var tone = queen ? Violet : new Color(1, .68f, .3f); var place = new Vector2(at.x, Mathf.Min(at.y, Top - 60));
            app.Sounds.Play("boss"); app.Sounds.Music("music-boss"); Slam(tone, 1.2f, .08f); Dark(2.2f, .6f, queen ? new Color(.06f, 0, .14f) : new Color(0, .03f, .05f));
            for (int i = 0; i < 3; i++) Wave(Fx.Shock, place, 1, 200, 1200 + i * 250, tone, .4f, i * .16f);
            Wave(Fx.Vortex, place, 2, 760, 420, queen ? new Color(.8f, .6f, 1, .9f) : Foam, 1, 0, 200); Wave(Fx.Crack, place, .9f, 300, 1000, tone);
            for (int i = -1; i <= 1; i += 2) { Water(Fx.Column, place + new Vector2(i * 190, -130), .8f, 160, 420, .05f); Water(Fx.CrownTall, place + new Vector2(i * 90, -150), .65f, 160, 330); }
            Torn(place, 12, 260, 240, queen ? new Color(.75f, .55f, 1, .9f) : new Color(.7f, .9f, .9f, .85f), 60);
        }

        // Below half of its strength the boss tears its veil off.
        void SecondPhase(Vector2 at)
        {
            Slam(Violet, 1.5f, .12f); Dark(1.8f, .65f, new Color(.08f, 0, .16f));
            for (int i = 0; i < 4; i++) Wave(Fx.Shock, at, .9f, 200, 1100 + i * 260, i % 2 == 0 ? Violet : new Color(1, .4f, .7f), .4f, i * .1f);
            for (int i = 0; i < 3; i++) air.Add(Fx.Crack, at, .5f, 300, 900 + i * 200, i == 0 ? new Color(1, .9f, 1) : Violet, i * .09f).Angle = i * 50;
            air.Add(Fx.Burst, at, .5f, 300, 1000, new Color(.9f, .6f, 1, .9f)); Torn(at, 18, 380, 260, new Color(.7f, .45f, 1, .9f)); Embers(at, new Vector2(200, 160), 24, Violet, 300);
        }

        void BossFalls(Vector2 at, int target)
        {
            deathbed = at; dying = 1.15f; if (View(target) is MistView view) view.Falling = true; warnLanes = 0; warnLeft = 0;
            Slam(Cream, 1.2f, .22f); app.Sounds.Play("boss-fall"); app.Sounds.Music("music-battle"); warnBoss = target; air.Add(Fx.Crack, at, 1.1f, 260, 420, Cream).FadeOut = .2f; Dark(1.8f, .5f, new Color(0, 0, .04f));
        }

        // It bursts here and there, then altogether.
        void Dying(float quick)
        {
            float before = dying; dying -= quick; var boss = View(warnBoss); float size = boss ? boss.Size : 250;
            if (boss) { boss.Swell = .5f + .5f * Mathf.Sin(time * 60); boss.Hit(false); }
            if (dying > 0)
            {
                if ((int)(before / .13f) == (int)(dying / .13f)) return;
                var at = deathbed + Random.insideUnitCircle * size * .42f; shake = Mathf.Max(shake, .7f); punch = Mathf.Max(punch, .3f);
                air.Add(Fx.Flash, at, .25f, 60, 230, new Color(1, .75f, .4f, .85f)).Angle = Random.Range(0, 360); air.Add(Fx.Burst, at, .3f, 80, 340, Amber).Angle = Random.Range(0, 90); air.Add(Fx.Shock, at, .35f, 60, 300, Gold); Chips(at, Amber, 7, 900, 56, 90, 180); Torn(at, 2, 200, 140, MistBlue);
                return;
            }
            if (boss) { boss.Falling = false; boss.Swell = 0; }
            Slam(Cream, 1.7f, .16f);
            for (int i = 0; i < 4; i++) Wave(i % 2 == 0 ? Fx.Shock : Fx.Ring, deathbed, 1, 200, 1300 + i * 240, i % 2 == 0 ? Gold : Cream, .4f, i * .1f);
            air.Add(Fx.Burst, deathbed, .6f, 400, 1300, new Color(1, .85f, .5f, .95f)); air.Add(Fx.Flash, deathbed, .35f, 260, 700, new Color(1, .7f, .3f, .85f)); Wave(Fx.MistRing, deathbed, 1.3f, 260, 1300, MistBlue, .7f); Torn(deathbed, 20, 420, 280, new Color(.75f, .88f, 1, .85f), 120);
            Shaft(deathbed - new Vector2(0, size * .4f), 900, new Color(1, .7f, .3f, .7f), 300, 80, .9f); Chips(deathbed, Amber, 24, 1500, 90, 90, 180, 500); Embers(deathbed, new Vector2(240, 200), 26, Amber, 260);
            // Everything it had swallowed flies home.
            for (int i = 0; i < 16; i++) Firefly(deathbed + Random.insideUnitCircle * 120, BoatPlace + new Vector2(0, 50), Random.Range(.8f, 1.4f), Random.Range(-420, 420), 50, .1f + i * .04f);
        }
    }
}
