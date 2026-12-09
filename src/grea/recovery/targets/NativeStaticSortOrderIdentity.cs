using UnityEngine;

namespace GreaRecovery.StaticSortQueueProxy
{
    [AddComponentMenu("")]
    public sealed class NativeStaticSortOrderIdentity : MonoBehaviour
    {
        public string sourceId, nativeId;
        public float sourceSortOrder;
        public bool enabledInSource;
    }
}
