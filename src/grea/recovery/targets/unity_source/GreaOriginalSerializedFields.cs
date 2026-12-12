using System;
using UnityEngine;

namespace Grea.Recovery {
    // A subasset of the original ScriptableObject keeps members retired by the target package editable.
    public sealed class GreaOriginalSerializedFields : ScriptableObject {
        [Serializable]
        public class Member {
            public string path, sourceType, kind;
            public long integerValue;
            public double floatValue;
            public string stringValue;
            public bool boolValue;
        }
        public UnityEngine.Object owner;
        public string sourceSha256;
        public Member[] members;
    }
}
