using System.Collections.Generic;
using Ferry.Battle;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // Draws a Voyage: the river, the ferry, the mist and every happening of the rules as light, splashes, numbers and sound. It only reads the battle.
    public sealed class RiverView : MonoBehaviour
    {
        public RawImage water; public RectTransform field, effects, boat, boatLook; public Image boatGlow, shieldRing, beam; public Image[] laneLights, laneWarnings, crew; public Text number; public Image effect, ripple; public MistView mist;
        public const float LaneWidth = 206, BoatHeight = 372;

        static readonly Color Amber = new Color(1f, .8f, .36f), Teal = new Color(.45f, .95f, .85f), Violet = new Color(.78f, .6f, 1f), Coral = new Color(1f, .45f, .36f), Pale = new Color(.8f, .95f, 1f);

        sealed class Spark { public RectTransform Rect; public Graphic Graphic; public float Age, Life, SizeFrom, SizeTo, Bend; public Vector2 From, To; public Color Color; public System.Action Done; public bool Aim; public Rect Room; public int Target, Sum; }

        readonly List<MistView> freeMists = new List<MistView>();
        readonly Dictionary<int, MistView> mists = new Dictionary<int, MistView>();
        readonly Dictionary<int, Vector2> places = new Dictionary<int, Vector2>();
        readonly Stack<Image> freeImages = new Stack<Image>(); readonly Stack<Text> freeTexts = new Stack<Text>();
        readonly List<Spark> sparks = new List<Spark>();
        readonly List<Image> ripples = new List<Image>(); readonly List<float> rippleSpeeds = new List<float>();
        App app; Voyage voyage;
        float flow, boatX, shake, beamLeft, time, warnLeft; int beamTarget, warnLanes;

        public Vector2 BoatPlace => new Vector2(boatX, BoatHeight);
        float Top => ((RectTransform)transform).rect.height - 236;
        static float LaneX(int lane) => (lane - 1) * LaneWidth;

        public void Begin(App owner, Voyage battle, int chapter)
        {
            app = owner; voyage = battle;
            foreach (var pair in mists) { pair.Value.gameObject.SetActive(false); freeMists.Add(pair.Value); }
            mists.Clear(); places.Clear();
            foreach (var spark in sparks) Free(spark);
            sparks.Clear();
            mist.gameObject.SetActive(false); number.gameObject.SetActive(false); effect.gameObject.SetActive(false); ripple.gameObject.SetActive(false);
            water.texture = app.Content.Picture("Backgrounds/river-" + chapter).texture;
            boatX = LaneX(voyage.Lane); shake = beamLeft = warnLeft = 0; warnLanes = 0;
            for (int i = 0; i < crew.Length; i++) crew[i].sprite = app.Content.Picture("Crew/" + voyage.Crew[i].Record.Id + "-back");
            while (ripples.Count < 22)
            {
                var one = Instantiate(ripple, ripple.transform.parent); one.gameObject.SetActive(true); ripples.Add(one); rippleSpeeds.Add(Random.Range(150f, 240f));
                one.rectTransform.sizeDelta = new Vector2(Random.Range(40, 130), Random.Range(5, 9)); one.color = new Color(.75f, 1, .97f, Random.Range(.08f, .26f));
                one.rectTransform.anchoredPosition = new Vector2(Random.Range(-290, 290), Random.Range(0, 1600));
            }
        }

        // ---- what happened in one step of the rules ----

        public void Take(IReadOnlyList<Happening> happenings)
        {
            foreach (var one in happenings)
            {
                var at = places.TryGetValue(one.Target, out var place) ? place : BoatPlace;
                switch (one.Kind)
                {
                    case Sight.Appear: var unit = Find(one.Target); if (unit != null) { places[one.Target] = Place(unit); if (unit.IsBoss) app.Sounds.Play("boss"); } break;
                    case Sight.Shot: Shot(one, at); break;
                    case Sight.Hit: View(one.Target)?.Hit(false); Number(one.Target, at, one.Value, false); app.Sounds.Play("hit"); break;
                    case Sight.Critical: View(one.Target)?.Hit(true); Number(one.Target, at, one.Value, true); Burst(at, "spark", Amber, 3, 70, 46); app.Sounds.Play("critical"); break;
                    case Sight.Burn: if (one.Value > 0) Drift(at, "glow", Coral, 46, .5f); break;
                    case Sight.Parry: Ring(at, Pale, 60, 130, .25f); Word(at, app.T("battle.parry"), Pale); app.Sounds.Play("parry"); break;
                    case Sight.Mark: Ring(at, Violet, 150, 70, .4f); break;
                    case Sight.Knock: Ring(at, Pale, 40, 120, .25f); break;
                    case Sight.Fall: Fall(at, one); break;
                    case Sight.Bite: Bite(LaneX(one.Source), one.Value); break;
                    case Sight.Heal: if (one.Value > 3) Word(BoatPlace + new Vector2(0, 120), "+" + one.Value, new Color(.55f, 1, .6f)); Burst(BoatPlace, "spark", new Color(.55f, 1, .6f), 3, 80, 34); if (one.Value > 20) app.Sounds.Play("heal"); break;
                    case Sight.Shield: Ring(BoatPlace, Pale, 120, 260, .4f); app.Sounds.Play("shield"); break;
                    case Sight.Revive: for (int i = 0; i < 3; i++) Spawn("ring", BoatPlace, BoatPlace, Amber, 100, 900 + i * 300, .6f + i * .2f); shake = .6f; app.Sounds.Play("heal"); break;
                    case Sight.Skill: Skill(one); break;
                    case Sight.Warn: warnLanes = one.Target; warnLeft = one.Value / 20f; app.Sounds.Play("warning"); break;
                    case Sight.Blow: Blow(one.Target); break;
                    case Sight.Phase: Ring(at, Violet, 200, 900, .8f); shake = 1; app.Sounds.Play("boss"); break;
                    case Sight.Boon: Ring(BoatPlace, Amber, 80, 420, .6f); Burst(BoatPlace, "spark", Amber, 12, 200, 50); break;
                }
            }
        }

        MistUnit Find(int id) { foreach (var one in voyage.Mists) if (one.Id == id) return one; return null; }
        MistView View(int id) => mists.TryGetValue(id, out var view) ? view : null;

        void Shot(Happening one, Vector2 at)
        {
            if (one.Source < 0 && one.Name == null) { beamLeft = .12f; beamTarget = one.Target; app.Sounds.Play("lamp"); Spawn("glow", at, at, Amber, 90, 20, .16f); return; }
            if (one.Name == null) { var from = places.TryGetValue(one.Source, out var first) ? first : BoatPlace; Spawn("streak", from, at, Amber, 60, 60, .12f, aim: true); return; }
            var start = BoatPlace + new Vector2((one.Source - 1) * 46, -10);
            switch (app.Session.Tables.Crew(one.Name).Pattern)
            {
                case CrewPattern.arrows: Spawn("streak", start, at, Teal, 74, 74, .16f, aim: true); break;
                case CrewPattern.beam: Spawn("streak", start, at, Amber, 110, 90, .14f, aim: true); break;
                case CrewPattern.net: Spawn("ring", start, at, Teal, 30, 120, .24f); break;
                case CrewPattern.drum: Spawn("ring", start, at, Amber, 60, 130, .2f); break;
                case CrewPattern.swarm: Spawn("glow", start, at, new Color(1, .95f, .45f), 34, 26, .34f, bend: Random.Range(-120, 120)); break;
                default: Spawn("glow", start, at, Violet, 60, 90, .26f, bend: 60); break;
            }
        }

        void Fall(Vector2 at, Happening one)
        {
            bool boss = app.Session.Tables.Mist(one.Name).Trait == MistTrait.boss;
            for (int i = 0; i < (boss ? 14 : 5); i++)
            {
                var way = Quaternion.Euler(0, 0, Random.Range(0, 360)) * Vector2.up * Random.Range(30, boss ? 260 : 80);
                Spawn("puff", at, at + (Vector2)way + new Vector2(0, 26), new Color(.85f, .95f, 1, .6f), boss ? 150 : 64, boss ? 260 : 110, Random.Range(.35f, boss ? 1.1f : .6f));
            }
            // A firefly is set free and flies to the lamp.
            if (Random.value < .55f || boss) Spawn("glow", at, BoatPlace + new Vector2(0, 40), new Color(1, .93f, .45f), 40, 22, .75f, bend: Random.Range(-160, 160));
            if (boss) { shake = 1.4f; Ring(at, Amber, 100, 1200, 1); app.Sounds.Play("boss"); } else app.Sounds.Play("fall");
        }

        void Bite(float x, int amount)
        {
            shake = Mathf.Max(shake, .8f);
            var at = new Vector2(x, BoatHeight + 30);
            Ring(at, Coral, 60, 260, .35f); Burst(at, "puff", Coral, 5, 90, 90); Word(at + new Vector2(0, 70), "-" + amount, Coral); app.Sounds.Play("bite");
        }

        void Blow(int lanes)
        {
            warnLanes = 0; shake = 1.1f; app.Sounds.Play("bite");
            for (int lane = 0; lane < 3; lane++)
                if ((lanes >> lane & 1) != 0) for (int i = 0; i < 7; i++) { var at = new Vector2(LaneX(lane) + Random.Range(-70, 70), BoatHeight - 60 + i * 110); Spawn("puff", at, at + new Vector2(0, 60), Coral, 90, 200, .5f); }
        }

        void Skill(Happening one)
        {
            var record = app.Session.Tables.Crew(one.Name); float middle = (BoatHeight + Top) / 2;
            app.Sounds.Play("skill");
            switch (record.Pattern)
            {
                case CrewPattern.beam: for (int i = 0; i < 9; i++) Spawn("glow", BoatPlace, new Vector2(LaneX(one.Target), BoatHeight + (i + 1) * (Top - BoatHeight) / 9), Amber, 150, 320, .25f + i * .05f); shake = .5f; break;
                case CrewPattern.net: Spawn("ring", BoatPlace, new Vector2(0, middle), Teal, 120, 900, .7f); break;
                case CrewPattern.drum: for (int i = 0; i < 3; i++) Spawn("ring", BoatPlace, BoatPlace + new Vector2(0, 160 * i), Amber, 100, 800 + i * 200, .5f + i * .15f); shake = .7f; break;
                case CrewPattern.herbs: for (int i = 0; i < 12; i++) Drift(BoatPlace + Random.insideUnitCircle * 110, "spark", new Color(.5f, 1, .6f), 60, 1); break;
                case CrewPattern.guard: Ring(BoatPlace, Pale, 420, 230, .5f); break;
                case CrewPattern.swarm: for (int i = 0; i < 26; i++) Spawn("glow", BoatPlace, new Vector2(Random.Range(-310, 310), Random.Range(BoatHeight + 80, Top)), new Color(1, .93f, .45f), 26, 46, Random.Range(.5f, 1.1f), bend: Random.Range(-200, 200)); break;
                case CrewPattern.mark: Spawn("ring", new Vector2(0, middle), new Vector2(0, middle), Violet, 1300, 200, .7f); break;
            }
        }

        // ---- one frame ----

        Vector2 Place(MistUnit one) => new Vector2(LaneX(one.Lane) + (one.IsBoss ? 0 : (one.Id * 37 % 60) - 30), Mathf.Lerp(BoatHeight + 86, Top, one.Distance / (float)Voyage.Far));

        // pace: how fast the battle runs now, 0 while it stands still.
        public void Frame(float seconds, float pace)
        {
            time += seconds; flow += seconds * pace * .05f;
            var space = ((RectTransform)transform).rect; var texture = water.texture;
            float high = space.height / (space.width * texture.height / texture.width);
            water.uvRect = new Rect(0, flow, 1, high);
            for (int i = 0; i < ripples.Count; i++)
            {
                var rect = ripples[i].rectTransform; var at = rect.anchoredPosition; at.y -= seconds * rippleSpeeds[i] * Mathf.Max(.15f, pace);
                if (at.y < -20) at = new Vector2(Random.Range(-290, 290), space.height + Random.Range(10, 80));
                rect.anchoredPosition = at;
            }

            float wanted = LaneX(voyage.Lane), lean = wanted - boatX;
            boatX = Mathf.Lerp(boatX, wanted, 1 - Mathf.Exp(-seconds * 16));
            boat.anchoredPosition = new Vector2(boatX, BoatHeight + Mathf.Sin(time * 2) * 5);
            boatLook.localRotation = Quaternion.Euler(0, 0, Mathf.Clamp(-lean * .08f, -14, 14) + Mathf.Sin(time * 1.4f) * 1.2f);
            boatGlow.color = new Color(1, .78f, .35f, .5f + .08f * Mathf.Sin(time * 5) + (beamLeft > 0 ? .2f : 0));
            shieldRing.color = new Color(.65f, .95f, 1, voyage.Shield > 0 ? .55f + .15f * Mathf.Sin(time * 4) : 0);

            var seen = new HashSet<int>();
            foreach (var one in voyage.Mists)
            {
                if (!one.Alive) continue;
                seen.Add(one.Id);
                if (!mists.TryGetValue(one.Id, out var view))
                {
                    if (freeMists.Count > 0) { view = freeMists[freeMists.Count - 1]; freeMists.RemoveAt(freeMists.Count - 1); } else view = Instantiate(mist, field);
                    view.Set(app, one); mists[one.Id] = view;
                }
                var place = Place(one); if (places.TryGetValue(one.Id, out var last)) place = Vector2.Lerp(last, place, 1 - Mathf.Exp(-seconds * 18));
                places[one.Id] = place; view.Show(one, place, seconds, time);
            }
            var gone = new List<int>(); foreach (var pair in mists) if (!seen.Contains(pair.Key)) gone.Add(pair.Key);
            foreach (int id in gone) { mists[id].gameObject.SetActive(false); freeMists.Add(mists[id]); mists.Remove(id); places.Remove(id); }
            SortByDepth();

            beamLeft -= seconds;
            float reach = beamLeft > 0 && places.TryGetValue(beamTarget, out var struck) ? struck.y - BoatHeight : Top - BoatHeight;
            beam.rectTransform.anchoredPosition = new Vector2(boatX, BoatHeight + 30); beam.rectTransform.sizeDelta = new Vector2(150, Mathf.Max(90, reach));
            beam.color = new Color(1, .84f, .45f, beamLeft > 0 ? .75f : .16f);
            warnLeft -= seconds * pace; if (warnLeft <= 0) warnLanes = 0;
            for (int i = 0; i < 3; i++)
            {
                laneLights[i].color = new Color(1, .86f, .5f, Mathf.MoveTowards(laneLights[i].color.a, voyage.Lane == i ? .13f : 0, seconds));
                bool warned = (warnLanes >> i & 1) != 0;
                laneWarnings[i].color = new Color(1, .25f, .2f, warned ? .28f + .2f * Mathf.Sin(time * 16) : 0);
            }
            shake = Mathf.MoveTowards(shake, 0, seconds * 2.6f);
            field.anchoredPosition = effects.anchoredPosition = shake > 0 ? Random.insideUnitCircle * shake * 12 : Vector2.zero;
            Sparks(seconds);
        }

        void SortByDepth()
        {
            // Nearer mist covers farther mist.
            var ordered = new List<MistView>(mists.Values); ordered.Sort((a, b) => places[b.Id].y.CompareTo(places[a.Id].y));
            for (int i = 0; i < ordered.Count; i++) if (ordered[i].transform.GetSiblingIndex() != i) ordered[i].transform.SetSiblingIndex(i);
        }

        // ---- sparks and numbers ----

        void Spawn(string shape, Vector2 from, Vector2 to, Color color, float sizeFrom, float sizeTo, float life, float bend = 0, bool aim = false)
        {
            if (sparks.Count > 160) return;
            var image = freeImages.Count > 0 ? freeImages.Pop() : Instantiate(effect, effects);
            image.sprite = app.Content.Picture("Shapes/" + shape); image.gameObject.SetActive(true); image.transform.SetAsLastSibling();
            image.rectTransform.localRotation = aim ? Quaternion.FromToRotation(Vector3.up, to - from) : Quaternion.identity;
            Add(new Spark { Rect = image.rectTransform, Graphic = image, From = from, To = to, Color = color, SizeFrom = sizeFrom, SizeTo = sizeTo, Life = life, Bend = bend, Aim = aim });
        }

        void Add(Spark spark) { sparks.Add(spark); Move(spark); }
        void Ring(Vector2 at, Color color, float from, float to, float life) => Spawn("ring", at, at, color, from, to, life);
        void Drift(Vector2 at, string shape, Color color, float size, float life) => Spawn(shape, at, at + new Vector2(0, 90), color, size, size * .4f, life);
        void Burst(Vector2 at, string shape, Color color, int count, float far, float size) { for (int i = 0; i < count; i++) Spawn(shape, at, at + Random.insideUnitCircle.normalized * Random.Range(far * .5f, far), color, size, size * .3f, Random.Range(.25f, .5f)); }

        const float Rise = 74, Together = .25f;

        // Hits that follow each other closely count up in one number; a critical hit has its own.
        void Number(int target, Vector2 at, int value, bool critical)
        {
            if (value <= 0) return;
            if (!critical)
            {
                var last = sparks.Find(one => one.Target == target && one.Sum > 0 && one.Age < Together);
                if (last != null) { last.Sum += value; ((Text)last.Graphic).text = last.Sum.ToString(); return; }
                if (sparks.Count > 60) return;
            }
            var made = Word(at + new Vector2(0, 26), value.ToString(), critical ? Amber : Color.white, critical ? 1.3f : .8f, critical, critical ? 0 : 1);
            if (made != null && !critical) { made.Target = target; made.Sum = value; }
        }

        // A short text that rises and fades. It starts beside the texts that are on their way already, never on them; one that finds no room and does not
        // matter much is left out. more: letters that may still be added.
        Spark Word(Vector2 at, string words, Color color, float size = 1.1f, bool always = true, int more = 0)
        {
            var taken = new List<Rect>(); foreach (var one in sparks) if (one.Graphic is Text) taken.Add(one.Room);
            var room = TextRoom.Find(at, new Vector2(24 * size * (words.Length + more) + 10, 46 * size + Rise), ((RectTransform)transform).rect.width / 2, taken, out bool free);
            if (!free && !always) return null;
            var text = freeTexts.Count > 0 ? freeTexts.Pop() : Instantiate(number, effects);
            text.text = words; text.gameObject.SetActive(true); text.transform.SetAsLastSibling(); text.rectTransform.localRotation = Quaternion.identity;
            var from = new Vector2(room.center.x, room.yMin + 23 * size);
            var spark = new Spark { Rect = text.rectTransform, Graphic = text, From = from, To = from + new Vector2(0, Rise), Color = color, SizeFrom = -size * 1.25f, SizeTo = -size, Life = .62f, Room = room, Target = -1 };
            Add(spark);
            return spark;
        }

        void Sparks(float seconds)
        {
            for (int i = sparks.Count - 1; i >= 0; i--)
            {
                var one = sparks[i]; one.Age += seconds;
                if (one.Age < one.Life) { Move(one); continue; }
                Free(one); sparks.RemoveAt(i);
            }
        }

        static void Move(Spark one)
        {
            float t = Mathf.Clamp01(one.Age / one.Life), eased = one.SizeFrom < 0 ? Motion.Out(t) : t;
            var at = Vector2.Lerp(one.From, one.To, eased); at.x += Mathf.Sin(t * Mathf.PI) * one.Bend;
            one.Rect.anchoredPosition = at;
            if (one.SizeFrom < 0) one.Rect.localScale = Vector3.one * -Mathf.Lerp(one.SizeFrom, one.SizeTo, Mathf.Clamp01(t * 5));   // A text: scale instead of size.
            else { float size = Mathf.Lerp(one.SizeFrom, one.SizeTo, Motion.Out(t)); one.Rect.sizeDelta = one.Aim ? new Vector2(size * .3f, size * 1.5f) : Vector2.one * size; }
            var color = one.Color; color.a *= Mathf.Clamp01((1 - t) * (one.SizeFrom < 0 ? 3 : 1.6f)); one.Graphic.color = color;
        }

        void Free(Spark one) { one.Graphic.gameObject.SetActive(false); if (one.Graphic is Text text) freeTexts.Push(text); else freeImages.Push((Image)one.Graphic); }
    }
}
