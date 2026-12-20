using System;
using UnityEngine;

namespace Game.Presentation
{
    /// <summary>A list of equal rows made from one Prefab. The layout group on the content places them.</summary>
    public sealed class ItemList : MonoBehaviour
    {
        [SerializeField] RectTransform content;
        [SerializeField] GameObject itemPrefab;

        public RectTransform Content => content;
        public GameObject ItemPrefab => itemPrefab;

        /// <summary>Shows exactly this many rows, reusing the ones that are there, and lets <paramref name="fill"/> set up each of them.</summary>
        public void SetCount(int count, Action<int, GameObject> fill = null)
        {
            for (var index = content.childCount; index < count; index++) Instantiate(itemPrefab, content);
            for (var index = 0; index < content.childCount; index++)
            {
                var row = content.GetChild(index).gameObject;
                row.SetActive(index < count);
                if (index < count) fill?.Invoke(index, row);
            }
        }
    }
}
