using Ferry.Battle;
using UnityEngine;

namespace Ferry.Presentation
{
    // The announced blow of a boss: it takes breath while the lanes it aims at are marked, throws a wave, and the wave lands in the very step in which the
    // rules strike.
    public sealed partial class RiverView
    {
        const float WaveTime = .34f;
        int warnBoss; float warnFull, chevronWait, breathWait; bool thrown;

        void BeginBoss() { warnFull = chevronWait = breathWait = 0; thrown = false; warnBoss = 0; }

        void Warn(Happening one)
        {
            warnBoss = one.Source; warnLanes = one.Target; warnLeft = warnFull = one.Value / (float)Voyage.Second; chevronWait = breathWait = 0; thrown = false;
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
            var boss = View(warnBoss);
            if (warnLeft <= 0 || warnFull <= 0) { if (boss) boss.Swell = Mathf.MoveTowards(boss.Swell, 0, quick * 5); return; }
            if (!boss || !boss.Unit.Alive || rules <= 0) return;
            var place = places[warnBoss]; float ready = Mathf.Clamp01((warnFull - warnLeft) / (warnFull - WaveTime)), size = boss.Size;
            if (!thrown)
            {
                boss.Swell = ready * ready * (1 + .12f * Mathf.Sin(time * 40) * ready);
                breathWait -= rules;
                if (breathWait <= 0)
                {
                    // Mist from all around runs into it.
                    breathWait = .055f; var way = Way(Random.Range(-20, 200)); var from = place + way * size * Random.Range(1.1f, 1.7f); float life = Random.Range(.35f, .5f);
                    ref var breath = ref air.Add(Random.value < .5f ? Fx.Wisp : Fx.Curl, from, life, size * .5f, size * .12f, new Color(.6f, .9f, .8f, .55f)); breath.Speed = (place - from) / life; breath.Along = true; breath.Cover = .25f; breath.Quick = false; breath.FadeIn = .35f; breath.FadeOut = .25f;
                    ref var glow = ref air.Add(Fx.Glow, place + new Vector2(0, size * .3f), .2f, size * (.4f + ready * .7f), size * (.5f + ready * .8f), new Color(1, .6f, .25f, .25f + ready * .35f)); glow.FadeIn = .3f;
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
            thrown = true; boss.Swell = -1.5f; shake = Mathf.Max(shake, .55f); float size = boss.Size; var mouth = place - new Vector2(0, size * .15f); var bronze = new Color(1f, .72f, .32f);
            air.Add(Fx.Flash, mouth, .25f, size * .35f, size * .9f, new Color(1, .6f, .25f, .7f)).Angle = Random.Range(0, 360);
            for (int i = 0; i < 3; i++) { ref var toll = ref air.Add(Fx.Shock, place + new Vector2(0, size * .2f), .5f, size * .5f, size * (1.7f + i * .5f), new Color(1, .68f, .3f, .75f - i * .2f), i * .07f); toll.Angle = i * 70; }
            ref var foam = ref ground.Add(Fx.Foam, mouth - new Vector2(0, size * .2f), .7f, size * .8f, size * 2.1f, Foam); foam.SizeFrom.y *= .6f; foam.SizeTo.y *= .6f; foam.Cover = 1;
            for (int lane = 0; lane < 3; lane++)
            {
                if ((warnLanes >> lane & 1) == 0) continue;
                float x = LaneX(lane), far = mouth.y - BoatHeight - 40, speed = far / WaveTime;
                for (int i = 0; i < 3; i++)
                {
                    // Three crests behind each other, the first the highest.
                    ref var wave = ref air.Add(Fx.Wave, new Vector2(x, mouth.y + i * 46), WaveTime + .2f, 150, i == 0 ? 290 : 230, i == 0 ? new Color(.85f, .98f, 1f) : new Color(.35f, .75f, .85f, .85f), i * .02f);
                    wave.Speed = new Vector2(0, -speed); wave.Cover = i == 0 ? .8f : .55f; wave.FadeIn = .1f; wave.FadeOut = .35f; wave.Pivot = new Vector2(.5f, .25f);
                }
                ref var danger = ref air.Add(Fx.Glow, new Vector2(x, mouth.y), WaveTime + .12f, 220, 380, new Color(1, .35f, .25f, .6f)); danger.Speed = new Vector2(0, -speed); danger.FadeOut = .3f;
                for (int i = 0; i < 12; i++)
                {
                    float share = i / 12f, side = i % 2 == 0 ? 1 : -1; var at = new Vector2(x + side * Random.Range(50, 80), mouth.y - share * far);
                    ref var spray = ref air.Add(Fx.Spray, at, .42f, 60, 170, Foam, share * WaveTime + .03f); spray.Angle = side > 0 ? 40 : 140; spray.Speed = new Vector2(side * 200, 120); spray.Drag = 4; spray.Cover = 1; spray.FadeIn = 0;
                    if (i % 2 == 0) { ref var track = ref ground.Add(Fx.Foam, new Vector2(x, at.y), .8f, 120, 230, new Color(.7f, .95f, 1, .5f), share * WaveTime + .04f); track.Angle = Random.Range(0, 360); track.Cover = .25f; }
                }
            }
        }

        // The wave is there.
        void Land(int lanes)
        {
            warnLanes = 0; warnLeft = 0; shake = Mathf.Max(shake, 1.3f); app.Sounds.Play("bite"); if (app.BattleSpeed <= 1) held = .05f;
            for (int lane = 0; lane < 3; lane++)
            {
                if ((lanes >> lane & 1) == 0) continue;
                var at = new Vector2(LaneX(lane), BoatHeight - 40);
                ref var column = ref air.Add(Fx.Column, at, .6f, 210, 430, Foam); column.Pivot = new Vector2(.5f, .06f); column.Cover = 1; column.FadeIn = 0; column.FadeOut = .6f;
                ref var crown = ref air.Add(Fx.CrownTall, at, .5f, 180, 360, Foam, .03f); crown.Pivot = new Vector2(.5f, .1f); crown.Cover = 1; crown.FadeIn = 0;
                air.Add(Fx.Flash, at + new Vector2(0, 30), .16f, 100, 220, new Color(1, .5f, .35f, .6f)).Angle = Random.Range(0, 360);
                ground.Add(Fx.Foam, at, .9f, 160, 460, Foam).Cover = 1; ground.Add(Fx.Shock, at, .5f, 120, 520, Coral).Angle = Random.Range(0, 360); ground.Add(Fx.Vortex, at, 1.2f, 260, 330, new Color(.7f, .95f, 1, .5f), .1f).Spin = 160;
                for (int i = 0; i < 9; i++)
                {
                    ref var drop = ref air.Add(Fx.Drops, at + new Vector2(Random.Range(-60, 60), 40), Random.Range(.45f, .75f), Random.Range(50, 90), 60, Foam); drop.Speed = Way(90 + Random.Range(-45, 45)) * Random.Range(400, 800); drop.Pull = new Vector2(0, -1700); drop.Angle = Random.Range(0, 360); drop.Cover = 1; drop.FadeIn = 0; drop.FadeOut = .3f;
                }
            }
            if ((lanes >> voyage.Lane & 1) != 0) { jolt = 1; Splinters(BoatPlace, 6); }
        }
    }
}
