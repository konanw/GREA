namespace Grea.Recovery {
    // Inside the namespace these names win over a class of the game that has no namespace.
    using System;
    using UnityEngine;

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
