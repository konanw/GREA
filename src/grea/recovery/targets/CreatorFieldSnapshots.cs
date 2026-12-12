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
                var result = new Record();
                foreach (object key in record.Keys)
                    result.Add(key, RestoreMember(record.ReadKey(key), resolve, host));
                AddSerializedDefaults(record, result, host);
                return result;
            }
            return value;
        }

        static void AddSerializedDefaults(Record serialized, Record result, Profile host)
        {
            if (!(serialized.ReadKey("__type__") is Record type) ||
                !Equals(type.ReadKey("kind"), "string") || !(type.ReadKey("value") is string name)) return;

            // Creator can omit default-valued properties in a typed inline record.
            // Limit construction to registered script data classes, since native objects
            // and components require their own scene and asset bindings.
            object cc = V.GlobalValue("cc");
            object constructor = V.InvokeMember((object)V.Index(cc, "js"), "getClassByName", new object[] { name });
            if (!V.IsCallable(constructor) ||
                V.InstanceOf((object)V.Index(constructor, "prototype"), (object)V.Index(cc, "Component"))) return;
            var script = host.Scripts.Find(entry => ReferenceEquals(entry.Class, constructor));
            if (script == null) return;
            var missing = script.Properties.Where(property => !serialized.Contains(property.Name)).ToArray();
            if (missing.Length == 0) return;

            if (V.Construct(constructor, Array.Empty<object>()) is Record defaults)
                foreach (var property in missing)
                    if (defaults.Contains(property.Name)) result.Add(property.Name, defaults.ReadKey(property.Name));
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
