using System.Collections.Generic;
using Ferry.Battle;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The skills: the crew member is shown, the night draws back, then the whole river belongs to them for a moment.
    public sealed partial class RiverView
    {
        const float ShownFor = .85f;
        public CanvasGroup shown; public Image shownPicture; public Text shownName;

        struct Moment { public float Left; public CrewPattern Of; public int Number; public float X; }
        readonly List<Moment> moments = new List<Moment>();
        int rain; float shownLeft;     // rain: the number of the next arrow of a rain of arrows, -1: none.

        void BeginSkills() { moments.Clear(); rain = -1; shownLeft = 0; shown.alpha = 0; shown.gameObject.SetActive(false); }

        void Announce(string name)
        {
            var color = ColorOf(app.Session.Tables.Crew(name).Pattern); shownLeft = ShownFor; shown.gameObject.SetActive(true);
            shownPicture.sprite = app.Content.Picture("Crew/" + name); shownPicture.preserveAspect = true; shownName.text = app.T("skill." + name); shownName.color = Color.Lerp(color, Color.white, .55f);
            // A band of light with streaks that rush through it.
            var at = ((RectTransform)shown.transform).anchoredPosition;
            for (int i = 0; i < 2; i++) { ref var band = ref air.Add(Fx.Ray, at, ShownFor, 0, 0, i == 0 ? new Color(color.r * .25f, color.g * .25f, color.b * .4f, .85f) : Alpha(color, .5f)); band.Angle = 90; band.SizeFrom = new Vector2(i == 0 ? 460 : 300, 1500); band.SizeTo = new Vector2(i == 0 ? 400 : 60, 1700); band.Cover = i == 0 ? 1 : .2f; band.FadeIn = .1f; band.FadeOut = .3f; }
            for (int i = 0; i < 12; i++) { ref var rush = ref air.Add(Fx.Ray, at + new Vector2(Random.Range(-700, -300), Random.Range(-80, 80)), Random.Range(.25f, .45f), 0, 0, Alpha(Color.Lerp(color, Color.white, Random.value * .6f), .8f), i * .035f); rush.Speed = new Vector2(Random.Range(2200, 3800), 0); rush.Along = true; rush.SizeFrom = rush.SizeTo = new Vector2(Random.Range(6, 18), Random.Range(180, 420)); }
        }

        void SkillFrame(float quick)
        {
            if (shownLeft > 0)
            {
                shownLeft -= quick; float t = 1 - Mathf.Clamp01(shownLeft / ShownFor), come = Motion.Out(Mathf.Clamp01(t * 5)), go = Mathf.Clamp01((t - .8f) * 5);
                shown.alpha = Mathf.Min(come, 1 - go); shownPicture.rectTransform.anchoredPosition = new Vector2(-460 + come * 250 + t * 26 + go * 200, -78); shownName.rectTransform.anchoredPosition = new Vector2(420 - come * 300 - t * 20, 0);
                if (shownLeft <= 0) shown.gameObject.SetActive(false);
            }
            for (int i = 0; i < moments.Count; i++)
            {
                var one = moments[i]; one.Left -= quick; moments[i] = one;
                if (one.Left > 0) continue;
                moments.RemoveAt(i--); Peak(one);
            }
        }

        void Soon(float wait, CrewPattern of, int number = 0, float x = 0) => moments.Add(new Moment { Left = wait, Of = of, Number = number, X = x });

        void Seal(Color color, float size, float life = 1.25f)
        {
            ref var seal = ref ground.Add(Fx.Seal, BoatPlace, life, size * .3f, size, color); seal.Spin = 80; seal.Cover = .8f; seal.FadeIn = .12f; seal.FadeOut = .45f;
            ref var back = ref ground.Add(Fx.Seal, BoatPlace, life * .9f, size * .2f, size * .62f, Alpha(color, .7f), .05f); back.Spin = -140; back.Cover = .8f; back.FadeOut = .45f;
        }

        void Skill(Happening one)
        {
            var pattern = app.Session.Tables.Crew(one.Name).Pattern; var color = ColorOf(pattern); float middle = (BoatHeight + Top) / 2; var night = new Color(0, .01f, .05f);
            kick[one.Source] = 1; Seal(color, 540);
            ref var swirl = ref ground.Add(Fx.Swirl, BoatPlace, .46f, 620, 90, color); swirl.Spin = 700; swirl.Quick = false; swirl.FadeIn = .3f; swirl.FadeOut = .2f;
            switch (pattern)
            {
                case CrewPattern.beam:
                    // The lantern opens like a flower, then the whole lane is light.
                    var at = Lantern(one.Source); all = .36f; allBy = Blow.Pillar; Soon(all, pattern, 0, LaneX(one.Target)); Dark(1.2f, .55f, night);
                    GatherLight(at, 22, 280, all, 260, Amber);
                    ref var lotus = ref air.Add(Fx.Lotus, at + new Vector2(0, 8), all + .34f, 40, 280, new Color(1, .72f, .35f, .9f)); lotus.Pivot = new Vector2(.5f, .2f); lotus.FadeIn = .2f; lotus.FadeOut = .5f; break;
                case CrewPattern.net:
                    // A net as wide as the river comes down.
                    all = .44f; allBy = Blow.Net; Soon(all, pattern); Dark(1.1f, .4f, new Color(0, .05f, .1f));
                    ref var net = ref air.Add(Fx.Net, new Vector2(0, middle + 60), 1.05f, 1900, 860, new Color(1, 1, 1, .95f)); net.Cover = 1; net.Spin = 50; net.FadeIn = .12f; net.FadeOut = .35f;
                    ref var shine = ref air.Add(Fx.Net, new Vector2(0, middle + 60), .8f, 1960, 880, Alpha(Tide, .5f)); shine.Cover = 0; shine.Spin = 50; break;
                case CrewPattern.arrows:
                    // The arrows go up together and come down one by one.
                    rain = 0; Dark(1.3f, .45f, new Color(0, .06f, .06f)); var hand = Hand(one.Source);
                    ref var bow = ref air.Add(Fx.Slash, hand + new Vector2(0, 30), .4f, 120, 420, Gale); bow.FadeIn = 0;
                    for (int i = 0; i < 12; i++) Arrow(hand, new Vector2(Random.Range(-300, 300), Top + 260), .24f, i * .014f, 90);
                    air.Add(Fx.Burst, hand, .26f, 90, 380, Alpha(Gale, .9f)); break;
                case CrewPattern.drum:
                    // Three beats, each wider than the one before.
                    all = .4f; allBy = Blow.Drum; Dark(1, .4f, new Color(.08f, .01f, 0)); for (int i = 0; i < 3; i++) Soon(.02f + i * .19f, pattern, i); break;
                case CrewPattern.herbs: Soon(.16f, pattern); break;
                case CrewPattern.guard:
                    ref var wall = ref air.Add(Fx.Stone, BoatPlace, .3f, 900, 330, new Color(1, 1, 1, .95f)); wall.Cover = 1; wall.FadeIn = .3f; wall.FadeOut = .1f; wall.Spin = 260; Soon(.24f, pattern); break;
                case CrewPattern.swarm:
                    all = .46f; allBy = Blow.Swarm; Soon(all, pattern); Dark(1.5f, .5f, night);
                    for (int i = 0; i < 26; i++) Firefly(BoatPlace, new Vector2(Random.Range(-310, 310), Random.Range(BoatHeight + 120, Top)), Random.Range(.5f, 1), Random.Range(140, 420) * (i % 2 == 0 ? 1 : -1), Random.Range(38, 58), i * .012f);
                    ref var storm = ref ground.Add(Fx.Swirl, new Vector2(0, middle), 1.2f, 240, 1250, Alpha(Fire, .7f)); storm.Spin = 260; storm.FadeIn = .2f; break;
                case CrewPattern.mark:
                    // A great eye opens over the river.
                    all = .5f; allBy = Blow.Eye; Soon(all, pattern); Dark(1.5f, .62f, new Color(.05f, 0, .12f)); var sky = new Vector2(0, middle + 120);
                    ref var iris = ref air.Add(Fx.Eye, sky, 1.25f, 80, 640, Color.white); iris.Cover = 1; iris.FadeIn = .1f; iris.FadeOut = .3f; iris.SizeFrom.y = 6;
                    ref var veil = ref ground.Add(Fx.Swirl, sky, 1.3f, 300, 1150, Alpha(Violet, .7f)); veil.Spin = -220; veil.FadeIn = .2f; GatherLight(sky, 18, 420, all, 320, Violet); break;
            }
        }

        // What a skill gathered for.
        void Peak(Moment one)
        {
            float middle = (BoatHeight + Top) / 2; var center = new Vector2(0, middle);
            switch (one.Of)
            {
                case CrewPattern.beam: Pillar(one.X); break;
                case CrewPattern.net:
                    Slam(Tide, 1.1f, .06f); Wave(Fx.Vortex, center, 1.3f, 420, 1050, new Color(.6f, .95f, 1, .8f), 1, 0, 130); Wave(Fx.Foam, center, .9f, 300, 1350, Foam, 1); Wave(Fx.Shock, center, .6f, 260, 1400, Alpha(Tide, .8f));
                    for (int i = 0; i < 9; i++) { var at = new Vector2(Random.Range(-290, 290), Random.Range(BoatHeight + 120, Top - 60)); Water(i % 3 == 0 ? Fx.Column : Fx.CrownTall, at, Random.Range(.45f, .7f), 110, Random.Range(210, 340), i * .02f); }
                    for (int i = 0; i < 10; i++) Drop(new Vector2(Random.Range(-280, 280), middle + Random.Range(-160, 160)), 0); break;
                case CrewPattern.drum:
                    float wide = 1 + one.Number * .55f; bool last = one.Number == 2; Slam(Beat, last ? 1.35f : .55f, last ? .08f : .03f); var drum = BoatPlace + new Vector2(0, 40);
                    Wave(Fx.Shock, drum, .6f, 160, 900 * wide, Alpha(Beat, .95f)); Wave(Fx.Ring, drum, .5f, 120, 760 * wide, new Color(1, .7f, .4f, .8f)); Wave(Fx.Crack, drum, .7f, 260, 520 * wide, new Color(1, .4f, .12f, .8f)); Wave(Fx.Foam, drum, .8f, 200, 640 * wide, Foam, .9f);
                    air.Add(Fx.Burst, drum, .3f, 160, 420 * wide, new Color(1, .55f, .25f, .5f)).Angle = Random.Range(0, 90);
                    for (int lane = 0; lane < 3; lane++) for (int i = 0; i < 2; i++) { ref var arcs = ref air.Fly(Fx.Waves, new Vector2(LaneX(lane), BoatHeight + 60), new Vector2(LaneX(lane), Top), .34f, 0, 120, 260, Alpha(Beat, .95f - i * .35f), i * .05f); arcs.Angle = 180; }
                    Chips(drum, Beat, last ? 16 : 7, 1300, 80, 90, 90, 300); break;
                case CrewPattern.herbs:
                    Slam(Leaf, .5f); ref var lotus = ref air.Add(Fx.Lotus, BoatPlace - new Vector2(0, 60), 1.1f, 160, 620, Alpha(Leaf, .85f)); lotus.Pivot = new Vector2(.5f, .2f); lotus.FadeOut = .5f;
                    Shaft(BoatPlace - new Vector2(0, 90), 620, Alpha(Leaf, .55f), 330, 200, 1); Shaft(BoatPlace - new Vector2(0, 90), 620, new Color(.9f, 1, .7f, .7f), 130, 50, .8f); Wave(Fx.Shock, BoatPlace, .7f, 160, 720, Leaf); Wave(Fx.Foam, BoatPlace, .9f, 180, 520, new Color(.8f, 1, .8f), .8f);
                    for (int i = 0; i < 18; i++) { var foot = BoatPlace + new Vector2(Random.Range(-150, 150), Random.Range(-120, -20)); ref var leaf = ref air.Fly(Fx.Leaf, foot, foot + new Vector2(Random.Range(-60, 60), Random.Range(240, 430)), Random.Range(.7f, 1.2f), Random.Range(60, 170) * (i % 2 == 0 ? 1 : -1), 48, 30, Color.white, i * .025f); leaf.Cover = 1; leaf.Along = false; leaf.Spin = Random.Range(-420, 420); leaf.FadeOut = .35f; }
                    Embers(BoatPlace, new Vector2(150, 110), 16, Leaf, 330); break;
                case CrewPattern.guard:
                    Slam(Rock, .95f, .07f); jolt = Mathf.Max(jolt, .4f);
                    ref var stone = ref air.Add(Fx.Stone, BoatPlace, .75f, 330, 390, new Color(1, 1, 1, .9f)); stone.Cover = 1; stone.FadeIn = 0; stone.FadeOut = .9f;
                    Wave(Fx.Crack, BoatPlace, .7f, 300, 780, Alpha(Rock, .9f)); Wave(Fx.Shock, BoatPlace, .55f, 200, 900, Rock); Wave(Fx.Foam, BoatPlace, .9f, 220, 700, Foam, 1); air.Add(Fx.Flash, BoatPlace, .2f, 160, 420, Alpha(Rock, .7f)).Angle = 40; air.Add(Fx.Burst, BoatPlace, .3f, 200, 620, new Color(.8f, .9f, 1, .8f));
                    for (int i = 0; i < 7; i++) { var way = Way(i * 360f / 7 + 12); ref var piece = ref air.Add(Fx.Stone, BoatPlace + way * 90, 1.15f, 60, 84, Color.white, .05f); piece.Speed = way * 560; piece.Drag = 7; piece.Cover = 1; piece.Spin = 120; piece.FadeOut = .3f; }
                    Chips(BoatPlace, Rock, 12, 1100, 64, 90, 180, 400); break;
                case CrewPattern.swarm: Slam(Fire, .95f, .05f); Wave(Fx.Shock, center, .7f, 240, 1300, Alpha(Fire, .9f)); air.Add(Fx.Burst, center, .4f, 240, 900, Alpha(Fire, .7f)).Angle = 20; Embers(center, new Vector2(320, 340), 24, Fire, 160); break;
                case CrewPattern.mark:
                    var sky = center + new Vector2(0, 120); Slam(Violet, 1.1f, .07f); Wave(Fx.Shock, sky, .7f, 300, 1500, Violet); Wave(Fx.MistRing, sky, 1.1f, 320, 1300, new Color(.7f, .5f, 1, .8f), .7f);
                    air.Add(Fx.Crack, sky, .45f, 420, 1100, Alpha(Violet, .9f)).Angle = Random.Range(0, 360); air.Add(Fx.Crack, sky, .35f, 300, 820, new Color(.9f, .7f, 1, .5f), .06f).Angle = Random.Range(0, 360); air.Add(Fx.Burst, sky, .35f, 300, 800, new Color(.75f, .5f, 1, .4f)); break;
            }
        }

        void Drop(Vector2 at, float wait)
        {
            ref var drop = ref air.Add(Fx.Drops, at, Random.Range(.45f, .75f), Random.Range(60, 100), 60, Foam, wait); drop.Speed = Way(90 + Random.Range(-45, 45)) * Random.Range(400, 800); drop.Pull = new Vector2(0, -1700); drop.Angle = Random.Range(0, 360); drop.Cover = 1; drop.FadeIn = 0; drop.FadeOut = .3f;
        }

        void RainArrow(int number, int target, Vector2 at)
        {
            float wait = .3f + number * .042f; Arrow(at + new Vector2(170 + Random.Range(-40, 40), 820), at, .16f, wait, 130); Arrives(target, wait + .16f, Blow.Rain);
        }

        void Pillar(float x)
        {
            var from = new Vector2(x, BoatHeight + 20); float far = Top + 160 - from.y;
            Slam(new Color(1, .7f, .3f), 1.35f, .08f); jolt = Mathf.Max(jolt, .45f);
            Shaft(from, far, new Color(.95f, .32f, .04f, .5f), 540, 400, .9f); Shaft(from, far, new Color(1, .5f, .1f, .65f), 330, 210, .72f); Shaft(from, far, new Color(1, .78f, .36f, .85f), 170, 90, .58f); Shaft(from, far, new Color(1, .97f, .85f, .95f), 74, 24, .44f);
            air.Add(Fx.Burst, from, .36f, 240, 720, new Color(1, .75f, .35f, .8f)).Angle = Random.Range(0, 90);
            air.Add(Fx.Flash, from, .2f, 120, 300, new Color(1, .55f, .15f, .6f)).Angle = Random.Range(0, 360);
            Wave(Fx.Shock, from, .6f, 160, 980, new Color(1, .55f, .15f, .85f)); Wave(Fx.Ring, from, .42f, 120, 680, new Color(1, .8f, .45f, .6f), .4f, .05f); Wave(Fx.Foam, from - new Vector2(0, 40), .9f, 190, 640, Foam, .9f, 0, 30);
            for (int i = 0; i < 18; i++)
            {
                ref var run = ref air.Add(Fx.Comet, from + new Vector2(Random.Range(-110, 110), Random.Range(-20, 120)), Random.Range(.2f, .34f), Random.Range(120, 250), Random.Range(160, 280), new Color(1, .75f, .35f, i % 3 == 0 ? .8f : .5f), i * .026f);
                run.Speed = new Vector2(Random.Range(-60, 60), Random.Range(2300, 3600)); run.Along = true; run.FadeIn = .1f; run.FadeOut = .5f;
            }
            for (int i = 0; i < 16; i++)
            {
                // The light parts the water and leaves flames at its edges.
                float side = i % 2 == 0 ? 1 : -1, share = i / 16f; var at = new Vector2(x + side * Random.Range(88, 118), from.y + 40 + share * (far - 220));
                ref var flame = ref air.Add(Fx.Flame, at, Random.Range(.4f, .65f), 80, Random.Range(140, 220), new Color(1, i % 4 < 2 ? .6f : .42f, .12f, .85f), share * .16f); flame.Angle = -side * Random.Range(6, 24); flame.Speed = new Vector2(side * 90, 260); flame.Drag = 2;
                ref var water = ref ground.Add(Fx.Spray, at - new Vector2(0, 20), .55f, 80, 260, Foam, share * .16f); water.Angle = side > 0 ? 25 : 155; water.Cover = 1; water.Speed = new Vector2(side * 300, 60); water.Drag = 4; water.FadeIn = 0;
            }
            Embers(new Vector2(x, (from.y + Top) / 2), new Vector2(130, far * .4f), 26, Amber, 150);
            ref var after = ref ground.Add(Fx.Ray, from, 1.3f, 0, 0, new Color(1, .5f, .12f, .32f), .1f); after.Pivot = new Vector2(.5f, .08f); after.SizeFrom = new Vector2(520, far * 1.25f); after.SizeTo = new Vector2(360, far * 1.25f); after.FadeOut = .9f;
        }
    }
}
