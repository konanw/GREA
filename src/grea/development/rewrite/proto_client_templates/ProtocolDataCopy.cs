using System;
using System.Collections.Concurrent;
using System.Reflection;

namespace Grea.GeneratedProtocolRuntime
{
    public static class ProtocolDataCopy
    {
        static readonly ConcurrentDictionary<Type, FieldInfo[]> Fields =
            new ConcurrentDictionary<Type, FieldInfo[]>();

        public static T Copy<T>(T source, ref T destination) where T : class, new()
        {
            if (source == null) throw new ArgumentNullException(nameof(source));
            if (!ReferenceEquals(source, destination))
            {
                destination ??= new T();
                CopyFields(source, destination);
            }
            return destination;
        }

        static void CopyFields(object source, object destination)
        {
            foreach (var field in Fields.GetOrAdd(source.GetType(), type =>
                type.GetFields(BindingFlags.Instance | BindingFlags.Public)))
            {
                field.SetValue(destination, Clone(field.GetValue(source)));
            }
        }

        static object Clone(object source)
        {
            if (source == null) return null;
            var type = source.GetType();
            if (type.IsPrimitive || type.IsEnum || source is string) return source;
            if (source is Array array)
            {
                var element = type.GetElementType();
                if (element.IsPrimitive || element.IsEnum || element == typeof(string)) return array.Clone();
                var cloned = Array.CreateInstance(element, array.Length);
                for (var i = 0; i < array.Length; i++) cloned.SetValue(Clone(array.GetValue(i)), i);
                return cloned;
            }
            var destination = Activator.CreateInstance(type);
            CopyFields(source, destination);
            return destination;
        }
    }
}
