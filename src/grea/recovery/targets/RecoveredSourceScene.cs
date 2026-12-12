using UnityEngine;

namespace Grea
{
    // Persisted references let tools and recovered components find source nodes after a scene reload.
    [DefaultExecutionOrder(-32000)]
    [DisallowMultipleComponent]
    public sealed class RecoveredSourceScene : MonoBehaviour
    {
        public string sourceId;
        public string rootId;
        public string[] nodeIds;
        public Transform[] sourceNodes;
        internal static event System.Action<RecoveredSourceScene, string> BeforeActivation;
        bool announced;

        internal void NotifyBeforeActivation(string phase)
        {
            if (announced || BeforeActivation == null) return;
            announced = true;
            BeforeActivation(this, phase);
        }

        void Awake() { NotifyBeforeActivation("first-source-Awake"); }
    }
}
