using Ferry.Battle;
using UnityEngine;

namespace Ferry.Presentation
{
    // What happens to the ferry itself, and how a battle ends.
    public sealed partial class RiverView
    {
        static readonly Color[] Festive = { new Color(1, .72f, .25f), new Color(.45f, 1, .85f), new Color(.85f, .6f, 1), new Color(1, .5f, .45f), new Color(1, .95f, .5f) };
        float sunk, party; bool sinking;

        void BeginMoments() { sunk = party = 0; sinking = false; transform.localScale = Vector3.one; }

        void MomentsFrame(float quick)
        {
            sunk = Mathf.MoveTowards(sunk, sinking ? 1 : 0, quick * (sinking ? .8f : 3));
            if (sinking && sunk < 1 && Random.value < quick * 14) { ref var foam = ref air.Add(Fx.CrownSmall, BoatPlace + new Vector2(Random.Range(-90, 90), Random.Range(-90, 60)), .5f, 60, 150, Foam); foam.Cover = 1; }
            if (party <= 0) return;
            float before = party; party -= quick;
            if ((int)(before / .14f) != (int)(party / .14f)) Firework(air, new Vector2(Random.Range(-270, 270), Random.Range(620, 1080)), Festive[Random.Range(0, Festive.Length)], Random.Range(1.2f, 1.9f));
        }

        // Also used over the windows.
        public static void Firework(FxLayer layer, Vector2 at, Color color, float size)
        {
            layer.Add(Fx.Burst, at, .4f, 90 * size, 380 * size, color).Angle = Random.Range(0, 90); layer.Add(Fx.Shock, at, .5f, 60 * size, 330 * size, Alpha(color, .8f)).Angle = Random.Range(0, 360); layer.Add(Fx.Glow, at, .4f, 200 * size, 520 * size, Alpha(color, .5f));
            for (int i = 0; i < 18; i++)
            {
                ref var one = ref layer.Add(Fx.Ray, at, Random.Range(.6f, 1), 0, 0, i % 4 == 0 ? Cream : color); one.SizeFrom = new Vector2(20, 64) * size; one.SizeTo = new Vector2(4, 16) * size;
                one.Speed = Way(i * 20 + Random.Range(-8, 8)) * Random.Range(500, 760) * size; one.Drag = 3; one.Pull = new Vector2(0, -420); one.Along = true; one.FadeIn = 0;
                if (i % 2 == 0) { ref var star = ref layer.Add(Fx.Spark, at, Random.Range(.8f, 1.2f), 50 * size, 10, color, .1f); star.Speed = one.Speed * .8f; star.Drag = 3; star.Pull = new Vector2(0, -260); }
            }
        }

        // The far bank: the freed lights rise and the river celebrates.
        public void Cheers()
        {
            if (party > 0) return;
            party = 1.7f; app.Sounds.Play("firework"); Slam(Amber, .9f); Seal(Amber, 620, 1.7f); Embers(new Vector2(0, 700), new Vector2(330, 420), 40, Fire, 240);
            for (int i = 0; i < 12; i++) Firefly(BoatPlace, new Vector2(Random.Range(-330, 330), Random.Range(800, 1300)), Random.Range(.9f, 1.5f), Random.Range(-260, 260), 48, i * .06f);
        }

        public void Sinks()
        {
            if (sinking) return;
            sinking = true; app.Sounds.Play("sink"); Slam(Coral, 1.2f, .1f); jolt = 1; Splinters(BoatPlace, 16); Dark(2.2f, .55f, new Color(.06f, 0, .04f));
            Wave(Fx.Vortex, BoatPlace, 2.4f, 620, 340, Foam, 1, 0, 240); Wave(Fx.Foam, BoatPlace, 1.1f, 160, 720, Foam, 1); Water(Fx.Column, BoatPlace - new Vector2(0, 60), .8f, 240, 520); Water(Fx.CrownTall, BoatPlace - new Vector2(0, 60), .7f, 220, 480, .06f);
            for (int i = 0; i < 6; i++) { ref var smoke = ref air.Add(AnyPuff, BoatPlace + new Vector2(Random.Range(-70, 70), 40), Random.Range(1, 1.7f), 90, 230, new Color(.2f, .2f, .3f, .75f), i * .12f); smoke.Cover = 1; smoke.Speed = new Vector2(Random.Range(-40, 40), 150); smoke.Spin = Random.Range(-40, 40); }
        }

        // The lamp is lit again and throws the mist back.
        void Rises()
        {
            sinking = false; Slam(Amber, 1.4f, .1f); Seal(Amber, 700, 1.6f); var foot = BoatPlace - new Vector2(0, 80); float far = Top + 200 - foot.y;
            Shaft(foot, far, new Color(1, .5f, .1f, .5f), 420, 260, 1.1f); Shaft(foot, far, new Color(1, .82f, .45f, .8f), 170, 60, .9f);
            for (int i = 0; i < 3; i++) Wave(Fx.Shock, BoatPlace, .8f, 160, 1300 + i * 200, new Color(1, .65f, .25f, .9f), .4f, i * .13f);
            Wave(Fx.Foam, BoatPlace, 1, 180, 1200, Foam, 1); Wave(Fx.Swirl, BoatPlace, 1, 200, 900, Gold, .4f, 0, 300);
            ref var lotus = ref air.Add(Fx.Lotus, foot, 1.2f, 160, 640, new Color(1, .75f, .4f, .9f)); lotus.Pivot = new Vector2(.5f, .2f); Embers(BoatPlace, new Vector2(200, 140), 30, Amber, 420);
        }

        void Healed(int value)
        {
            if (value > 3) Word(BoatPlace + new Vector2(0, 120), "+" + value, new Color(.55f, 1, .6f));
            Embers(BoatPlace, new Vector2(80, 70), value > 20 ? 8 : 3, Leaf, 240);
            if (value <= 20) return;
            Wave(Fx.Ring, BoatPlace, .6f, 120, 360, Alpha(Leaf, .8f)); ref var glow = ref air.Add(Fx.Glow, BoatPlace, .5f, 200, 420, Alpha(Leaf, .4f)); glow.FadeIn = .2f;
            for (int i = 0; i < 5; i++) { var foot = BoatPlace + new Vector2(Random.Range(-90, 90), -40); ref var leaf = ref air.Fly(Fx.Leaf, foot, foot + new Vector2(0, 220), .8f, Random.Range(-90, 90), 36, 24, Color.white, i * .05f); leaf.Cover = 1; leaf.Along = false; leaf.Spin = 300; leaf.FadeOut = .4f; }
        }

        void Shielded(int value)
        {
            Wave(Fx.Ring, BoatPlace, .45f, 420, 260, Rock); ref var stone = ref air.Add(Fx.Stone, BoatPlace, .4f, 330, 250, new Color(1, 1, 1, .5f)); stone.Cover = 1; stone.Spin = 60; Chips(BoatPlace, Rock, 5, 620, 44, 90, 180, 200);
        }

        // A boon settles on the ferry; two or more of a kind answer each other much louder.
        void Blessed(Color color, bool resonance)
        {
            Seal(color, resonance ? 760 : 460, resonance ? 1.6f : 1); GatherLight(BoatPlace, resonance ? 26 : 14, resonance ? 420 : 260, .3f, 220, color);
            Wave(Fx.Shock, BoatPlace, .7f, 140, resonance ? 1300 : 640, color, .4f, .28f); Embers(BoatPlace, new Vector2(130, 100), resonance ? 26 : 12, color, 320);
            Shaft(BoatPlace - new Vector2(0, 80), resonance ? 1100 : 560, Alpha(color, .6f), resonance ? 300 : 180, 90, .8f, .28f); Shaft(BoatPlace - new Vector2(0, 80), resonance ? 1100 : 560, Alpha(Color.Lerp(color, Color.white, .7f), .8f), 70, 20, .6f, .28f);
            if (!resonance) return;
            Slam(color, .8f); ref var swirl = ref ground.Add(Fx.Swirl, BoatPlace, 1.3f, 200, 1100, Alpha(color, .8f)); swirl.Spin = 280; Firework(air, BoatPlace + new Vector2(0, 260), color, 1.1f);
        }
    }
}
