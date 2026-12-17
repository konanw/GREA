#nullable enable

using System.Globalization;
using System.Linq.Expressions;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text.Json;

static partial class Trace
{
    static string Text(JsonElement node, string key) => node.GetProperty(key).GetString()!;
    static string Kind(Type type)
    {
        if (type.IsEnum)
            type = Enum.GetUnderlyingType(type);
        return Type.GetTypeCode(type) switch
        {
            TypeCode.Boolean => "bool", TypeCode.Char => "char",
            TypeCode.SByte => "sbyte", TypeCode.Byte => "byte",
            TypeCode.Int16 => "short", TypeCode.UInt16 => "ushort",
            TypeCode.Int32 => "int", TypeCode.UInt32 => "uint",
            TypeCode.Int64 => "long", TypeCode.UInt64 => "ulong",
            TypeCode.Single => "float", TypeCode.Double => "double", TypeCode.String => "string",
            _ when IntPtr.Size == 8 && type == typeof(nint) => "nint",
            _ when IntPtr.Size == 8 && type == typeof(nuint) => "nuint",
            _ when type == typeof(void) => "void",
            _ => throw new InvalidOperationException($"Unsupported managed scalar {type}"),
        };
    }

    static object FromBits(Type type, string text)
    {
        var bits = ulong.Parse(text, NumberStyles.HexNumber, CultureInfo.InvariantCulture);
        object value = Kind(type) switch
        {
            "bool" => bits != 0, "char" => (char)bits,
            "sbyte" => unchecked((sbyte)bits), "byte" => (byte)bits,
            "short" => unchecked((short)bits), "ushort" => (ushort)bits,
            "int" => unchecked((int)bits), "uint" => (uint)bits,
            "long" => unchecked((long)bits), "ulong" => bits,
            "nint" => unchecked((nint)bits), "nuint" => unchecked((nuint)bits),
            "float" => BitConverter.Int32BitsToSingle(unchecked((int)bits)),
            "double" => BitConverter.Int64BitsToDouble(unchecked((long)bits)),
            _ => throw new InvalidOperationException($"Unsupported parameter type {type}"),
        };
        return type.IsEnum ? Enum.ToObject(type, value) : value;
    }

    static string Bits(object value)
    {
        if (value is string text)
            // Encode raw UTF-16 code units, including unpaired surrogates.
            return Convert.ToHexString(System.Runtime.InteropServices.MemoryMarshal.AsBytes(text.AsSpan())).ToLowerInvariant();
        var type = value.GetType();
        if (type.IsEnum)
            value = Convert.ChangeType(value, Enum.GetUnderlyingType(type), CultureInfo.InvariantCulture);
        ulong bits = value switch
        {
            bool v => v ? 1UL : 0UL, char v => v,
            sbyte v => unchecked((byte)v), byte v => v,
            short v => unchecked((ushort)v), ushort v => v,
            int v => unchecked((uint)v), uint v => v,
            long v => unchecked((ulong)v), ulong v => v,
            nint v => unchecked((ulong)v), nuint v => v,
            float v => unchecked((uint)BitConverter.SingleToInt32Bits(v)),
            double v => unchecked((ulong)BitConverter.DoubleToInt64Bits(v)),
            _ => throw new InvalidOperationException($"Unsupported managed value {value.GetType()}"),
        };
        return bits.ToString("x", CultureInfo.InvariantCulture);
    }

    sealed record TestObject(object Value, Dictionary<string, FieldInfo[]> Fields);

    static string TypeName(Type type)
    {
        if (type == typeof(object)) return "object";
        if (type == typeof(string)) return "string";
        // Vector fixture names use the CLR element name even inside a generic argument.
        if (type.IsSZArray)
            return type.FullName!;
        if (!type.IsGenericType)
            return type.IsSZArray || type.Assembly == typeof(Trace).Assembly ? type.FullName! : Kind(type);
        var name = type.GetGenericTypeDefinition().FullName!.Split('`')[0];
        return $"{name}<{string.Join(",", type.GetGenericArguments().Select(TypeName))}>";
    }

    static Type ResolveType(string name)
    {
        if (name.EndsWith("[]", StringComparison.Ordinal))
            return ResolveType(name[..^2]).MakeArrayType();
        int start = name.IndexOf('<');
        if (start < 0)
            return name switch
            {
                "object" => typeof(object), "string" => typeof(string), "bool" => typeof(bool), "char" => typeof(char),
                "sbyte" => typeof(sbyte), "byte" => typeof(byte), "short" => typeof(short),
                "ushort" => typeof(ushort), "int" => typeof(int), "uint" => typeof(uint),
                "nint" => typeof(nint), "nuint" => typeof(nuint),
                "long" => typeof(long), "ulong" => typeof(ulong), "float" => typeof(float), "double" => typeof(double),
                _ => Type.GetType(name) ?? typeof(Trace).Assembly.GetType(name, throwOnError: true)!,
            };
        var arguments = new List<Type>();
        int depth = 0, left = start + 1;
        for (int i = left; i < name.Length - 1; i++)
        {
            if (name[i] == ',' && depth == 0)
            {
                arguments.Add(ResolveType(name[left..i]));
                left = i + 1;
            }
            else if (name[i] == '<') depth++;
            else if (name[i] == '>') depth--;
        }
        arguments.Add(ResolveType(name[left..^1]));
        return ResolveType($"{name[..start]}`{arguments.Count}").MakeGenericType(arguments.ToArray());
    }

    static bool Matches(Type type, JsonElement shape)
    {
        if (shape.ValueKind != JsonValueKind.Object)
            return MatchesOperand(type, shape.GetString()!);
        bool byref = Text(shape, "abi") is "byref" or "slot";
        return type.IsByRef == byref && TypeName(byref ? type.GetElementType()! : type) == Text(shape, "type");
    }

    static void SetField(object target, FieldInfo[] path, int at, object? value)
    {
        var field = path[at];
        if (at == path.Length - 1)
            field.SetValue(target, value);
        else
        {
            var nested = field.GetValue(target)!;
            SetField(nested, path, at + 1, value);
            field.SetValue(target, nested);
        }
    }

    static string OperandKind(Type type) => type == typeof(int).MakeByRefType() ? "ref-int"
        : type == typeof(void) || type.IsValueType ? Kind(type) : "ref:" + (type.IsGenericType ? TypeName(type) : type.FullName);

    static bool MatchesOperand(Type type, string kind) => kind switch
    {
        "string" => type == typeof(string),
        "record" => type.IsValueType && !type.IsPrimitive && !type.IsEnum,
        "ref:opaque" => !type.IsValueType && !type.IsByRef,
        _ => OperandKind(type) == kind,
    };

    static object? ReadOperand(Type type, JsonElement value, Dictionary<string, TestObject> objects,
                               JsonElement record = default)
    {
        if (record.ValueKind == JsonValueKind.Object)
        {
            var result = Activator.CreateInstance(type)!;
            foreach (var leaf in record.GetProperty("leaves").EnumerateArray())
                SetRecordField(result, leaf.GetProperty("path"), 0, leaf, value.GetProperty(Text(leaf, "key")), objects);
            return result;
        }
        if (type.IsByRef && value.ValueKind == JsonValueKind.Object && value.TryGetProperty("slot", out _))
            return ReadOperand(type.GetElementType()!, value.GetProperty("value"), objects);
        return value.ValueKind == JsonValueKind.Object ? objects[Text(value, "object")].Value
            : type == typeof(int).MakeByRefType() ? FromBits(typeof(int), value.GetString()!)
            : type.IsValueType ? FromBits(type, value.GetString()!)
            : value.ValueKind == JsonValueKind.Null ? null : objects[value.GetString()!].Value;
    }

    static FieldInfo Member(object value, string name) =>
        value.GetType().GetField(name, BindingFlags.Public | BindingFlags.Instance | BindingFlags.DeclaredOnly)
        ?? throw new MissingFieldException(value.GetType().FullName, name);

    static void SetRecordField(object container, JsonElement path, int position, JsonElement leaf,
                               JsonElement data, Dictionary<string, TestObject> objects)
    {
        var field = Member(container, path[position].GetString()!);
        if (position + 1 == path.GetArrayLength())
        {
            if (!MatchesOperand(field.FieldType, Text(leaf, "kind")))
                throw new InvalidOperationException($"Managed record leaf differs for {field.Name}");
            field.SetValue(container, ReadOperand(field.FieldType, data, objects));
        }
        else
        {
            var nested = field.GetValue(container)!;
            SetRecordField(nested, path, position + 1, leaf, data, objects);
            field.SetValue(container, nested);
        }
    }

    static string ReferenceBits(object value, Dictionary<object, string> identities)
        => identities.TryGetValue(value, out var label) ? label
            : value is string text ? "literal:" + Bits(text)
            : throw new InvalidOperationException("Managed reference escaped the fixture inventory");

    static Dictionary<string, string?> EncodeRecord(object record, JsonElement spec, Dictionary<object, string> identities)
    {
        var fields = new Dictionary<string, string?>();
        foreach (var leaf in spec.GetProperty("leaves").EnumerateArray())
        {
            object? value = record;
            foreach (var name in leaf.GetProperty("path").EnumerateArray())
                value = Member(value!, name.GetString()!).GetValue(value);
            var reference = Text(leaf, "kind").StartsWith("ref:", StringComparison.Ordinal);
            fields.Add(Text(leaf, "key"), value is null ? null : reference ? ReferenceBits(value, identities) : Bits(value));
        }
        return fields;
    }

    static TestObject CreateObject(JsonElement spec)
    {
        var fields = new Dictionary<string, FieldInfo[]>();
        if (spec.TryGetProperty("boxedScalar", out var scalar))
            return new TestObject(FromBits(ResolveType(scalar.GetString()!), Text(spec, "bits")), fields);
        if (spec.TryGetProperty("kind", out var kind) && kind.GetString() == "object")
            return new TestObject(new object(), fields);
        if (spec.TryGetProperty("utf16", out var utf16))
        {
            var bytes = Convert.FromHexString(utf16.GetString()!);
            var chars = new char[bytes.Length / 2];
            for (var i = 0; i < chars.Length; i++)
                chars[i] = (char)(bytes[2 * i] | bytes[2 * i + 1] << 8);
            return new TestObject(new string(chars), fields);
        }
        if (spec.TryGetProperty("length", out var length))
        {
            var element = ResolveType(Text(spec, "type")).GetElementType()!;
            var array = Array.CreateInstance(element, length.GetInt32());
            if (spec.TryGetProperty("elements", out var elements))
            {
                var index = 0;
                foreach (var bits in elements.GetProperty("data").EnumerateArray())
                    array.SetValue(FromBits(element, bits.GetString()!), index++);
            }
            return new TestObject(array, fields);
        }
        var nameOfType = Text(spec, "type");
        // An exact native no-op may have no projected declaration in the source tree.
        var type = nameOfType.Contains('<') ? ResolveType(nameOfType) : typeof(Trace).Assembly.GetType(nameOfType);
        if (type is null && !spec.TryGetProperty("noopOnly", out _))
            throw new TypeLoadException(nameOfType);
        var receiver = type is null ? new object() : RuntimeHelpers.GetUninitializedObject(type);
        foreach (var item in spec.GetProperty("fields").EnumerateObject())
        {
            var names = item.Value.TryGetProperty("path", out var path)
                ? path.EnumerateArray().Select(part => part.GetString()!).ToArray()
                : new[] { Text(item.Value, "name") };
            var owner = item.Value.TryGetProperty("declaringType", out var declaringType)
                ? ResolveType(declaringType.GetString()!)
                : type ?? throw new MissingFieldException(nameOfType, item.Name);
            if (!owner.IsInstanceOfType(receiver))
                throw new InvalidOperationException($"Managed field declaring class differs for {item.Name}");
            var chain = new List<FieldInfo>();
            foreach (var name in names)
            {
                var field = owner.GetField(name, BindingFlags.Public | BindingFlags.Instance | BindingFlags.DeclaredOnly)
                    ?? throw new MissingFieldException(owner.FullName, name);
                chain.Add(field);
                owner = field.FieldType;
            }
            if (!MatchesOperand(owner, Text(item.Value, "kind")))
                throw new InvalidOperationException($"Managed field signature differs for {item.Name}");
            fields.Add(item.Name, chain.ToArray());
        }
        return new TestObject(receiver, fields);
    }

    static MethodInfo BindMethod(JsonElement spec)
    {
        var type = typeof(Trace).Assembly.GetType(Text(spec, "type"), throwOnError: true)!;
        var method = type.GetMethod(Text(spec, "name"), BindingFlags.Public | BindingFlags.Static | BindingFlags.Instance)
            ?? throw new MissingMethodException(type.FullName, Text(spec, "name"));
        var args = spec.GetProperty("args").EnumerateArray().ToArray();
        var parameters = method.GetParameters();
        if (method.IsStatic == spec.GetProperty("instance").GetBoolean()
            || !Matches(method.ReturnType, spec.GetProperty("result"))
            || args.Length != parameters.Length
            || !parameters.Zip(args, (param, arg) => Matches(param.ParameterType, arg)).All(match => match))
            throw new InvalidOperationException($"Managed signature differs for {method.Name}");
        return method;
    }

    static string[] TraceRecord(object result, JsonElement shape)
        => shape.GetProperty("members").EnumerateArray().Select(member =>
        {
            var value = member.GetProperty("path").EnumerateArray().Aggregate(result,
                (target, field) => target.GetType().GetField(field.GetString()!)!.GetValue(target)!);
            return Bits(value);
        }).ToArray();

    // MethodInfo.Invoke copies ref/out arguments back only on normal return.
    // Use typed locals and a finally block to observe writes preceding a throw.
    static Func<object?, object?[], object?> ByRefInvoker(MethodInfo method, int[] aliases)
    {
        var receiver = Expression.Parameter(typeof(object));
        var arguments = Expression.Parameter(typeof(object[]));
        var locals = new List<ParameterExpression>();
        var setup = new List<Expression>();
        var writeback = new List<Expression>();
        var operands = new List<Expression>();
        foreach (var parameter in method.GetParameters())
        {
            var slot = Expression.ArrayAccess(arguments, Expression.Constant(parameter.Position));
            var type = parameter.ParameterType;
            if (!type.IsByRef)
            {
                operands.Add(Expression.Convert(slot, type));
                continue;
            }
            var first = aliases[parameter.Position];
            ParameterExpression local;
            if (first == parameter.Position)
            {
                local = Expression.Variable(type.GetElementType()!);
                locals.Add(local);
                setup.Add(Expression.Assign(local, Expression.Convert(slot, local.Type)));
            }
            else
                local = (ParameterExpression)operands[first];
            operands.Add(local);
            writeback.Add(Expression.Assign(slot, Expression.Convert(local, typeof(object))));
        }
        var owner = method.DeclaringType!;
        Expression? target = method.IsStatic ? null : owner.IsValueType
            ? Expression.Unbox(receiver, owner) : Expression.Convert(receiver, owner);
        var call = Expression.Call(target, method, operands);
        Expression result = method.ReturnType == typeof(void)
            ? Expression.Block(call, Expression.Constant(null, typeof(object)))
            : Expression.Convert(call, typeof(object));
        setup.Add(Expression.TryFinally(result, Expression.Block(writeback)));
        return Expression.Lambda<Func<object?, object?[], object?>>(
            Expression.Block(locals, setup), receiver, arguments).Compile();
    }

    static void Main(string[] args)
    {
        using var document = JsonDocument.Parse(File.ReadAllBytes(args[0]));
        var root = document.RootElement;
        using var output = new StreamWriter(args[1]) { NewLine = "\n" };
        var index = -1;
        foreach (var sequence in root.GetProperty("sequences").EnumerateArray())
        {
            ++index;
            try
            {
                if (!sequence.TryGetProperty("isolateStatics", out var isolated) || !isolated.GetBoolean())
                    RunSequence(root, sequence, output);
                else
                {
                    // The same verified DLL, with its own static constructor state.
                    var context = new System.Runtime.Loader.AssemblyLoadContext(null, isCollectible: true);
                    try
                    {
                        var assembly = context.LoadFromAssemblyPath(typeof(Trace).Assembly.Location);
                        var entry = assembly.GetType(typeof(Trace).FullName!, throwOnError: true)!
                            .GetMethod(nameof(RunSequence), BindingFlags.Static | BindingFlags.NonPublic)!;
                        entry.Invoke(null, new object[] { root, sequence, output });
                    }
                    finally { context.Unload(); }
                }
            }
            catch (Exception)
            {
                Console.Error.WriteLine($"Managed sequence {index} failed");
                throw;
            }
        }
    }

    static void RunSequence(JsonElement root, JsonElement sequence, TextWriter output)
    {
        var selected = sequence.GetProperty("steps").EnumerateArray()
            .Select(step => step.GetProperty("method").GetRawText()).Distinct();
        var methods = selected.ToDictionary(id => int.Parse(id, CultureInfo.InvariantCulture), id =>
        {
            var item = root.GetProperty("methods").GetProperty(id);
            return (method: item.GetProperty("nativeNoop").GetBoolean() ? null : BindMethod(item),
                    resultShape: item.GetProperty("result"));
        });
        var invokers = new Dictionary<(MethodInfo, string), Func<object?, object?[], object?>>();
        {
            var declarations = sequence.GetProperty("objects");
            boundaryDeclarations = declarations;
            var objects = declarations.EnumerateObject()
                .ToDictionary(item => item.Name, item => CreateObject(item.Value));
            var identities = objects.ToDictionary(item => item.Value.Value, item => item.Key, ReferenceEqualityComparer.Instance);
            foreach (var (name, obj) in objects)
            {
                foreach (var (key, field) in obj.Fields)
                {
                    var spec = declarations.GetProperty(name).GetProperty("fields").GetProperty(key);
                    spec.TryGetProperty("record", out var record);
                    SetField(obj.Value, field, 0, ReadOperand(field[^1].FieldType, spec.GetProperty("value"), objects, record));
                }
            }
            var useHeap = sequence.TryGetProperty("heap", out var heap);
            if (useHeap)
                ResetStatics(heap);
            foreach (var step in sequence.GetProperty("steps").EnumerateArray())
            {
                root.TryGetProperty("boundary", out var boundary);
                StartBoundary(boundary.ValueKind == JsonValueKind.Object ? boundary.GetProperty("targets") : default,
                              step, objects, identities);
                var id = step.GetProperty("method");
                var (method, resultShape) = methods[id.GetInt32()];
                var spec = root.GetProperty("methods").GetProperty(id.GetRawText());
                object? result = null;
                string? exception = null;
                var byref = new List<(object? Value, bool Reference)>();
                if (method is not null)
                {
                    var receiver = method.IsStatic ? null : objects[Text(step, "receiver")].Value;
                    spec.TryGetProperty("argumentRecords", out var records);
                    var argsSpec = step.GetProperty("args").EnumerateArray().ToArray();
                    var parameters = method.GetParameters();
                    var arguments = argsSpec.Zip(parameters, (arg, param) =>
                        {
                            JsonElement record = default;
                            if (records.ValueKind == JsonValueKind.Object)
                                records.TryGetProperty(param.Position.ToString(CultureInfo.InvariantCulture), out record);
                            return ReadOperand(param.ParameterType, arg, objects, record);
                        })
                        .ToArray();
                    try
                    {
                        if (parameters.Any(p => p.ParameterType.IsByRef))
                        {
                            var aliases = argsSpec.Select((arg, i) => arg.ValueKind == JsonValueKind.Object
                                && arg.TryGetProperty("slot", out var slot) ? slot.GetInt32() : i).ToArray();
                            var key = (method, string.Join(",", aliases));
                            if (!invokers.TryGetValue(key, out var invoke))
                                invokers.Add(key, invoke = ByRefInvoker(method, aliases));
                            try { result = invoke(receiver, arguments); }
                            catch (Exception error) { throw new TargetInvocationException(error); }
                        }
                        else
                            result = method.Invoke(receiver, arguments);
                    }
                    catch (TargetInvocationException error) when (error.InnerException is BoundaryThrown scripted)
                    {
                        exception = scripted.Kind;
                    }
                    catch (TargetInvocationException error) when (error.InnerException is NullReferenceException or IndexOutOfRangeException or ArrayTypeMismatchException or System.IO.IOException
                        or OverflowException or ObjectDisposedException or System.Net.Sockets.SocketException or System.Security.SecurityException
                        or System.Security.Cryptography.CryptographicException or UnauthorizedAccessException
                        || error.InnerException is InvalidOperationException scriptedError && boundaryExceptions.ContainsKey(scriptedError))
                    {
                        exception = error.InnerException.GetType().Name;
                    }
                    for (int i = 0; i < parameters.Length; i++)
                    {
                        if (!parameters[i].ParameterType.IsByRef)
                            continue;
                        if (argsSpec[i].ValueKind == JsonValueKind.Object && argsSpec[i].TryGetProperty("object", out _))
                        {
                            var name = Text(argsSpec[i], "object");
                            objects[name] = objects[name] with { Value = arguments[i]! };
                        }
                        else
                            byref.Add((arguments[i], !parameters[i].ParameterType.GetElementType()!.IsValueType));
                    }
                }
                if (useHeap)
                {
                    spec.TryGetProperty("resultRecord", out var resultRecord);
                    var snapshot = HeapSnapshot(result, resultShape, objects, heap, resultRecord, byref, identities);
                    AddCallEffects(snapshot, exception);
                    output.WriteLine(JsonSerializer.Serialize(snapshot));
                    continue;
                }
                object? FieldBits(FieldInfo[] path, object obj, JsonElement fieldSpec)
                {
                    var value = path.Aggregate(obj, (target, field) => field.GetValue(target)!);
                    if (fieldSpec.TryGetProperty("record", out var record))
                        return EncodeRecord(value!, record, identities);
                    return value is null ? null : path[^1].FieldType.IsValueType ? Bits(value) : ReferenceBits(value, identities);
                }
                var states = objects.ToDictionary(item => item.Key, item =>
                {
                    var state = item.Value.Fields.ToDictionary(f => f.Key, f => FieldBits(f.Value, item.Value.Value,
                        declarations.GetProperty(item.Key).GetProperty("fields").GetProperty(f.Key)));
                    if (item.Value.Value is string text)
                        state["utf16"] = Bits(text);
                    // Vector fixtures report every element after the call.
                    if (item.Value.Value is Array array)
                    {
                        var spec = declarations.GetProperty(item.Key);
                        var indices = Enumerable.Range(0, array.Length);
                        if (spec.TryGetProperty("referenceItems", out _))
                            state["elements"] = indices.Select(i => array.GetValue(i) is object value
                                ? ReferenceBits(value, identities) : null).ToArray();
                        else if (spec.TryGetProperty("recordItems", out var record))
                            state["elements"] = indices.Select(i => EncodeRecord(array.GetValue(i)!, record, identities)).ToArray();
                        else if (spec.TryGetProperty("elements", out _))
                            state["elements"] = indices.Select(i => Bits(array.GetValue(i)!)).ToArray();
                    }
                    return state;
                });
                var resultKind = resultShape.ValueKind == JsonValueKind.String ? resultShape.GetString()! : "";
                object? bits = result is null ? null : resultShape.ValueKind == JsonValueKind.Object
                    ? TraceRecord(result, resultShape) : resultKind == "record"
                    ? EncodeRecord(result, spec.GetProperty("resultRecord"), identities)
                    : resultKind.StartsWith("ref:", StringComparison.Ordinal) ? ReferenceBits(result, identities) : Bits(result);
                var trace = new Dictionary<string, object?> { ["result"] = bits, ["objects"] = states };
                if (byref.Count != 0)
                    trace["byref"] = byref.Select(slot => slot.Value is null ? null
                        : slot.Reference ? ReferenceBits(slot.Value, identities) : Bits(slot.Value)).ToArray();
                AddCallEffects(trace, exception);
                output.WriteLine(JsonSerializer.Serialize(trace));
            }
        }
    }

    static void AddCallEffects(Dictionary<string, object?> trace, string? exception)
    {
        AddBoundaryEffects(trace);
        if (exception is not null)
            trace["exception"] = exception;
    }
}
