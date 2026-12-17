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
        if (type.IsGenericType)
            return type.Namespace + "." + ProjectedName(type);
        return type.FullName!;
    }

    // Matches the recovery projection's spelling of closed generic types.
    static string ProjectedName(Type type)
    {
        if (type.IsSZArray)
            return ProjectedName(type.GetElementType()!) + "[]";
        if (type == typeof(object))
            return "object";
        if (type.IsPrimitive || type == typeof(string))
            return Kind(type);
        if (!type.IsGenericType)
            return type.Name;
        var name = type.Name[..type.Name.IndexOf('`')];
        return name + "<" + string.Join(", ", type.GetGenericArguments().Select(ProjectedName)) + ">";
    }

    static FieldInfo HeapField(Type type, JsonElement spec, BindingFlags binding)
    {
        if (spec.TryGetProperty("declaringType", out var declaration))
            type = ResolveType(declaration.GetString()!);
        return type.GetField(Text(spec, "name"), binding | BindingFlags.Public | BindingFlags.DeclaredOnly)
            ?? throw new MissingFieldException(type.FullName, Text(spec, "name"));
    }

    static string BoxBits(object value, JsonElement spec = default)
    {
        var type = value.GetType();
        if (type.IsPrimitive || type.IsEnum)
            return Bits(value);
        var field = type.GetFields(BindingFlags.Public | BindingFlags.Instance | BindingFlags.DeclaredOnly).Single();
        if (spec.ValueKind == JsonValueKind.Object && field.Name != Text(spec, "boxField"))
            throw new InvalidOperationException("Box field differs from its registered payload");
        return Bits(field.GetValue(value)!);
    }

    static Type StaticType(JsonProperty owner)
    {
        if (!owner.Value.TryGetProperty("managedType", out var closed))
            return typeof(Trace).Assembly.GetType(owner.Name, throwOnError: true)!;
        var type = ResolveType(closed.GetString()!);
        if (!type.IsConstructedGenericType || HeapType(type) != owner.Name)
            throw new InvalidOperationException("Static class differs from its registered instantiation");
        return type;
    }

    static void ResetStatics(JsonElement heap)
    {
        foreach (var owner in heap.GetProperty("statics").EnumerateObject())
        {
            // The module initializer has populated immutable fields before Main.
            if (owner.Value.TryGetProperty("eager", out _))
                continue;
            var type = StaticType(owner);
            foreach (var item in owner.Value.GetProperty("fields").EnumerateObject())
            {
                var field = HeapField(type, item.Value, BindingFlags.Static);
                // Match the zero-initialized native class storage.
                if (Text(item.Value, "kind") == "record")
                {
                    if (!MatchesOperand(field.FieldType, "record"))
                        throw new InvalidOperationException($"Managed record differs for {field.Name}");
                    field.SetValue(null, null);
                }
                else if (Text(item.Value, "kind") == "reference")
                {
                    if (field.FieldType.IsValueType)
                        throw new InvalidOperationException($"Managed reference field differs for {field.Name}");
                    field.SetValue(null, null);
                }
                else
                    field.SetValue(null, FromBits(field.FieldType, "0"));
            }
        }
    }

    static Dictionary<string, object?> HeapSnapshot(object? result, JsonElement resultShape, Dictionary<string, TestObject> objects,
        JsonElement heap, JsonElement resultRecord, List<(object? Value, bool Reference)> byref, Dictionary<object, string> identities)
    {
        var seen = new Dictionary<object, int>(ReferenceEqualityComparer.Instance);

        object? Reference(object? value)
        {
            if (value is null)
                return null;
            if (value is string text)
            {
                if (identities.TryGetValue(value, out var name))
                    return new { @string = Bits(text), @object = name };
                return new { @string = Bits(text) };
            }
            if (seen.TryGetValue(value, out var existing))
                return new { @ref = existing };
            if (seen.Count >= 4096)
                throw new InvalidOperationException("Managed heap graph exceeds the fixture limit");
            var id = seen.Count;
            seen.Add(value, id);
            var type = HeapType(value.GetType());
            var spec = heap.GetProperty("types").GetProperty(type);
            if (spec.TryGetProperty("boxWidth", out _))
                return new { id, type, payload = BoxBits(value, spec) };
            if (value is not Array array)
                return new { id, type, fields = Fields(value.GetType(), value, spec) };

            var width = spec.GetProperty("width").GetInt32();
            var element = array.GetType().GetElementType()!;
            if (spec.TryGetProperty("references", out _))
            {
                if (width != 8 || element.IsValueType || HeapType(element) != Text(spec, "element"))
                    throw new InvalidOperationException("Unexpected reference vector layout");
                var items = new object?[array.Length];
                for (var i = 0; i < array.Length; ++i)
                    items[i] = Reference(array.GetValue(i));
                return new { id, type, length = array.Length, items };
            }
            if (array is byte[] bytes && width == 1 && bytes.Length > 32768 && Text(spec, "element") == "byte")
            {
                int end = bytes.Length;
                while (end > 0 && bytes[end - 1] == 0)
                    --end;
                return new { id, type, length = bytes.Length, prefix = Convert.ToHexString(bytes.AsSpan(0, end)).ToLowerInvariant() };
            }
            var data = new byte[checked(width * array.Length)];
            for (var i = 0; i < array.Length; ++i)
            {
                var item = array.GetValue(i);
                if (!element.IsValueType)
                {
                    if (item is not null)
                        throw new InvalidOperationException("Heap fixture only supports default reference-array elements");
                    continue;
                }
                if (spec.TryGetProperty("record", out var record))
                {
                    foreach (var leaf in record.GetProperty("leaves").EnumerateArray())
                    {
                        object? member = item;
                        foreach (var name in leaf.GetProperty("path").EnumerateArray())
                            member = Member(member!, name.GetString()!).GetValue(member);
                        if (member is null || Kind(member.GetType()) != Text(leaf, "kind"))
                            throw new InvalidOperationException("Vector member type differs from its native layout");
                        var raw = ulong.Parse(Bits(member), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                        var start = i * width + leaf.GetProperty("offset").GetInt32();
                        for (var j = 0; j < leaf.GetProperty("width").GetInt32(); ++j)
                            data[start + j] = unchecked((byte)(raw >> (8 * j)));
                    }
                    continue;
                }
                var bits = ulong.Parse(Bits(item!), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                for (var j = 0; j < width; ++j)
                    data[i * width + j] = unchecked((byte)(bits >> (8 * j)));
            }
            return new { id, type, length = array.Length, data = Convert.ToHexString(data).ToLowerInvariant() };
        }

        Dictionary<string, object?> Record(object value, JsonElement record)
        {
            var members = new Dictionary<string, object?>();
            foreach (var leaf in record.GetProperty("leaves").EnumerateArray())
            {
                object? member = value;
                foreach (var name in leaf.GetProperty("path").EnumerateArray())
                    member = Member(member!, name.GetString()!).GetValue(member);
                var reference = Text(leaf, "kind").StartsWith("ref:", StringComparison.Ordinal);
                members.Add(Text(leaf, "key"), reference ? Reference(member) : Bits(member!));
            }
            return members;
        }

        Dictionary<string, object?> Fields(Type type, object? receiver, JsonElement spec)
        {
            var binding = receiver is null ? BindingFlags.Static : BindingFlags.Instance;
            var values = new Dictionary<string, object?>();
            foreach (var item in spec.GetProperty("fields").EnumerateObject().OrderBy(item => item.Name, StringComparer.Ordinal))
            {
                var field = HeapField(type, item.Value, binding);
                var value = field.GetValue(receiver);
                if (item.Value.TryGetProperty("record", out var record))
                {
                    values.Add(item.Name, Record(value!, record));
                }
                else if (Text(item.Value, "kind") == "reference")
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

        var referenceResult = resultShape.ValueKind == JsonValueKind.String
            && resultShape.GetString()!.StartsWith("ref:", StringComparison.Ordinal);
        var observed = result is null || referenceResult || !result.GetType().IsValueType ? Reference(result)
            : resultRecord.ValueKind == JsonValueKind.Object ? Record(result, resultRecord)
            : resultShape.ValueKind == JsonValueKind.Object ? TraceRecord(result, resultShape) : Bits(result);
        object? Receiver(string name, TestObject obj)
        {
            if (!boundaryDeclarations.GetProperty(name).TryGetProperty("payloadSize", out _))
                return Reference(obj.Value);
            var payload = new Dictionary<string, object?>();
            foreach (var (key, path) in obj.Fields.OrderBy(item => item.Key, StringComparer.Ordinal))
            {
                var value = path.Aggregate(obj.Value, (target, field) => field.GetValue(target)!);
                payload[key] = path[^1].FieldType.IsValueType ? Bits(value) : Reference(value);
            }
            return new { payload };
        }
        var receivers = objects.ToDictionary(item => item.Key, item => Receiver(item.Key, item.Value));
        var statics = heap.GetProperty("statics").EnumerateObject().ToDictionary(owner => owner.Name,
            owner => Fields(StaticType(owner), null, owner.Value));
        var trace = new Dictionary<string, object?> { ["result"] = observed, ["objects"] = receivers, ["statics"] = statics };
        if (byref.Count != 0)
            trace["byref"] = byref.Select(slot => slot.Reference ? Reference(slot.Value) : Bits(slot.Value!)).ToArray();
        return trace;
    }
}
