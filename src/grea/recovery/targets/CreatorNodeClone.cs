using System;
using System.Collections;
using System.Collections.Generic;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using TypedArray = @@NAMESPACE@@.@@ADAPTER@@TypedArray;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        public static object CloneSerializedValue(object value, Dictionary<object,object> copies)
        {
            if (!(value is Record || value is Values || value is TypedArray)) return value;
            if (copies.TryGetValue(value,out var previous)) return previous;
            if (value is TypedArray) {
                object typed=V.InvokeMember(value,"slice",Array.Empty<object>());
                copies.Add(value,typed);
                return typed;
            }
            if (value is Values array) {
                var result = new Values(array.Count);
                copies.Add(value,result);
                for (int i=0;i<array.Count;i++)
                    result.Add(array.HasSlot(i) ? CloneSerializedValue((object)array[i],copies) : Values.Hole);
                return result;
            }
            var record = (Record)value;
            if (record.Slot != null || V.InstanceOf(record,EngineClass("Component"))) return record;
            object asset = EngineClass("Asset");
            if (V.IsCallable(asset) && V.InstanceOf(record,asset)) return record;
            IEnumerable keys;
            bool plain=record.Prototype == null || ReferenceEquals(record.Prototype,V.ObjectPrototype);
            if (V.InstanceOf(record,HandlerClass))
                keys = new[]{"target","component","_componentId","handler","customEventData"};
            else if (plain)
                keys = V.EnumerableKeys(record);
            else if (Key(record,"constructor") is object constructor && !V.IsNullish(constructor)
                    && Key(constructor,"__values__") is IList serializable)
                keys = serializable;
            else {
                bool valueType=Array.Exists(new[]{"Vec2","Vec3","Vec4","Quat","Mat4","Color","Size","Rect"},name=>{
                    object cls = EngineClass(name);
                    return V.IsCallable(cls) && V.InstanceOf(record,cls);
                });
                if (!valueType) return record;
                keys=V.EnumerableKeys(record);
            }
            var copy = new Record(record.Prototype);
            copies.Add(value,copy);
            foreach (object key in keys) {
                if (plain && key is string name && name.StartsWith("__",StringComparison.Ordinal) && name!="__type__") continue;
                V.WriteProperty(copy,key,CloneSerializedValue((object)V.Index(record,key),copies));
            }
            return copy;
        }
    }
}
