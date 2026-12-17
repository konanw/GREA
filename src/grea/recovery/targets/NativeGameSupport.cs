// Native helpers the rule-lowered game code calls. Plain Unity code: no source runtime, no source values.
using System;
using UnityEngine;

namespace Grea.Native
{
    /// <summary>Hierarchy queries with the Creator node semantics the lowered code relies on.</summary>
    public static class GreaNodes
    {
        /// <summary>Child by slash path; null when any segment is missing (Creator getChildByPath).</summary>
        public static GameObject Child(GameObject node, string path)
        {
            if (node == null || path == null) return null;
            var found = node.transform.Find(path);
            return found != null ? found.gameObject : null;
        }

        public static GameObject Parent(GameObject node)
        {
            var parent = node != null ? node.transform.parent : null;
            return parent != null ? parent.gameObject : null;
        }
    }

}
