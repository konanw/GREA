using System;
using Grea.Game.Contracts;
using Object = UnityEngine.Object;

namespace Grea.Game.Runtime
{
    // A content handle for a Unity object: alive while the engine still has the object.
    public sealed class UnityContentHandle : IContentHandle
    {
        readonly Object asset;
        readonly Action release;
        public UnityContentHandle(Object asset, Action release = null) { this.asset = asset; this.release = release; }
        public object Asset => asset;
        public bool Alive => asset;
        public void Release() => release?.Invoke();
    }

#if UNITY_EDITOR
    // Content in the Editor: assets by project path from the AssetDatabase, which owns them, so releasing does nothing.
    public sealed class EditorContentSource : IContentSource
    {
        public IContentHandle Load(string key, Type type)
        {
            if (string.IsNullOrEmpty(key)) return null;
            var asset = UnityEditor.AssetDatabase.LoadAssetAtPath(key, type ?? typeof(Object));
            return asset ? new UnityContentHandle(asset) : null;
        }
    }
#endif
}
