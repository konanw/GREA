using System;
using TMPro;
using UnityEngine;

namespace Game.Presentation
{
    /// <summary>Takes other objects along when this one changes its size, for example an icon behind a text of any length.</summary>
    [RequireComponent(typeof(RectTransform)), ExecuteAlways]
    public sealed class SizeFollowers : MonoBehaviour
    {
        /// <summary>How far the near (left or top) and far (right or bottom) edge move per pixel of growth.</summary>
        [Serializable]
        public sealed class Follower
        {
            public RectTransform target;
            public RectTransform.Axis axis;
            public float near;
            public float far;
            [Tooltip("The view itself: grows around its own pivot.")]
            public bool whole;
        }

        [SerializeField] Vector2 size;
        [SerializeField] Follower[] followers = Array.Empty<Follower>();

        bool busy;

        void OnRectTransformDimensionsChange() => Follow();
        void OnEnable() => Follow();

        /// <summary>Brings the others in line with the current size.</summary>
        public void Follow()
        {
            if (followers.Length == 0 || busy) return;
            // An empty text says nothing about the size yet.
            if (TryGetComponent(out TMP_Text text) && string.IsNullOrEmpty(text.text)) return;
            var now = ((RectTransform)transform).rect.size;
            var change = now - size;
            if (Mathf.Abs(change.x) < 0.01f && Mathf.Abs(change.y) < 0.01f) return;
            // A follower may hold this object in turn and change its size once more; that does not count as growth.
            busy = true;
            foreach (var follower in followers)
            {
                if (!follower.target) continue;
                if (follower.whole)
                {
                    follower.target.sizeDelta += follower.axis == RectTransform.Axis.Horizontal ? new Vector2((follower.far - follower.near) * change.x, 0) : new Vector2(0, (follower.far - follower.near) * change.y);
                    continue;
                }
                if (follower.axis == RectTransform.Axis.Horizontal)
                {
                    follower.target.offsetMin += new Vector2(follower.near * change.x, 0);
                    follower.target.offsetMax += new Vector2(follower.far * change.x, 0);
                }
                else
                {
                    follower.target.offsetMax -= new Vector2(0, follower.near * change.y);
                    follower.target.offsetMin -= new Vector2(0, follower.far * change.y);
                }
            }
            size = ((RectTransform)transform).rect.size;
            busy = false;
        }
    }
}
