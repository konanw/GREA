using System.Collections.Generic;
using Ferry.Battle;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // Draws a Voyage: the river, the ferry, the mist and every happening of the rules as light, splashes, numbers and sound. It only reads the battle.
    public sealed partial class RiverView : MonoBehaviour
    {
        public RawImage water; public RectTransform field, effects, boat, boatLook; public Image boatGlow, shieldRing, beam; public Image[] laneLights, laneWarnings, crew; public Text number; public Image ripple; public MistView mist; public FxLayer ground, air;
        public const float LaneWidth = 206, BoatHeight = 372;

        static readonly Color Amber = new Color(1f, .8f, .36f), Teal = new Color(.45f, .95f, .85f), Violet = new Color(.78f, .6f, 1f), Coral = new Color(1f, .45f, .36f), Pale = new Color(.8f, .95f, 1f);

        sealed class Note { public Text Text; public float Age, Life, Size; public Vector2 From; public Color Color; public Rect Room; public int Target = -1, Sum; public bool Critical; }

        readonly List<MistView> freeMists = new List<MistView>();
        readonly Dictionary<int, MistView> mists = new Dictionary<int, MistView>();
        readonly Dictionary<int, Vector2> places = new Dictionary<int, Vector2>();
        readonly Stack<Text> freeTexts = new Stack<Text>();
        readonly List<Note> notes = new List<Note>();
        readonly List<int> gone = new List<int>();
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
            foreach (var note in notes) Free(note);
            notes.Clear(); BeginEffects();
            mist.gameObject.SetActive(false); number.gameObject.SetActive(false); ripple.gameObject.SetActive(false);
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
            StepEffects();
            foreach (var one in happenings) if (!Waits(one)) Show(one, Blow.None);
        }

        void Show(Happening one, Blow by)
        {
            bool known = places.TryGetValue(one.Target, out var at);
            switch (one.Kind)
            {
                case Sight.Appear: Appears(one); break;
                case Sight.Shot: if (known) Shot(one, at); break;
                case Sight.Hit: if (known) { Struck(one, at, by); Number(one.Target, at, one.Value, false); app.Sounds.Play("hit"); } break;
                case Sight.Critical: if (known) { Struck(one, at, by); Number(one.Target, at, one.Value, true); app.Sounds.Play("critical"); } break;
                case Sight.Burn: if (known && one.Value > 0) Burns(at); break;
                case Sight.Parry: if (known) { Deflect(at); Parried(one.Target, at); app.Sounds.Play("parry"); } break;
                case Sight.Mark: if (known) Marked(one.Target, at); break;
                case Sight.Knock: if (known) Pushed(one.Target, at); break;
                case Sight.Fall: if (known) Fall(at, one); break;
                case Sight.Bite: Bite(LaneX(one.Source), one.Value); break;
                case Sight.Heal: Healed(one.Value); if (one.Value > 20) app.Sounds.Play("heal"); break;
                case Sight.Shield: Shielded(one.Value); app.Sounds.Play("shield"); break;
                case Sight.Revive: Rises(); app.Sounds.Play("heal"); break;
                case Sight.Skill: app.Sounds.Play("skill-" + app.Session.Tables.Crew(one.Name).Pattern); Announce(one.Name); Skill(one); break;
                case Sight.Warn: Warn(one); app.Sounds.Play("warning"); break;
                case Sight.Blow: Land(one.Target); break;
                case Sight.Phase: if (known) SecondPhase(at); app.Sounds.Play("boss"); break;
                case Sight.Boon: Blessed(BoonWindow.Tint(app.Session.Tables.Boon(one.Name).Tag), false); break;
                case Sight.Resonance: Blessed(BoonWindow.Tint((BoonTag)System.Enum.Parse(typeof(BoonTag), one.Name)), true); break;
            }
        }

        MistUnit Find(int id) { foreach (var one in voyage.Mists) if (one.Id == id) return one; return null; }
        MistView View(int id) => mists.TryGetValue(id, out var view) ? view : null;

        void Shot(Happening one, Vector2 at)
        {
            if (one.Name != null) CrewShot(one, at);
            else if (one.Source < 0) { beamLeft = .12f; beamTarget = one.Target; app.Sounds.Play("lamp"); LampHits(at); }
            else Leap(places.TryGetValue(one.Source, out var first) ? first : BoatPlace, at, one.Target);
        }

        void Fall(Vector2 at, Happening one)
        {
            bool boss = app.Session.Tables.Mist(one.Name).Trait == MistTrait.boss;
            if (boss) BossFalls(at, one.Target); else { ComeApart(one.Target, at); app.Sounds.Play("fall"); }
        }

        // ---- one frame ----

        Vector2 Place(MistUnit one) => new Vector2(LaneX(one.Lane) + (one.IsBoss ? 0 : (one.Id * 37 % 60) - 30), Mathf.Lerp(BoatHeight + 86, Top, one.Distance / (float)Voyage.Far));

        // pace: how fast the battle runs now, 0 while it stands still.
        public void Frame(float seconds, float pace)
        {
            float quick = seconds * Mathf.Clamp(pace, 1, 3);
            time += seconds; flow += seconds * pace * .05f; Effects(quick, seconds * pace);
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
            boat.anchoredPosition = new Vector2(boatX, BoatHeight + Mathf.Sin(time * 2) * 5 - jolt * 26 - sunk * 70); boat.localScale = Vector3.one * (1 - sunk * .28f);
            boatLook.localRotation = Quaternion.Euler(0, 0, Mathf.Clamp(-lean * .08f, -14, 14) + Mathf.Sin(time * 1.4f) * 1.2f + Mathf.Sin(time * 34) * jolt * 7 + sunk * 38);
            boatGlow.color = new Color(1, .78f, .35f, (.5f + .08f * Mathf.Sin(time * 5) + (beamLeft > 0 ? .2f : 0)) * (1 - sunk));
            shieldRing.color = new Color(.65f, .95f, 1, voyage.Shield > 0 ? .55f + .15f * Mathf.Sin(time * 4) : 0);

            foreach (var one in voyage.Mists)
            {
                if (!one.Alive || mists.ContainsKey(one.Id)) continue;
                MistView view;
                if (freeMists.Count > 0) { view = freeMists[freeMists.Count - 1]; freeMists.RemoveAt(freeMists.Count - 1); } else view = Instantiate(mist, field);
                view.Set(app, one); mists[one.Id] = view;
            }
            foreach (var pair in mists)
            {
                var view = pair.Value; bool known = places.TryGetValue(pair.Key, out var place);
                if (view.Unit.Alive) place = known ? Vector2.Lerp(place, Place(view.Unit), 1 - Mathf.Exp(-seconds * 18)) : Place(view.Unit);
                places[pair.Key] = place; view.Show(place, quick, time);
                if (view.Gone) gone.Add(pair.Key);
            }
            foreach (int id in gone) { mists[id].gameObject.SetActive(false); freeMists.Add(mists[id]); mists.Remove(id); places.Remove(id); }
            gone.Clear();
            SortByDepth();

            beamLeft -= seconds;
            float reach = beamLeft > 0 && places.TryGetValue(beamTarget, out var struck) ? struck.y - BoatHeight : Top - BoatHeight;
            beam.rectTransform.anchoredPosition = new Vector2(boatX, BoatHeight + 30); beam.rectTransform.sizeDelta = new Vector2(150, Mathf.Max(90, reach));
            beam.color = new Color(1, .84f, .45f, (beamLeft > 0 ? .75f : .16f) * (1 - sunk));
            warnLeft -= seconds * pace; if (warnLeft <= 0) warnLanes = 0;
            for (int i = 0; i < 3; i++)
            {
                laneLights[i].color = new Color(1, .86f, .5f, Mathf.MoveTowards(laneLights[i].color.a, voyage.Lane == i ? .13f : 0, seconds));
                bool warned = (warnLanes >> i & 1) != 0;
                laneWarnings[i].color = new Color(1, .25f, .2f, warned ? .1f + .05f * Mathf.Sin(time * 14) : 0);
            }
            shake = Mathf.MoveTowards(shake, 0, seconds * 2.6f);
            field.anchoredPosition = effects.anchoredPosition = shake > 0 ? Random.insideUnitCircle * shake * 14 : Vector2.zero;
            transform.localScale = Vector3.one * (1 + punch * .045f);
            Notes(seconds);
        }

        void SortByDepth()
        {
            // Nearer mist covers farther mist.
            var ordered = new List<MistView>(mists.Values); ordered.Sort((a, b) => places[b.Id].y.CompareTo(places[a.Id].y));
            for (int i = 0; i < ordered.Count; i++) if (ordered[i].transform.GetSiblingIndex() != i) ordered[i].transform.SetSiblingIndex(i);
        }

        // ---- numbers and words ----

        const float Rise = 74, Together = .25f;

        // Hits on one mist that follow each other closely count up in one number, critical hits in another one.
        void Number(int target, Vector2 at, int value, bool critical)
        {
            if (value <= 0) return;
            var last = notes.Find(one => one.Target == target && one.Sum > 0 && one.Critical == critical && one.Age < Together);
            if (last != null) { last.Sum += value; last.Text.text = last.Sum.ToString(); return; }
            if (!critical && notes.Count > 60) return;
            var made = Word(at + new Vector2(0, 26), value.ToString(), critical ? Amber : Color.white, critical ? 1.3f : .8f, false, 1);
            if (made != null) { made.Target = target; made.Sum = value; made.Critical = critical; }
        }

        // One mist parries many blows in a row: the word is said once.
        void Parried(int target, Vector2 at)
        {
            if (notes.Exists(one => one.Target == target && one.Sum == 0)) return;
            var made = Word(at, app.T("battle.parry"), Pale, always: false);
            if (made != null) made.Target = target;
        }

        // A short text that rises and fades. It starts beside the texts that are on their way already, never on them; one that finds no room and does not
        // matter much is left out. more: letters that may still be added.
        Note Word(Vector2 at, string words, Color color, float size = 1.1f, bool always = true, int more = 0)
        {
            var taken = new List<Rect>(); foreach (var one in notes) taken.Add(one.Room);
            var room = TextRoom.Find(at, new Vector2(24 * size * (words.Length + more) + 10, 46 * size + Rise), ((RectTransform)transform).rect.width / 2, taken, out bool free);
            if (!free && !always) return null;
            var text = freeTexts.Count > 0 ? freeTexts.Pop() : Instantiate(number, effects);
            text.text = words; text.gameObject.SetActive(true); text.transform.SetAsLastSibling(); text.rectTransform.localRotation = Quaternion.identity;
            var note = new Note { Text = text, From = new Vector2(room.center.x, room.yMin + 23 * size), Color = color, Size = size, Life = size > 1.2f ? .8f : .62f, Room = room };
            notes.Add(note); Move(note);
            return note;
        }

        void Notes(float seconds)
        {
            for (int i = notes.Count - 1; i >= 0; i--)
            {
                var one = notes[i]; one.Age += seconds;
                if (one.Age < one.Life) { Move(one); continue; }
                Free(one); notes.RemoveAt(i);
            }
        }

        static void Move(Note one)
        {
            float t = Mathf.Clamp01(one.Age / one.Life);
            one.Text.rectTransform.anchoredPosition = one.From + new Vector2(0, Rise * Motion.Out(t));
            // A big number comes down on its place like a stamp.
            one.Text.rectTransform.localScale = Vector3.one * one.Size * Mathf.LerpUnclamped(one.Size > 1.2f ? 2.1f : 1.25f, 1, Motion.Back(Mathf.Clamp01(one.Age / .13f)));
            var color = one.Color; color.a *= Mathf.Clamp01((1 - t) * 3); one.Text.color = color;
        }

        void Free(Note one) { one.Text.gameObject.SetActive(false); freeTexts.Push(one.Text); }
    }
}
