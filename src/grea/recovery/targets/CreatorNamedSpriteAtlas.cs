using System;
using System.Collections.Generic;
using UnityEngine;

namespace Grea
{
    public sealed class CreatorNamedSpriteAtlas : ScriptableObject
    {
        [Serializable]
        public struct Frame
        {
            public string name;
            public Sprite sprite;
            // The source frame identity, for source scripts that still request frames by UUID.
            public string sourceUuid;
        }

        public string sourceId;
        public string bundle;
        public string logicalKey;
        public Frame[] frames;
        Dictionary<string, Sprite> index;

        void OnEnable() => index = null;
        void OnValidate() => index = null;

        public Sprite GetSpriteFrame(string frameName)
        {
            if (index == null) {
                index = new Dictionary<string, Sprite>(StringComparer.Ordinal);
                foreach (var frame in frames) index.Add(frame.name, frame.sprite);
            }
            return frameName != null && index.TryGetValue(frameName, out var sprite) ? sprite : null;
        }
    }
}
