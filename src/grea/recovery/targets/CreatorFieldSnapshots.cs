using System;
using System.Linq;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;
using Profile = @@NAMESPACE@@.@@PROFILE@@;

namespace Grea
{
    internal static class CreatorFieldSnapshots
    {
        internal static object Restore(string kind, string json, Func<string, string, object> resolve, Profile host)
        {
            object value = V.InvokeMember((object)V.GlobalValue("JSON"), "parse", new object[] { json });
            return RestoreCollection(kind, value, resolve, host);
        }

        static object RestoreCollection(string kind, object value, Func<string, string, object> resolve, Profile host)
        {
            // The root kind is carried by the Unity field. Its children have individual source kinds.
            if (kind == "array" && value is Values array) {
                var result = new Values(array.Count);
                for (int index = 0; index < array.Count; ++index)
                    result.Add(RestoreMember((object)array[index], resolve, host));
                return result;
            }
            if (kind == "object" && value is Record record) {
                var instance = Construct(record, host);
                var result = instance ?? new Record();
                foreach (object key in record.Keys) {
                    object member = RestoreMember(record.ReadKey(key), resolve, host);
                    if (instance == null) result.Add(key, member);
                    else if (!Equals(key, "__type__")) V.WriteProperty(result, key, member);
                }
                return result;
            }
            return value;
        }

        // The engine creates an inline value from its class: properties left at their defaults are omitted from the data,
        // and scripts call its methods (cc.Component.EventHandler above all). Limited to event handlers and registered
        // script data classes, since native objects and components require their own scene and asset bindings.
        static Record Construct(Record serialized, Profile host)
        {
            if (!(serialized.ReadKey("__type__") is Record type) ||
                !Equals(type.ReadKey("kind"), "string") || !(type.ReadKey("value") is string name)) return null;
            object cc = V.GlobalValue("cc"), js = (object)V.Index(cc, "js");
            object constructor = V.InvokeMember(js, "getClassByName", new object[] { name });
            if (!V.IsCallable(constructor) || V.InstanceOf((object)V.Index(constructor, "prototype"), (object)V.Index(cc, "Component"))) return null;
            if (name != "cc.ClickEvent" && !host.Scripts.Exists(entry => ReferenceEquals(entry.Class, constructor))) return null;
            var instance = V.Construct(constructor, Array.Empty<object>()) as Record;
            instance?.DefineHidden("__type__", name);
            return instance;
        }

        static object RestoreMember(object item, Func<string, string, object> resolve, Profile host)
        {
            if (!(item is Record field) || field.Count != 2 || !field.Contains("value") ||
                !(field.ReadKey("kind") is string kind))
                return item;
            object value = field.ReadKey("value");
            switch (kind) {
                case "array":
                case "object":
                    return RestoreCollection(kind, value, resolve, host);
                case "node_ref":
                case "component_ref":
                case "asset_ref":
                    return value is string id ? resolve(kind, id) : null;
                case "bool":
                case "float":
                case "string":
                case "null":
                case "unresolved_ref":
                    return value;
                default:
                    return item;
            }
        }
    }
}
