#nullable enable

using System.Globalization;
using System.Reflection;
using System.Text.Json;

static partial class Trace
{
    static string HeapType(Type type)
    {
        if (type.IsSZArray)
            return HeapType(type.GetElementType()!) + "[]";
        if (type == typeof(object))
            return "object";
        if (type.IsPrimitive || type == typeof(string))
            return Kind(type);
        return type.FullName!;
    }

    static FieldInfo HeapField(Type type, JsonElement spec, BindingFlags binding)
    {
        if (spec.TryGetProperty("declaringType", out var declaration))
            type = ResolveType(declaration.GetString()!);
        return type.GetField(Text(spec, "name"), binding | BindingFlags.Public | BindingFlags.DeclaredOnly)
            ?? throw new MissingFieldException(type.FullName, Text(spec, "name"));
    }

    static void ResetStatics(JsonElement heap)
    {
        foreach (var owner in heap.GetProperty("statics").EnumerateObject())
        {
            var type = typeof(Trace).Assembly.GetType(owner.Name, throwOnError: true)!;
            foreach (var item in owner.Value.GetProperty("fields").EnumerateObject())
            {
                var field = HeapField(type, item.Value, BindingFlags.Static);
                field.SetValue(null, FromBits(field.FieldType, "0"));
            }
        }
    }

    static Dictionary<string, object?> HeapSnapshot(object? result, JsonElement resultShape, Dictionary<string, TestObject> objects, JsonElement heap)
    {
        var seen = new Dictionary<object, int>(ReferenceEqualityComparer.Instance);

        object? Reference(object? value)
        {
            if (value is null)
                return null;
            if (value is string text)
                return new { @string = Bits(text) };
            if (seen.TryGetValue(value, out var existing))
                return new { @ref = existing };
            if (seen.Count >= 128)
                throw new InvalidOperationException("Managed heap graph exceeds the fixture limit");
            var id = seen.Count;
            seen.Add(value, id);
            var type = HeapType(value.GetType());
            var spec = heap.GetProperty("types").GetProperty(type);
            if (value is not Array array)
                return new { id, type, fields = Fields(value.GetType(), value, spec) };

            var width = spec.GetProperty("width").GetInt32();
            var data = new byte[checked(width * array.Length)];
            var element = array.GetType().GetElementType()!;
            for (var i = 0; i < array.Length; ++i)
            {
                var item = array.GetValue(i);
                if (!element.IsValueType)
                {
                    if (item is not null)
                        throw new InvalidOperationException("Heap fixture only supports default reference-array elements");
                    continue;
                }
                var bits = ulong.Parse(Bits(item!), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                for (var j = 0; j < width; ++j)
                    data[i * width + j] = unchecked((byte)(bits >> (8 * j)));
            }
            return new { id, type, length = array.Length, data = Convert.ToHexString(data).ToLowerInvariant() };
        }

        Dictionary<string, object?> Fields(Type type, object? receiver, JsonElement spec)
        {
            var binding = receiver is null ? BindingFlags.Static : BindingFlags.Instance;
            var values = new Dictionary<string, object?>();
            foreach (var item in spec.GetProperty("fields").EnumerateObject().OrderBy(item => item.Name, StringComparer.Ordinal))
            {
                var field = HeapField(type, item.Value, binding);
                var value = field.GetValue(receiver);
                if (Text(item.Value, "kind") == "reference")
                {
                    if (field.FieldType.IsValueType)
                        throw new InvalidOperationException($"Managed reference field differs for {field.Name}");
                    values.Add(item.Name, Reference(value));
                }
                else
                {
                    if (Kind(field.FieldType) != Text(item.Value, "kind"))
                        throw new InvalidOperationException($"Managed scalar field differs for {field.Name}");
                    values.Add(item.Name, Bits(value!));
                }
            }
            return values;
        }

        var observed = result is null || !result.GetType().IsValueType ? Reference(result)
            : resultShape.ValueKind == JsonValueKind.Object ? TraceRecord(result, resultShape) : Bits(result);
        var receivers = objects.ToDictionary(item => item.Key, item => Reference(item.Value.Value));
        var statics = heap.GetProperty("statics").EnumerateObject().ToDictionary(owner => owner.Name,
            owner => Fields(typeof(Trace).Assembly.GetType(owner.Name, throwOnError: true)!, null, owner.Value));
        return new() { ["result"] = observed, ["objects"] = receivers, ["statics"] = statics };
    }
}
