using UnityEngine;

namespace GreaRecovery.StaticSortQueueProxy
{
    [AddComponentMenu("")]
    public sealed class NativeStaticSortRootIdentity : MonoBehaviour
    {
        public string sourceId, nativeId;
        public bool enabledInSource;
    }
}
