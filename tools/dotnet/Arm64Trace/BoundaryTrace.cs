// Boundary instrumentation is added only to the verifier's source copy.
#nullable enable

using System.Globalization;
using System.Text.Json;

static partial class Trace
{
    sealed record BoundaryEvent(string callee, object?[] args);
    sealed class BoundaryThrown(string kind) : Exception { public string Kind { get; } = kind; }
    internal readonly record struct BoundaryOutcome(JsonElement Shape, JsonElement Values);

    static JsonElement boundaryTargets;
    static JsonElement boundaryOutcomes;
    static Dictionary<string, TestObject> boundaryObjects = null!;
    static Dictionary<object, string> boundaryIdentities = null!;
    static readonly Dictionary<object, string> boundaryAllocated = new(ReferenceEqualityComparer.Instance);
    static readonly List<BoundaryEvent> boundaryEvents = [];
    static readonly Dictionary<string, int> boundaryCounts = [];

    static void StartBoundary(JsonElement targets, JsonElement step,
                              Dictionary<string, TestObject> objects, Dictionary<object, string> identities)
    {
        boundaryTargets = targets;
        if (targets.ValueKind == JsonValueKind.Undefined)
            return;
        boundaryOutcomes = step.GetProperty("boundaries");
        boundaryObjects = objects;
        boundaryIdentities = identities;
        boundaryAllocated.Clear();
        boundaryEvents.Clear();
        boundaryCounts.Clear();
    }

    static string BoundaryReference(object value)
    {
        if (boundaryIdentities.TryGetValue(value, out var name))
            return name;
        if (value is string text)
            return "literal:" + Bits(text);
        if (!boundaryAllocated.TryGetValue(value, out name))
        {
            name = $"~{boundaryAllocated.Count}";
            boundaryAllocated.Add(value, name);
        }
        return name;
    }

    static object? BoundaryBits(JsonElement shape, object? value)
    {
        if (value is null)
            return null;
        var kind = Text(shape, "kind");
        if (kind.StartsWith("ref:", StringComparison.Ordinal))
            return BoundaryReference(value);
        if (kind != "record")
            return Bits(value);
        var fields = new Dictionary<string, object?>();
        foreach (var leaf in shape.GetProperty("record").GetProperty("leaves").EnumerateArray())
        {
            var member = leaf.GetProperty("path").EnumerateArray()
                .Aggregate((object?)value, (target, path) => Member(target!, path.GetString()!).GetValue(target));
            fields.Add(Text(leaf, "key"), BoundaryBits(leaf, member));
        }
        return fields;
    }

    internal static BoundaryOutcome BeginBoundary(string key, object?[] arguments)
    {
        var shape = boundaryTargets.GetProperty(key);
        var parameters = shape.GetProperty("args").EnumerateArray();
        boundaryEvents.Add(new BoundaryEvent(key, parameters.Zip(arguments, BoundaryBits).ToArray()));
        if (shape.GetProperty("observe").GetBoolean())
            return default;
        int index = boundaryCounts.GetValueOrDefault(key);
        boundaryCounts[key] = index + 1;
        var values = boundaryOutcomes.GetProperty(key)[index];
        foreach (var write in values.GetProperty("writes").EnumerateArray())
        {
            var target = boundaryObjects[Text(write, "object")];
            var field = target.Fields[Text(write, "field")];
            var spec = boundaryDeclarations.GetProperty(Text(write, "object")).GetProperty("fields")
                .GetProperty(Text(write, "field"));
            spec.TryGetProperty("record", out var record);
            var value = ReadOperand(field[^1].FieldType, write.GetProperty("value"), boundaryObjects, record);
            SetField(target.Value, field, 0, value);
        }
        return new BoundaryOutcome(shape, values);
    }

    static JsonElement boundaryDeclarations;

    static void AddBoundaryEffects(Dictionary<string, object?> row)
    {
        if (boundaryTargets.ValueKind == JsonValueKind.Object)
            row["boundary"] = boundaryEvents;
    }

    static T ReadBoundary<T>(JsonElement shape, JsonElement value)
    {
        shape.TryGetProperty("record", out var record);
        return (T)ReadOperand(typeof(T), value, boundaryObjects, record)!;
    }

    static void ApplyBoundaryRef<T>(BoundaryOutcome result, int index, ref T value, bool required)
    {
        var key = index.ToString(CultureInfo.InvariantCulture);
        if (result.Values.GetProperty("byref").TryGetProperty(key, out var bits))
            value = ReadBoundary<T>(result.Shape.GetProperty("args")[index], bits);
        else if (required)
            throw new InvalidOperationException("Open boundary needs a value for its out parameter");
    }

    internal static void ApplyBoundaryRef<T>(BoundaryOutcome result, int index, ref T value)
        => ApplyBoundaryRef(result, index, ref value, false);

    internal static void ApplyBoundaryOut<T>(BoundaryOutcome result, int index, out T value)
    {
        value = default!;
        ApplyBoundaryRef(result, index, ref value, true);
    }

    internal static void EndBoundary(BoundaryOutcome result)
    {
        var exception = result.Values.GetProperty("exception");
        if (exception.ValueKind != JsonValueKind.Null)
            throw new BoundaryThrown(exception.GetString()!);
    }

    internal static T EndBoundary<T>(BoundaryOutcome result)
    {
        EndBoundary(result);
        return ReadBoundary<T>(result.Shape.GetProperty("result"), result.Values.GetProperty("result"));
    }
}
