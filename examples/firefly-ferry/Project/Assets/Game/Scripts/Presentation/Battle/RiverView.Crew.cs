using System.Collections.Generic;
using Ferry.Battle;
using Ferry.Config;
using UnityEngine;

namespace Ferry.Presentation
{
    // The daily work of the crew: gather, let go, strike, fade. Everybody has a colour and a shape of their own.
    public sealed partial class RiverView
    {
        const float LightSpeed = 5200, Gather = .3f;
        static readonly Color Tide = new Color(.32f, .82f, 1f), Gale = new Color(.36f, 1f, .7f), Beat = new Color(1f, .45f, .2f), Leaf = new Color(.55f, 1f, .42f), Rock = new Color(.55f, .72f, 1f), Fire = new Color(1f, .9f, .32f);
        readonly bool[] gathered = new bool[3]; readonly float[] kick = new float[3];

        static Color ColorOf(CrewPattern pattern) => pattern switch
        {
            CrewPattern.net => Tide, CrewPattern.arrows => Gale, CrewPattern.drum => Beat, CrewPattern.herbs => Leaf, CrewPattern.guard => Rock, CrewPattern.swarm => Fire, CrewPattern.mark => Violet, _ => Amber,
        };

        void BeginCrew() { for (int i = 0; i < 3; i++) { gathered[i] = false; kick[i] = 0; } BeginSkills(); }

        Vector2 Hand(int place) => new Vector2(boatX, BoatHeight) + crew[place].rectTransform.anchoredPosition + new Vector2(0, 30);
        // The lantern on the lampkeeper's staff.
        Vector2 Lantern(int place) => Hand(place) + new Vector2(20, -4);

        bool AnyIn(int lane) { foreach (var one in voyage.Mists) if (one.Alive && one.Lane == lane) return true; return false; }

        void CrewFrame(float quick, float rules)
        {
            for (int i = 0; i < voyage.Crew.Count; i++)
            {
                var one = voyage.Crew[i]; float left = one.Wait / (float)Voyage.Second;
                if (left > Gather + .1f) gathered[i] = false;
                else if (left <= Gather && !gathered[i] && rules > 0)
                {
                    gathered[i] = true; var pattern = one.Record.Pattern;
                    if (pattern == CrewPattern.beam ? AnyIn(voyage.Lane) : (pattern == CrewPattern.drum || pattern == CrewPattern.mark) && voyage.Mists.Count > 0) GatherLight(pattern == CrewPattern.beam ? Lantern(i) : Hand(i), 7, 66, Gather, 90, ColorOf(pattern));
                }
                kick[i] = Mathf.MoveTowards(kick[i], 0, quick * 5);
                crew[i].rectTransform.localScale = new Vector3(1 + kick[i] * .14f, 1 - kick[i] * .16f, 1);
            }
            SkillFrame(quick);
        }

        // Points of light run together, brighter and brighter.
        void GatherLight(Vector2 at, int count, float far, float seconds, float size, Color color)
        {
            for (int i = 0; i < count; i++)
            {
                float wait = Random.Range(0, seconds * .45f), life = seconds - wait; var way = Way(Random.Range(0, 360));
                ref var one = ref air.Add(Fx.Ray, at + way * far * Random.Range(.7f, 1.2f), life, 0, 0, color, wait);
                one.SizeFrom = new Vector2(12, far * .4f); one.SizeTo = new Vector2(8, far * .16f); one.Speed = (at - one.At) / life; one.Along = true; one.FadeOut = .15f; one.FadeIn = .5f;
            }
            ref var glow = ref air.Add(Fx.Glow, at, seconds + .06f, size * .3f, size, color); glow.Quick = false; glow.FadeOut = .15f; glow.FadeIn = .3f;
        }

        void CrewShot(Happening one, Vector2 at)
        {
            var pattern = app.Session.Tables.Crew(one.Name).Pattern; var from = Hand(one.Source); bool first = kick[one.Source] < 1;
            if (rain >= 0) { RainArrow(rain++, one.Target, at); return; }
            kick[one.Source] = 1;
            switch (pattern)
            {
                case CrewPattern.beam:
                    from = Lantern(one.Source); if (first) Lance(from, LaneX(one.Value));
                    Arrives(one.Target, Mathf.Max(0, at.y - from.y) / LightSpeed, Blow.Light); break;
                case CrewPattern.net:
                    ref var net = ref air.Fly(Fx.Net, from, at, .24f, 50, 50, 190, Color.white); net.Cover = 1; net.Along = false; net.Spin = 620; net.FadeOut = 0;
                    for (int i = 0; i < 4; i++) { ref var drops = ref air.Fly(Fx.Drops, from, at, .24f, 50, 40, 70, Foam, i * .025f); drops.Cover = 1; drops.Along = false; drops.Angle = i * 90; }
                    air.Add(Fx.Foam, from, .25f, 30, 130, Alpha(Tide, .8f)); Arrives(one.Target, .24f, Blow.Net); break;
                case CrewPattern.arrows:
                    if (first) { ref var bow = ref air.Add(Fx.Slash, from + new Vector2(0, 10), .22f, 60, 130, Gale); bow.FadeIn = 0; }
                    Arrow(from, at, .17f, 0, 100); Arrives(one.Target, .17f, Blow.Arrow); break;
                case CrewPattern.drum:
                    if (first) { Wave(Fx.Shock, BoatPlace, .4f, 90, 460, Alpha(Beat, .8f)); Wave(Fx.Ring, BoatPlace, .32f, 70, 340, Alpha(Beat, .6f)); air.Add(Fx.Flash, from, .16f, 40, 130, Alpha(Beat, .7f)); punch = Mathf.Max(punch, .18f); }
                    for (int i = 0; i < 3; i++) { ref var arcs = ref air.Fly(Fx.Waves, BoatPlace + new Vector2(0, 60), at, .22f, 0, 70, 200 - i * 30, Alpha(Beat, .95f - i * .25f), i * .035f); arcs.Along = true; arcs.Angle = 180; }
                    Arrives(one.Target, .22f, Blow.Drum); break;
                case CrewPattern.swarm:
                    float flight = Random.Range(.32f, .44f); Firefly(from, at, flight, Random.Range(80, 240) * (Random.value < .5f ? -1 : 1), 46); Arrives(one.Target, flight, Blow.Sting); break;
                default:
                    for (int i = 0; i < 4; i++) { ref var wisp = ref air.Fly(Fx.Wisp, from, at, .3f, 90, 60, 100, new Color(.8f, .55f, 1, .7f - i * .14f), i * .028f); wisp.Cover = .3f; wisp.Angle = i * 40; }
                    ref var orb = ref air.Fly(Fx.Swirl, from, at, .3f, 90, 50, 130, Violet); orb.Along = false; orb.Spin = 900; ref var core = ref air.Fly(Fx.Glow, from, at, .3f, 90, 60, 120, Alpha(Violet, .9f)); core.Along = false;
                    Arrives(one.Target, .3f, Blow.Eye); break;
            }
        }

        void Arrow(Vector2 from, Vector2 to, float seconds, float wait, float size)
        {
            var way = to - from; from += way.normalized * size * .4f; to -= way.normalized * size * .3f;
            ref var tail = ref air.Fly(Fx.Comet, from, to, seconds, 0, size * 1.7f, size * 2.1f, Alpha(Gale, .8f), wait); tail.Pivot = new Vector2(.5f, .8f);
            ref var line = ref air.Fly(Fx.Ray, from, to, seconds + .1f, 0, 0, 0, Alpha(Gale, .5f), wait); line.SizeFrom = new Vector2(20, way.magnitude * .5f); line.SizeTo = new Vector2(4, way.magnitude * .9f); line.Pivot = new Vector2(.5f, .9f); line.Speed = way / seconds;
            ref var arrow = ref air.Fly(Fx.Arrow, from, to, seconds, 0, size, size, Color.white, wait); arrow.Cover = 1; arrow.FadeOut = 0;
        }

        // The lampkeeper's blow: a thin lance of light along the lane.
        void Lance(Vector2 from, float x)
        {
            var to = new Vector2(x, Top + 60); var way = to - from; float angle = Mathf.Atan2(-way.x, way.y) * Mathf.Rad2Deg, far = way.magnitude, flight = far / LightSpeed;
            air.Add(Fx.Burst, from, .18f, 60, 190, new Color(1, .85f, .5f, .9f)).Angle = Random.Range(0, 90);
            air.Add(Fx.Flash, from, .13f, 30, 90, new Color(1, .65f, .2f, .8f)).Angle = Random.Range(0, 360);
            void Streak(Color color, float wide, float narrow, float life)
            {
                ref var ray = ref air.Add(Fx.Ray, from, life, 0, 0, color); ray.Pivot = new Vector2(.5f, .06f); ray.Angle = angle; ray.FadeIn = 0; ray.FadeOut = .75f;
                ray.SizeFrom = new Vector2(wide * 2, far * .35f); ray.SizeTo = new Vector2(narrow * 2, far * 1.1f);
            }
            Streak(new Color(1, .45f, .06f, .65f), 110, 34, .32f); Streak(new Color(1, .72f, .28f, .9f), 46, 10, .25f); Streak(new Color(1, .97f, .85f), 18, 3, .18f);
            ref var head = ref air.Add(Fx.Comet, from, flight, 170, 220, Cream); head.Speed = way / flight; head.Along = true; head.Pivot = new Vector2(.5f, .85f); head.FadeIn = 0; head.FadeOut = .2f;
            for (int i = 0; i < 10; i++)
            {
                float t = (i + Random.value) / 10;
                ref var rest = ref air.Add(Fx.Spark, from + way * t + Random.insideUnitCircle * 20, Random.Range(.35f, .75f), 38, 8, Amber, t * flight);
                rest.Speed = new Vector2(Random.Range(-60, 60), Random.Range(20, 100)); rest.FadeIn = 0;
            }
        }

        void LampHits(Vector2 at)
        {
            float far = at.y - BoatHeight - 40; Arrives(beamTarget, 0, Blow.Lamp); if (far <= 0) return;
            ref var ray = ref air.Add(Fx.Ray, new Vector2(boatX, BoatHeight + 60), .15f, 0, 0, new Color(1, .62f, .2f, .5f)); ray.Pivot = new Vector2(.5f, .05f); ray.FadeIn = 0;
            ray.Angle = Mathf.Atan2(boatX - at.x, far) * Mathf.Rad2Deg; ray.SizeFrom = new Vector2(56, far * 1.12f); ray.SizeTo = new Vector2(12, far * 1.12f);
        }
    }
}
