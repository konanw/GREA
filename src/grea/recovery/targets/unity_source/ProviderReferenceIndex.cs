// Read the API used by the compiler without loading or executing provider code.
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;

internal static class ProviderReferenceIndex
{
    static string MetadataName(INamedTypeSymbol type)
    {
        if (type.ContainingType != null)
            return MetadataName(type.ContainingType) + "+" + type.MetadataName;
        return (type.ContainingNamespace.IsGlobalNamespace ? "" : type.ContainingNamespace.ToDisplayString() + ".")
            + type.MetadataName;
    }

    static IEnumerable<ITypeSymbol> Arguments(INamedTypeSymbol type) =>
        (type.ContainingType == null ? Enumerable.Empty<ITypeSymbol>() : Arguments(type.ContainingType))
            .Concat(type.TypeArguments);

    static string SignatureType(ITypeSymbol type, bool declarationOnly)
    {
        switch (type)
        {
            case IArrayTypeSymbol array:
                return SignatureType(array.ElementType, declarationOnly) + "[" + (array.IsSZArray ? "" :
                    array.Rank == 1 ? "*" : new string(',', array.Rank - 1)) + "]";
            case IPointerTypeSymbol pointer:
                return SignatureType(pointer.PointedAtType, declarationOnly) + "*";
            case ITypeParameterSymbol parameter:
                return (parameter.TypeParameterKind == TypeParameterKind.Method ? "!!" : "!")
                    + (parameter.Ordinal + (parameter.ContainingType?.ContainingType == null
                        || parameter.TypeParameterKind == TypeParameterKind.Method ? 0 :
                        Arguments(parameter.ContainingType.ContainingType).Count()));
            // CLI primitive encodings survive a stripped original core library,
            // and the C# closure renders those as the target's primitive types.
            case INamedTypeSymbol named when named.TypeKind != TypeKind.Error ||
                                            declarationOnly && named.SpecialType != SpecialType.None:
                var args = Arguments(named).Select(t => SignatureType(t, declarationOnly)).ToArray();
                return MetadataName(named.OriginalDefinition) + (args.Length == 0 ? "" : "<" + string.Join(",", args) + ">");
            default:
                return "?";
        }
    }

    static string WithRef(ITypeSymbol type, RefKind kind, bool declarationOnly) =>
        (kind == RefKind.None ? "" : kind.ToString().ToLowerInvariant() + " ") + SignatureType(type, declarationOnly);

    static string Shape(IMethodSymbol method) => method.MethodKind switch
    {
        MethodKind.Constructor => "constructor",
        MethodKind.StaticConstructor => "static-constructor",
        MethodKind.EventAdd => "event-add",
        MethodKind.EventRemove => "event-remove",
        MethodKind.PropertyGet => "property-get",
        MethodKind.PropertySet when method.IsInitOnly => "property-init",
        MethodKind.PropertySet => "property-set",
        _ => "method",
    };

    static string Access(ISymbol member) => member.DeclaredAccessibility.ToString();
    static string Kind(INamedTypeSymbol type, bool declarationOnly)
    {
        if (declarationOnly && type.TypeKind == TypeKind.Class && type.BaseType != null)
            return MetadataName(type.BaseType) switch
            {
                "System.Enum" => "Enum",
                "System.ValueType" => "Struct",
                "System.MulticastDelegate" or "System.Delegate" => "Delegate",
                _ => "Class",
            };
        return type.TypeKind.ToString();
    }

    static IEnumerable<string[]> BaseClasses(INamedTypeSymbol type)
    {
        for (var parent = type.BaseType; parent != null && parent.TypeKind != TypeKind.Error; parent = parent.BaseType)
            yield return new[] { parent.ContainingAssembly.Name, MetadataName(parent.OriginalDefinition) };
    }

    static object Method(IMethodSymbol method, bool declarationOnly) => new
    {
        shape = Shape(method), access = Access(method), isStatic = method.IsStatic, arity = method.Arity,
        result = WithRef(method.ReturnType, method.RefKind, declarationOnly),
        parameters = method.Parameters.Select(p => WithRef(p.Type, p.RefKind, declarationOnly)).ToArray(),
        requiresUnsafe = RequiresUnsafe(method.ReturnType) || method.Parameters.Any(p => RequiresUnsafe(p.Type))
    };

    static bool RequiresUnsafe(ITypeSymbol type) => type is IPointerTypeSymbol or IFunctionPointerTypeSymbol
        || type is IArrayTypeSymbol array && RequiresUnsafe(array.ElementType);

    static PortableExecutableReference Reference(JsonElement row)
    {
        string path = row.GetProperty("path").GetString();
        byte[] bytes = File.ReadAllBytes(path);
        if (!string.Equals(Convert.ToHexString(SHA256.HashData(bytes)), row.GetProperty("sha256").GetString(),
                           StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Compilation reference SHA-256 differs: " + path);
        return MetadataReference.CreateFromImage(bytes, filePath: path);
    }

    static Dictionary<string, IAssemblySymbol> DeclarationOwners(JsonElement input, PortableExecutableReference[] targets,
        CSharpCompilationOptions options)
    {
        if (!input.TryGetProperty("assemblies", out var assemblies))
            return new Dictionary<string, IAssemblySymbol>(StringComparer.Ordinal);
        var declarations = assemblies.EnumerateArray().Select(Reference).ToArray();
        var context = input.GetProperty("references").EnumerateArray().Select(Reference).ToArray();
        var compilation = CSharpCompilation.Create("Declarations",
            references: (context.Length > 0 ? context : targets).Concat(declarations), options: options);
        return declarations.Select(r => (IAssemblySymbol)compilation.GetAssemblyOrModuleSymbol(r))
            .ToDictionary(a => a.Name, StringComparer.Ordinal);
    }

    static void Main(string[] args)
    {
        using var request = JsonDocument.Parse(File.ReadAllText(args[0]));
        var root = request.RootElement;
        var refs = root.GetProperty("references").EnumerateArray().Select(Reference).ToArray();
        var options = new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary)
            .WithMetadataImportOptions(MetadataImportOptions.All);
        var compilation = CSharpCompilation.Create("GreaProviderReferenceIndex", references: refs, options: options);
        var assemblies = refs.Select(r => (IAssemblySymbol)compilation.GetAssemblyOrModuleSymbol(r))
            .ToDictionary(a => a.Name, StringComparer.Ordinal);
        var declarations = DeclarationOwners(root.GetProperty("declarations"), refs, options);
        var result = new Dictionary<int, object>();
        foreach (var row in root.GetProperty("types").EnumerateArray())
        {
            int index = row[0].GetInt32();
            string name = row[1].GetString(), assembly = row[2].GetString();
            // Bind the full metadata name that the emitted C# will resolve. A
            // target SDK can split an original image across different assemblies.
            INamedTypeSymbol type = compilation.GetTypeByMetadataName(name);
            if (type != null && assembly != null && assemblies.TryGetValue(assembly, out var owner))
            {
                var original = owner.GetTypeByMetadataName(name) ?? owner.ResolveForwardedType(name);
                if (original != null && !SymbolEqualityComparer.Default.Equals(original, type))
                    continue;
            }
            bool declarationOnly = false;
            if (type == null && assembly != null && declarations.TryGetValue(assembly, out var declarer) &&
                !assemblies.ContainsKey(assembly) &&
                !assemblies.Values.Any(a => a.GetTypeByMetadataName(name) != null || a.ResolveForwardedType(name) != null))
            {
                type = declarer.GetTypeByMetadataName(name);
                declarationOnly = true;
            }
            if (type == null || type.TypeKind == TypeKind.Error || declarationOnly &&
                (type.ContainingType != null || type.DeclaredAccessibility != Accessibility.Public))
                continue;
            var members = type.GetMembers();
            // Accessors must be indexed as accessors even when their metadata names
            // happen to coincide with names that an ordinary method can use.
            var methods = members.OfType<IMethodSymbol>().Concat(members.OfType<IPropertySymbol>()
                .SelectMany(p => new[] { p.GetMethod, p.SetMethod }).Where(m => m != null))
                .Concat(members.OfType<IEventSymbol>().SelectMany(e => new[] { e.AddMethod, e.RemoveMethod })
                    .Where(m => m != null)).Distinct<IMethodSymbol>(SymbolEqualityComparer.Default);
            result.Add(index, new
            {
                assembly = type.ContainingAssembly.Name, kind = Kind(type, declarationOnly), isAbstract = type.IsAbstract,
                declarationOnly,
                baseClasses = BaseClasses(type).ToArray(),
                methods = methods.GroupBy(m => m.MetadataName).ToDictionary(g => g.Key,
                    g => g.Select(m => Method(m, declarationOnly)).ToArray()),
                fields = members.OfType<IFieldSymbol>().GroupBy(f => f.MetadataName).ToDictionary(g => g.Key,
                    g => g.Select(f => new { access = Access(f), isStatic = f.IsStatic, type = SignatureType(f.Type, declarationOnly),
                        isConst = f.IsConst, isReadOnly = f.IsReadOnly }).ToArray())
            });
        }
        File.WriteAllText(root.GetProperty("output").GetString(), JsonSerializer.Serialize(result));
    }
}
