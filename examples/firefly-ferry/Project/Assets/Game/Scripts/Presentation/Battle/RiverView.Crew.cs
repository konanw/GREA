using Ferry.Battle;
using Ferry.Config;
using UnityEngine;

namespace Ferry.Presentation
{
    // What the crew do: gather, let go, strike, fade. One member after the other gets a way of its own that is told apart at a glance.
    public sealed partial class RiverView
    {
        const float LightSpeed = 5200, Gather = .3f, PillarWait = .36f;
        readonly bool[] gathered = new bool[3]; readonly float[] kick = new float[3];
        float pillarLeft, pillarX, emberWait;

        void BeginCrew() { for (int i = 0; i < 3; i++) { gathered[i] = false; kick[i] = 0; } pillarLeft = 0; }

        // The lantern on the lampkeeper's staff.
        Vector2 Lantern(int place) => new Vector2(boatX, BoatHeight) + crew[place].rectTransform.anchoredPosition + new Vector2(20, 26);

        bool AnyIn(int lane) { foreach (var one in voyage.Mists) if (one.Alive && one.Lane == lane) return true; return false; }

        void CrewFrame(float quick, float rules)
        {
            for (int i = 0; i < voyage.Crew.Count; i++)
            {
                var one = voyage.Crew[i]; float left = one.Wait / (float)Voyage.Second;
                if (left > Gather + .1f) gathered[i] = false;
                else if (left <= Gather && !gathered[i] && rules > 0) { gathered[i] = true; if (one.Record.Pattern == CrewPattern.beam && AnyIn(voyage.Lane)) GatherLight(Lantern(i), 7, 66, Gather, 90); }
                kick[i] = Mathf.MoveTowards(kick[i], 0, quick * 5);
                crew[i].rectTransform.localScale = new Vector3(1 + kick[i] * .1f, 1 - kick[i] * .13f, 1);
            }
            if (pillarLeft <= 0) return;
            pillarLeft -= quick;
            if (pillarLeft <= 0) Pillar(pillarX);
        }

        // Points of light run together, brighter and brighter.
        void GatherLight(Vector2 at, int count, float far, float seconds, float size)
        {
            for (int i = 0; i < count; i++)
            {
                float wait = Random.Range(0, seconds * .45f), life = seconds - wait; var way = Way(Random.Range(0, 360));
                ref var one = ref air.Add(Fx.Ray, at + way * far * Random.Range(.7f, 1.2f), life, 0, 0, Amber, wait);
                one.SizeFrom = new Vector2(12, far * .4f); one.SizeTo = new Vector2(8, far * .16f); one.Speed = (at - one.At) / life; one.Along = true; one.FadeOut = .15f; one.FadeIn = .5f;
            }
            ref var glow = ref air.Add(Fx.Glow, at, seconds + .06f, size * .3f, size, Gold); glow.Quick = false; glow.FadeOut = .15f; glow.FadeIn = .3f;
        }

        // false: this one still has the simple look.
        bool CrewShot(Happening one, Vector2 at)
        {
            if (app.Session.Tables.Crew(one.Name).Pattern != CrewPattern.beam) return false;
            var from = Lantern(one.Source);
            if (kick[one.Source] < 1) { kick[one.Source] = 1; Lance(from, LaneX(one.Value)); }
            Arrives(one.Target, Mathf.Max(0, at.y - from.y) / LightSpeed, Blow.Light);
            return true;
        }

        // The lampkeeper's blow: a thin lance of light along the lane.
        void Lance(Vector2 from, float x)
        {
            var to = new Vector2(x, Top + 60); var way = to - from; float angle = Mathf.Atan2(-way.x, way.y) * Mathf.Rad2Deg, far = way.magnitude, flight = far / LightSpeed;
            air.Add(Fx.Burst, from, .18f, 50, 150, new Color(1, .85f, .5f, .9f)).Angle = Random.Range(0, 90);
            air.Add(Fx.Flash, from, .13f, 30, 80, new Color(1, .65f, .2f, .8f)).Angle = Random.Range(0, 360);
            void Streak(Color color, float wide, float narrow, float life, float wait)
            {
                ref var ray = ref air.Add(Fx.Ray, from, life, 0, 0, color, wait); ray.Pivot = new Vector2(.5f, .06f); ray.Angle = angle; ray.FadeIn = 0; ray.FadeOut = .75f;
                ray.SizeFrom = new Vector2(wide * 2, far * .35f); ray.SizeTo = new Vector2(narrow * 2, far * 1.1f);
            }
            Streak(new Color(1, .45f, .06f, .6f), 84, 26, .3f, 0); Streak(new Color(1, .72f, .28f, .9f), 36, 8, .24f, 0); Streak(new Color(1, .97f, .85f), 13, 3, .17f, 0);
            ref var head = ref air.Add(Fx.Comet, from, flight, 150, 190, Cream); head.Speed = way / flight; head.Along = true; head.Pivot = new Vector2(.5f, .85f); head.FadeIn = 0; head.FadeOut = .2f;
            for (int i = 0; i < 9; i++)
            {
                float t = (i + Random.value) / 9;
                ref var rest = ref air.Add(Fx.Spark, from + way * t + Random.insideUnitCircle * 16, Random.Range(.35f, .7f), 34, 8, Amber, t * flight);
                rest.Speed = new Vector2(Random.Range(-40, 40), Random.Range(20, 80)); rest.FadeIn = 0;
            }
        }

        void LampHits(Vector2 at)
        {
            float far = at.y - BoatHeight - 40; if (far <= 0) return;
            ref var ray = ref air.Add(Fx.Ray, new Vector2(boatX, BoatHeight + 60), .14f, 0, 0, new Color(1, .62f, .2f, .45f)); ray.Pivot = new Vector2(.5f, .05f); ray.FadeIn = 0;
            ray.Angle = Mathf.Atan2(boatX - at.x, far) * Mathf.Rad2Deg; ray.SizeFrom = new Vector2(44, far * 1.12f); ray.SizeTo = new Vector2(10, far * 1.12f);
            landing[beamTarget] = new System.Collections.Generic.KeyValuePair<float, Blow>(0, Blow.Lamp);
        }

        bool CrewSkill(Happening one)
        {
            if (app.Session.Tables.Crew(one.Name).Pattern != CrewPattern.beam) return false;
            // The lantern opens like a flower, the night draws back, then the whole lane is light.
            var at = Lantern(one.Source); float x = LaneX(one.Target); all = pillarLeft = PillarWait; allBy = Blow.Pillar; pillarX = x; kick[one.Source] = 1;
            ref var dark = ref ground.Add(Fx.Dot, new Vector2(0, 700), 1.15f, 3400, 3400, new Color(0, .01f, .05f, .5f)); dark.Cover = 1; dark.FadeIn = .15f; dark.FadeOut = .5f;
            ref var seal = ref ground.Add(Fx.Seal, BoatPlace, 1.25f, 150, 470, Amber); seal.Spin = 80; seal.FadeIn = .12f; seal.FadeOut = .45f;
            ref var back = ref ground.Add(Fx.Seal, BoatPlace, 1.1f, 90, 300, Gold, .05f); back.Spin = -140; back.FadeOut = .45f;
            ref var swirl = ref ground.Add(Fx.Swirl, BoatPlace, PillarWait + .1f, 520, 90, Gold); swirl.Spin = 700; swirl.Quick = false; swirl.FadeIn = .3f; swirl.FadeOut = .2f;
            GatherLight(at, 20, 250, PillarWait, 230);
            ref var lotus = ref air.Add(Fx.Lotus, at + new Vector2(0, 8), PillarWait + .34f, 40, 240, new Color(1, .72f, .35f, .9f)); lotus.Pivot = new Vector2(.5f, .2f); lotus.FadeIn = .2f; lotus.FadeOut = .5f;
            return true;
        }

        void Pillar(float x)
        {
            var from = new Vector2(x, BoatHeight + 20); float far = Top + 160 - from.y;
            held = .07f; shake = Mathf.Max(shake, 1.15f); jolt = Mathf.Max(jolt, .45f);
            void Shaft(Color color, float wide, float narrow, float life, float wait = 0)
            {
                ref var ray = ref air.Add(Fx.Ray, from, life, 0, 0, color, wait); ray.Pivot = new Vector2(.5f, .08f); ray.FadeIn = 0; ray.FadeOut = .6f;
                ray.SizeFrom = new Vector2(wide * 2, far * .55f); ray.SizeTo = new Vector2(narrow * 2, far * 1.3f);
            }
            Shaft(new Color(.95f, .32f, .04f, .5f), 380, 260, .8f); Shaft(new Color(1, .52f, .1f, .6f), 230, 130, .62f); Shaft(new Color(1, .78f, .36f, .8f), 112, 56, .5f); Shaft(new Color(1, .97f, .85f, .95f), 48, 16, .38f);
            air.Add(Fx.Burst, from, .34f, 200, 560, new Color(1, .75f, .35f, .75f)).Angle = Random.Range(0, 90);
            air.Add(Fx.Flash, from, .2f, 110, 260, new Color(1, .55f, .15f, .6f)).Angle = Random.Range(0, 360);
            ground.Add(Fx.Shock, from - new Vector2(0, 20), .6f, 140, 800, new Color(1, .55f, .15f, .8f)); ground.Add(Fx.Ring, from - new Vector2(0, 20), .4f, 100, 560, new Color(1, .8f, .45f, .6f), .05f);
            ref var foam = ref ground.Add(Fx.Foam, from - new Vector2(0, 40), .9f, 190, 560, Foam); foam.Cover = .9f; foam.Spin = 30;
            for (int i = 0; i < 14; i++)
            {
                ref var run = ref air.Add(Fx.Comet, from + new Vector2(Random.Range(-90, 90), Random.Range(-20, 120)), Random.Range(.2f, .34f), Random.Range(110, 230), Random.Range(140, 260), new Color(1, .75f, .35f, i % 3 == 0 ? .8f : .5f), i * .03f);
                run.Speed = new Vector2(Random.Range(-60, 60), Random.Range(2300, 3600)); run.Along = true; run.FadeIn = .1f; run.FadeOut = .5f;
            }
            for (int i = 0; i < 12; i++)
            {
                // The light parts the water and leaves flames at its edges.
                float side = i % 2 == 0 ? 1 : -1, share = i / 12f; var at = new Vector2(x + side * Random.Range(74, 100), from.y + 40 + share * (far - 220));
                ref var flame = ref air.Add(Fx.Flame, at, Random.Range(.35f, .6f), 70, Random.Range(120, 190), new Color(1, i % 4 < 2 ? .6f : .42f, .12f, .8f), share * .16f); flame.Angle = -side * Random.Range(6, 24); flame.Speed = new Vector2(side * 70, 240); flame.Drag = 2;
                ref var water = ref ground.Add(Fx.Spray, at - new Vector2(0, 20), .5f, 70, 210, Foam, share * .16f); water.Angle = side > 0 ? 25 : 155; water.Cover = 1; water.Speed = new Vector2(side * 260, 60); water.Drag = 4; water.FadeIn = 0;
            }
            for (int i = 0; i < 26; i++)
            {
                ref var ember = ref air.Add(i % 3 == 0 ? Fx.Spark : Fx.Glow, new Vector2(x + Random.Range(-120, 120), Random.Range(from.y, Top)), Random.Range(.8f, 1.6f), Random.Range(24, 46), 8, i % 2 == 0 ? Amber : Gold, Random.Range(.15f, .5f));
                ember.Speed = new Vector2(Random.Range(-50, 50), Random.Range(30, 150)); ember.Pull = new Vector2(Random.Range(-60, 60), 40); ember.Drag = .8f; ember.Quick = false;
            }
            ref var after = ref ground.Add(Fx.Ray, from, 1.3f, 0, 0, new Color(1, .5f, .12f, .32f), .1f); after.Pivot = new Vector2(.5f, .08f); after.SizeFrom = new Vector2(420, far * 1.25f); after.SizeTo = new Vector2(300, far * 1.25f); after.FadeOut = .9f;
        }
    }
}
