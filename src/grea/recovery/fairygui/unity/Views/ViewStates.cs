using System;
using UnityEngine;
using UnityEngine.UI;
using TMPro;

namespace Game.Presentation
{
    /// <summary>Named states of a view. Each group has pages; choosing a page shows, moves, colors or relabels the objects set up for it.</summary>
    [DisallowMultipleComponent]
    public sealed class ViewStates : MonoBehaviour
    {
        public enum Kind { Position, Size, Look, Color, Text, Icon, FontSize }

        [Serializable]
        public sealed class Group
        {
            public string name;
            public string[] pages = Array.Empty<string>();
            public int page;
        }

        /// <summary>Shown only on some pages, of one group or of two combined.</summary>
        [Serializable]
        public sealed class Visibility
        {
            public GameObject target;
            public int first = -1;
            public bool[] firstPages = Array.Empty<bool>();
            public int second = -1;
            public bool[] secondPages = Array.Empty<bool>();
            public bool either;
        }

        /// <summary>One property with a value for every page of a group.</summary>
        [Serializable]
        public sealed class Change
        {
            public Component target;
            public int group;
            public Kind kind;
            public Vector4[] values = Array.Empty<Vector4>();
            public Color[] colors = Array.Empty<Color>();
            public string[] texts = Array.Empty<string>();
            public Sprite[] sprites = Array.Empty<Sprite>();
        }

        /// <summary>Plays an animation when a page is entered.</summary>
        [Serializable]
        public sealed class PageMotion
        {
            public int group;
            public int[] before = Array.Empty<int>();
            public int[] after = Array.Empty<int>();
            public ViewMotion motion;
            public string name;
            public int times = 1;
            public float delay;
            public bool stopOnExit;
        }

        /// <summary>Passes a page on to a group of this or another view.</summary>
        [Serializable]
        public sealed class PageLink
        {
            public int group;
            public int[] before = Array.Empty<int>();
            public int[] after = Array.Empty<int>();
            public ViewStates other;
            public int otherGroup;
            public int[] pages = Array.Empty<int>();
        }

        [SerializeField] Group[] groups = Array.Empty<Group>();
        [SerializeField] Visibility[] visibility = Array.Empty<Visibility>();
        [SerializeField] Change[] changes = Array.Empty<Change>();
        [SerializeField] PageMotion[] motions = Array.Empty<PageMotion>();
        [SerializeField] PageLink[] links = Array.Empty<PageLink>();

        /// <summary>Raised after a page changed, with the index of the group and of its new page.</summary>
        public event Action<int, int> PageChanged;

        public int GroupCount => groups.Length;
        public int IndexOf(string group) => Array.FindIndex(groups, entry => entry.name == group);
        public int PageOf(int group) => groups[group].page;
        public string PageName(int group) => groups[group].pages.Length == 0 ? "" : groups[group].pages[groups[group].page];

        public void SetPage(string group, string page)
        {
            var index = IndexOf(group);
            if (index >= 0) SetPage(index, Array.IndexOf(groups[index].pages, page));
        }

        public void SetPage(int group, int page)
        {
            if (group < 0 || group >= groups.Length || page < 0 || page >= groups[group].pages.Length || groups[group].page == page) return;
            var before = groups[group].page;
            groups[group].page = page;
            Apply(group);
            foreach (var link in links)
                if (link.group == group && link.other && Matches(link.before, before) && Matches(link.after, page) && page < link.pages.Length)
                    link.other.SetPage(link.otherGroup, link.pages[page]);
            foreach (var entry in motions)
            {
                if (entry.group != group || !entry.motion) continue;
                if (Matches(entry.before, before) && Matches(entry.after, page)) entry.motion.Play(entry.name, entry.times, entry.delay);
                else if (entry.stopOnExit && Matches(entry.after, before)) entry.motion.Stop(entry.name);
            }
            PageChanged?.Invoke(group, page);
        }

        /// <summary>Puts every object into the state of the current pages.</summary>
        public void ApplyAll()
        {
            for (var group = 0; group < groups.Length; group++) Apply(group);
        }

        static bool Matches(int[] pages, int page) => pages.Length == 0 || Array.IndexOf(pages, page) >= 0;
        bool On(int group, bool[] pages) => groups[group].page >= pages.Length || pages[groups[group].page];

        void Apply(int group)
        {
            var page = groups[group].page;
            foreach (var rule in visibility)
            {
                if (!rule.target || rule.first != group && rule.second != group) continue;
                var shown = rule.first < 0 || On(rule.first, rule.firstPages);
                if (rule.second >= 0) shown = rule.either ? shown || On(rule.second, rule.secondPages) : shown && On(rule.second, rule.secondPages);
                if (rule.target.activeSelf != shown) rule.target.SetActive(shown);
            }
            foreach (var change in changes)
                if (change.group == group && change.target) Apply(change, page);
        }

        static void Apply(Change change, int page)
        {
            var rect = change.target.transform as RectTransform;
            switch (change.kind)
            {
                case Kind.Position: rect.anchoredPosition = change.values[page]; break;
                case Kind.Size:
                    rect.sizeDelta = change.values[page];
                    rect.localScale = new Vector3(change.values[page].z, change.values[page].w, 1);
                    break;
                case Kind.Look:
                    var group = (CanvasGroup)change.target;
                    group.alpha = change.values[page].x;
                    group.blocksRaycasts = change.values[page].z > 0;
                    rect.localEulerAngles = new Vector3(0, 0, change.values[page].y);
                    if (group.TryGetComponent(out GrayEffect effect)) effect.Gray = change.values[page].w > 0;
                    break;
                case Kind.Color: ((Graphic)change.target).color = change.colors[page]; break;
                case Kind.Text: ((TMP_Text)change.target).text = change.texts[page]; break;
                case Kind.Icon: ((IconSlot)change.target).Show(change.sprites[page]); break;
                case Kind.FontSize: ((TMP_Text)change.target).fontSize = change.values[page].x; break;
            }
        }
    }
}
