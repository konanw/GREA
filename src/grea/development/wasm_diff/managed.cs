using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Text.Json;

static class Probe
{
    internal sealed record Layout(string Type, int Size, Field[] Fields);
    internal sealed record Field(string Name, int Offset, Layout Layout);
    internal sealed record Argument(Layout Layout, string Mode);
    internal sealed record Method(string Owner, string Name, string? Assembly, Argument? Receiver,
                                  Argument[] Parameters, Argument? Result, string?[][] Samples);
    internal sealed record Request(string[] Assemblies, string[] References, Method Method);
    internal sealed record SampleResult(string[]? Values, string? Error);

    static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);
    const BindingFlags Members = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly;

    sealed class Context : AssemblyLoadContext
    {
        readonly Dictionary<string, string> paths;

        public Context(Request request) : base(isCollectible: true)
        {
            paths = request.Assemblies.Concat(request.References).Distinct()
                .ToDictionary(path => AssemblyName.GetAssemblyName(path).Name!, StringComparer.OrdinalIgnoreCase);
        }

        protected override Assembly? Load(AssemblyName name) =>
            paths.TryGetValue(name.Name!, out var path) ? LoadFromAssemblyPath(path) : null;
    }

    static Type? Primitive(string name) => name switch
    {
        "bool" => typeof(bool), "i8" => typeof(sbyte), "u8" => typeof(byte),
        "i16" => typeof(short), "u16" => typeof(ushort), "i32" => typeof(int),
        "u32" => typeof(uint), "i64" => typeof(long), "u64" => typeof(ulong), _ => null
    };

    static FieldInfo[] BindLayout(Layout layout, Type type)
    {
        if (Primitive(layout.Type) is Type expected)
        {
            if (type != expected) throw new ArgumentException($"Expected {expected}, found {type}");
            return Array.Empty<FieldInfo>();
        }
        if (type.FullName != layout.Type || !type.IsValueType || type.IsEnum || type.IsByRefLike || type.IsGenericType)
            throw new ArgumentException($"Unsupported numeric value layout for {type}");
        var fields = type.GetFields(Members | BindingFlags.Instance);
        if (fields.Length != layout.Fields.Length)
            throw new ArgumentException($"Instance field count differs for {type}");
        return layout.Fields.Select(field =>
        {
            var match = fields.SingleOrDefault(f => f.Name == field.Name)
                ?? throw new ArgumentException($"Missing field {type}.{field.Name}");
            BindLayout(field.Layout, match.FieldType);
            return match;
        }).ToArray();
    }

    static bool Matches(Layout layout, Type type) => Primitive(layout.Type) is Type primitive
        ? type == primitive : type.FullName == layout.Type;

    static object Decode(Layout layout, Type type, ReadOnlySpan<byte> data)
    {
        switch (layout.Type)
        {
            case "bool": return data[0] != 0;
            case "i8": return unchecked((sbyte)data[0]);
            case "u8": return data[0];
            case "i16": return BinaryPrimitives.ReadInt16LittleEndian(data);
            case "u16": return BinaryPrimitives.ReadUInt16LittleEndian(data);
            case "i32": return BinaryPrimitives.ReadInt32LittleEndian(data);
            case "u32": return BinaryPrimitives.ReadUInt32LittleEndian(data);
            case "i64": return BinaryPrimitives.ReadInt64LittleEndian(data);
            case "u64": return BinaryPrimitives.ReadUInt64LittleEndian(data);
        }
        var value = RuntimeHelpers.GetUninitializedObject(type);
        var fields = BindLayout(layout, type);
        for (int i = 0; i < fields.Length; i++)
        {
            var field = layout.Fields[i];
            fields[i].SetValue(value, Decode(field.Layout, fields[i].FieldType, data.Slice(field.Offset, field.Layout.Size)));
        }
        return value;
    }

    static void Encode(Layout layout, object value, Span<byte> data)
    {
        switch (value)
        {
            case bool flag: data[0] = flag ? (byte)1 : (byte)0; return;
            case sbyte number: data[0] = unchecked((byte)number); return;
            case byte number: data[0] = number; return;
            case short number: BinaryPrimitives.WriteInt16LittleEndian(data, number); return;
            case ushort number: BinaryPrimitives.WriteUInt16LittleEndian(data, number); return;
            case int number: BinaryPrimitives.WriteInt32LittleEndian(data, number); return;
            case uint number: BinaryPrimitives.WriteUInt32LittleEndian(data, number); return;
            case long number: BinaryPrimitives.WriteInt64LittleEndian(data, number); return;
            case ulong number: BinaryPrimitives.WriteUInt64LittleEndian(data, number); return;
        }
        var fields = BindLayout(layout, value.GetType());
        for (int i = 0; i < fields.Length; i++)
        {
            var field = layout.Fields[i];
            Encode(field.Layout, fields[i].GetValue(value)!, data.Slice(field.Offset, field.Layout.Size));
        }
    }

    static string Hex(Layout layout, object value)
    {
        var bytes = new byte[layout.Size];
        Encode(layout, value, bytes);
        return Convert.ToHexString(bytes).ToLowerInvariant();
    }

    static bool Matches(Argument arg, ParameterInfo parameter)
    {
        Type type = parameter.ParameterType;
        var mode = !type.IsByRef ? "value" : parameter.IsOut ? "out" : parameter.IsIn ? "in" : "ref";
        return arg.Mode == mode && Matches(arg.Layout, type.IsByRef ? type.GetElementType()! : type);
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static SampleResult Evaluate(Request request, string?[] sample)
    {
        // Each case gets a fresh assembly context, including its static state.
        var context = new Context(request);
        try
        {
            var spec = request.Method;
            var candidates = request.Assemblies.Select(path => context.LoadFromAssemblyPath(path))
                .Where(asm => spec.Assembly == null || asm.GetName().Name == spec.Assembly)
                .Select(asm => asm.GetType(spec.Owner)).OfType<Type>().ToArray();
            if (candidates.Length != 1) throw new ArgumentException($"Expected one managed owner {spec.Assembly}:{spec.Owner}");
            Type owner = candidates[0];
            if (spec.Receiver != null) BindLayout(spec.Receiver.Layout, owner);
            var methods = owner.GetMethods(Members | (spec.Receiver == null ? BindingFlags.Static : BindingFlags.Instance))
                .Where(m => m.Name == spec.Name && !m.ContainsGenericParameters && !m.IsAbstract &&
                    (spec.Result == null ? m.ReturnType == typeof(void) : Matches(spec.Result.Layout, m.ReturnType)))
                .Where(m => m.GetParameters().Length == spec.Parameters.Length &&
                    m.GetParameters().Zip(spec.Parameters).All(pair => Matches(pair.Second, pair.First))).ToArray();
            if (methods.Length != 1) throw new ArgumentException($"Expected one managed signature for {spec.Owner}.{spec.Name}");
            var method = methods[0];
            var parameters = method.GetParameters();
            if (spec.Result != null) BindLayout(spec.Result.Layout, method.ReturnType);
            int start = spec.Receiver == null ? 0 : 1;
            object? self = spec.Receiver == null ? null : Decode(spec.Receiver.Layout, owner, Convert.FromHexString(sample[0]!));
            var arguments = new object?[parameters.Length];
            for (int i = 0; i < parameters.Length; i++)
            {
                var type = parameters[i].ParameterType;
                if (type.IsByRef) type = type.GetElementType()!;
                var layout = spec.Parameters[i].Layout;
                BindLayout(layout, type);
                arguments[i] = sample[start + i] is string hex ? Decode(layout, type, Convert.FromHexString(hex)) : null;
            }
            object? result = method.Invoke(self, arguments);
            var outputs = new List<string>();
            if (spec.Result != null) outputs.Add(Hex(spec.Result.Layout, result!));
            if (spec.Receiver != null) outputs.Add(Hex(spec.Receiver.Layout, self!));
            for (int i = 0; i < arguments.Length; i++)
                if (spec.Parameters[i].Mode != "value") outputs.Add(Hex(spec.Parameters[i].Layout, arguments[i]!));
            return new SampleResult(outputs.ToArray(), null);
        }
        finally
        {
            context.Unload();
        }
    }

    static int Main(string[] args)
    {
        var request = JsonSerializer.Deserialize<Request>(File.ReadAllText(args[0]), JsonOptions)!;
        var output = new List<SampleResult>();
        foreach (var sample in request.Method.Samples)
        {
            try { output.Add(Evaluate(request, sample)); }
            catch (Exception error)
            {
                if (error is TargetInvocationException { InnerException: Exception inner }) error = inner;
                output.Add(new SampleResult(null, $"{error.GetType().Name}: {error.Message}"));
            }
        }
        File.WriteAllText(args[1], JsonSerializer.Serialize(output, JsonOptions));
        return 0;
    }
}
