using System;
using System.Collections.Generic;
using UnityEngine;

namespace Ferry.Presentation
{
    // Copies of one template under its parent; the copies are kept and reused.
    public sealed class Copies<T> where T : Component
    {
        readonly T template; readonly List<T> made = new List<T>();
        public Copies(T template) { this.template = template; template.gameObject.SetActive(false); }
        public IReadOnlyList<T> All => made;

        public void Show(int count, Action<T, int> fill)
        {
            while (made.Count < count) { var one = UnityEngine.Object.Instantiate(template, template.transform.parent); one.name = template.name + (made.Count + 1); made.Add(one); }
            for (int i = 0; i < made.Count; i++) { made[i].gameObject.SetActive(i < count); if (i < count) fill(made[i], i); }
        }

        public void Show<TItem>(IReadOnlyList<TItem> items, Action<T, TItem> fill) => Show(items.Count, (one, i) => fill(one, items[i]));
    }
}
