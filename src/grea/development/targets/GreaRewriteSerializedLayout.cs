// Static serialization signatures. Bind declarations and field types without emitting project assemblies.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static class GreaRewriteSerializedLayout
{
    const string Behaviour = "UnityEngine.MonoBehaviour";
    const string Scriptable = "UnityEngine.ScriptableObject";
    const string UnityObject = "UnityEngine.Object";
    const string SerializeField = "UnityEngine.SerializeField";
    const string SerializeReference = "UnityEngine.SerializeReference";
    const string FormerName = "UnityEngine.Serialization.FormerlySerializedAsAttribute";
    const string Serializable = "System.SerializableAttribute";
    const string NonSerialized = "System.NonSerializedAttribute";
    const string UnityStubs = @"
namespace UnityEngine {
    public class Object {}
    public class MonoBehaviour : Object {}
    public class ScriptableObject : Object {}
    public sealed class SerializeField : System.Attribute {}
    public sealed class SerializeReference : System.Attribute {}
}
namespace UnityEngine.Serialization {
    [System.AttributeUsage(System.AttributeTargets.Field, AllowMultiple = true)]
    public sealed class FormerlySerializedAsAttribute : System.Attribute {
        public FormerlySerializedAsAttribute(string oldName) {}
    }
}";

    static readonly CSharpCompilationOptions Options = new CSharpCompilationOptions(
        OutputKind.DynamicallyLinkedLibrary, allowUnsafe: true, metadataImportOptions: MetadataImportOptions.All);

    // Declaration binding needs const values for attributes, but no executable code or nonconstant initializers.
    // Drop these subtrees before keeping an assembly's trees in memory.
    sealed class DeclarationTree : CSharpSyntaxRewriter
    {
        public override SyntaxNode VisitBlock(BlockSyntax node) => SyntaxFactory.Block();
        public override SyntaxNode VisitArrowExpressionClause(ArrowExpressionClauseSyntax node) =>
            node.WithExpression(SyntaxFactory.LiteralExpression(SyntaxKind.DefaultLiteralExpression));
        public override SyntaxNode VisitEqualsValueClause(EqualsValueClauseSyntax node) =>
            node.Parent is VariableDeclaratorSyntax v && v.Parent?.Parent is FieldDeclarationSyntax field &&
                !field.Modifiers.Any(SyntaxKind.ConstKeyword) ? null : base.VisitEqualsValueClause(node);
    }

    static string Text(JsonNode node, string key) => (string)node[key];
    static IEnumerable<string> Strings(JsonNode array) => array.AsArray().Select(value => (string)value);
    static string FullName(ISymbol symbol) => symbol.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat);
    static bool Has(ISymbol symbol, string name) =>
        symbol.GetAttributes().Any(attribute => attribute.AttributeClass != null && FullName(attribute.AttributeClass) == name);

    static IEnumerable<INamedTypeSymbol> Hierarchy(INamedTypeSymbol type)
    {
        var seen = new HashSet<INamedTypeSymbol>(SymbolEqualityComparer.Default);
        for (var current = type; current != null && seen.Add(current); current = current.BaseType)
            yield return current;
    }

    static string Kind(INamedTypeSymbol type)
    {
        foreach (var current in Hierarchy(type))
        {
            var name = FullName(current);
            if (name == Behaviour || name == Scriptable)
                return name;
        }
        return Has(type, Serializable) ? "serializable" : "ordinary";
    }

    static INamedTypeSymbol Element(ITypeSymbol type)
    {
        if (type is IArrayTypeSymbol array)
            return array.Rank == 1 && !(array.ElementType is IArrayTypeSymbol)
                ? array.ElementType as INamedTypeSymbol : null;
        if (type is INamedTypeSymbol named && FullName(named.OriginalDefinition) == "System.Collections.Generic.List<T>")
            return named.TypeArguments[0] as INamedTypeSymbol;
        return type as INamedTypeSymbol;
    }

    static bool CanSerialize(ITypeSymbol type, bool managed)
    {
        // Retain unresolved declared types as evidence. A rewritten field that stops binding is also a change.
        var element = Element(type);
        if (element == null || element.IsRefLikeType || element.IsTupleType)
            return false;
        if (element.TypeKind == TypeKind.Error)
            return true;
        if (Hierarchy(element).Any(t => FullName(t) == UnityObject))
            return !managed;
        if (managed)
            return element.TypeKind == TypeKind.Interface || element.SpecialType == SpecialType.System_Object ||
                (element.TypeKind == TypeKind.Class && Has(element, Serializable));
        if (element.TypeKind == TypeKind.Enum)
            return element.EnumUnderlyingType.SpecialType is not (SpecialType.System_Int64 or SpecialType.System_UInt64);
        if (element.SpecialType is >= SpecialType.System_Boolean and <= SpecialType.System_Double
            || element.SpecialType == SpecialType.System_String)
            return true;
        if (element.TypeKind is not (TypeKind.Class or TypeKind.Struct) || element.SpecialType != SpecialType.None)
            return false;
        // BCL containers and engine-native serialized values differ from inline project types.
        var ns = element.ContainingNamespace.ToDisplayString();
        if (ns.StartsWith("System", StringComparison.Ordinal) && (ns == "System" || ns.StartsWith("System.")))
            return false;
        return Has(element, Serializable) || ns == "UnityEngine" || ns.StartsWith("UnityEngine.");
    }

    static bool Unresolved(ITypeSymbol type) => type.TypeKind == TypeKind.Error ||
        (type is IArrayTypeSymbol array && Unresolved(array.ElementType)) ||
        (type is INamedTypeSymbol named && (named.TypeArguments.Any(Unresolved) ||
            (named.ContainingType != null && Unresolved(named.ContainingType))));

    static string TypeIdentity(ITypeSymbol type)
    {
        if (type is IArrayTypeSymbol array)
            return TypeIdentity(array.ElementType) + "[" + new string(',', array.Rank - 1) + "]";
        if (type is INamedTypeSymbol named && named.TypeKind != TypeKind.Error)
        {
            var owner = named.ContainingAssembly.Name;
            var definition = named.ContainingType == null ? owner + ":" + FullName(named.OriginalDefinition)
                : TypeIdentity(named.ContainingType) + "+" + named.MetadataName;
            var arguments = named.TypeArguments.Length == 0 ? "" : "[" + string.Join(", ", named.TypeArguments.Select(TypeIdentity)) + "]";
            return definition + arguments;
        }
        return FullName(type);
    }

    static JsonObject Locate(INamedTypeSymbol symbol, string path, JsonObject metas)
    {
        return new JsonObject {
            ["type"] = FullName(symbol), ["metadataName"] = MetadataName(symbol),
            ["assembly"] = symbol.ContainingAssembly.Name, ["path"] = path, ["guid"] = (string)metas[path],
            ["kind"] = Kind(symbol)
        };
    }

    static string MetadataName(INamedTypeSymbol type) => type.ContainingType != null
        ? MetadataName(type.ContainingType) + "+" + type.MetadataName
        : (type.ContainingNamespace.IsGlobalNamespace ? "" : type.ContainingNamespace.ToDisplayString() + ".") + type.MetadataName;

    static void Main(string[] args)
    {
        var input = JsonNode.Parse(File.ReadAllText(args[0]));
        var definitions = input["assemblies"].AsArray().ToDictionary(item => Text(item, "name"));
        var metas = input["metas"].AsObject();
        var metadata = new Dictionary<string, MetadataReference>(StringComparer.Ordinal);
        MetadataReference Reference(string path)
        {
            if (!metadata.TryGetValue(path, out var value))
                metadata[path] = value = MetadataReference.CreateFromFile(path);
            return value;
        }
        var framework = Strings(input["frameworkReferences"]).Select(Reference).ToList();
        var fallback = CSharpCompilation.Create("GreaSerializationUnityApi", new[] { CSharpSyntaxTree.ParseText(UnityStubs) },
            framework, Options).ToMetadataReference();
        var built = new Dictionary<string, CSharpCompilation>();
        var visiting = new HashSet<string>();
        var bindings = new Dictionary<string, (CSharpCompilation Compilation, SyntaxTree Tree)>();
        int lines = 0;

        CSharpCompilation Build(string name)
        {
            if (built.TryGetValue(name, out var compilation))
                return compilation;
            if (!visiting.Add(name))
                throw new InvalidOperationException("Assembly reference cycle at " + name);
            var entry = definitions[name];
            var references = new List<MetadataReference>(framework);
            foreach (var path in Strings(entry["references"]))
            {
                // Unity projects can contain native plugins with a .dll extension.
                var reference = (PortableExecutableReference)Reference(path);
                try
                {
                    reference.GetMetadata();
                    references.Add(reference);
                }
                catch (BadImageFormatException) { }
            }
            references.AddRange(Strings(entry["projects"]).Select(dep => Build(dep).ToMetadataReference()));
            if ((bool)entry["stubUnity"])
                references.Add(fallback);
            var parse = new CSharpParseOptions(LanguageVersion.Latest, preprocessorSymbols: Strings(entry["defines"]));
            var trees = new List<SyntaxTree>();
            var root = Text(input, "root");
            foreach (var path in Strings(entry["files"]))
            {
                var text = File.ReadAllText(Path.Combine(root, path));
                lines += text.Count(c => c == '\n') + (text.Length > 0 && text[^1] != '\n' ? 1 : 0);
                var tree = CSharpSyntaxTree.ParseText(text, parse, path);
                trees.Add(tree.WithRootAndOptions(new DeclarationTree().Visit(tree.GetRoot()), parse));
            }
            compilation = CSharpCompilation.Create(name, trees, references, Options);
            foreach (var tree in trees)
                bindings.Add(tree.FilePath, (compilation, tree));
            visiting.Remove(name);
            return built[name] = compilation;
        }

        foreach (var name in definitions.Keys)
            Build(name);

        var output = new JsonArray();
        var scriptBindings = new JsonArray();
        var unresolvedScripts = new JsonArray();
        var managedMissing = new JsonArray();
        var seen = new HashSet<(string, string)>();

        void Include(INamedTypeSymbol type, string scriptPath = null)
        {
            var original = type.OriginalDefinition;
            var assembly = original.ContainingAssembly?.Name;
            if (assembly == null || !built.ContainsKey(assembly) || original.DeclaringSyntaxReferences.Length == 0 ||
                !seen.Add((assembly, MetadataName(original))))
                return;
            var paths = original.DeclaringSyntaxReferences.Select(r => r.SyntaxTree.FilePath).OrderBy(p => p, StringComparer.Ordinal).ToArray();
            var path = paths.FirstOrDefault(p => Path.GetFileNameWithoutExtension(p) == original.Name) ?? scriptPath ?? paths[0];
            var layout = Locate(original, path, metas);
            var fields = new JsonArray();
            layout["paths"] = JsonSerializer.SerializeToNode(paths.Distinct());
            layout["fields"] = fields;
            output.Add(layout);
            foreach (var owner in Hierarchy(original).Where(t => built.ContainsKey(t.ContainingAssembly?.Name ?? "")))
            foreach (var field in owner.GetMembers().OfType<IFieldSymbol>())
            {
                var marked = Has(field, SerializeField);
                var managed = Has(field, SerializeReference);
                if (field.IsStatic || field.IsConst || field.IsReadOnly || Has(field, NonSerialized) ||
                    (field.DeclaredAccessibility != Accessibility.Public && !marked && !managed) ||
                    !CanSerialize(field.Type, managed))
                    continue;
                var names = field.GetAttributes().Where(a => a.AttributeClass != null && FullName(a.AttributeClass) == FormerName)
                    .Select(a => a.ConstructorArguments.FirstOrDefault().Value as string).Where(s => s != null)
                    .OrderBy(s => s, StringComparer.Ordinal);
                var fieldPath = field.Locations.FirstOrDefault(l => l.IsInSource)?.SourceTree?.FilePath ?? path;
                fields.Add(new JsonObject {
                    ["name"] = field.Name, ["type"] = FullName(field.Type), ["typeIdentity"] = TypeIdentity(field.Type),
                    ["serializeField"] = marked, ["serializeReference"] = managed,
                    ["formerlySerializedAs"] = JsonSerializer.SerializeToNode(names), ["unresolved"] = Unresolved(field.Type),
                    ["path"] = fieldPath, ["declaringType"] = FullName(owner)
                });
                var element = Element(field.Type);
                if (element != null && element.TypeKind != TypeKind.Error && Has(element, Serializable) &&
                    !Hierarchy(element).Any(t => FullName(t) == UnityObject))
                    Include(element);
            }
        }

        foreach (var script in Strings(input["scripts"]))
        {
            var (compilation, tree) = bindings[script];
            var model = compilation.GetSemanticModel(tree);
            var candidates = tree.GetRoot().DescendantNodes(n => n is CompilationUnitSyntax or BaseNamespaceDeclarationSyntax or TypeDeclarationSyntax)
                .OfType<TypeDeclarationSyntax>()
                .Select(n => model.GetDeclaredSymbol(n) as INamedTypeSymbol)
                .OfType<INamedTypeSymbol>().Where(t => Kind(t) is Behaviour or Scriptable)
                .Distinct<INamedTypeSymbol>(SymbolEqualityComparer.Default).ToList();
            var byName = candidates.Where(t => t.Name == Path.GetFileNameWithoutExtension(script)).ToList();
            var selected = byName.Count == 1 ? byName[0] : candidates.Count == 1 ? candidates[0] : null;
            if (selected != null)
            {
                scriptBindings.Add(Locate(selected, script, metas));
                Include(selected, script);
            }
            else
                unresolvedScripts.Add(new JsonObject { ["path"] = script, ["guid"] = (string)metas[script],
                    ["candidates"] = JsonSerializer.SerializeToNode(candidates.Select(FullName)) });
        }

        foreach (var want in input["wanted"].AsArray())
        {
            var name = Text(want, "name");
            var assembly = Text(want, "assembly");
            var type = built.TryGetValue(assembly, out var compilation) ? compilation.Assembly.GetTypeByMetadataName(name) : null;
            if (type != null)
                Include(type);
            else if ((bool?)want["managedRoot"] == true)
                managedMissing.Add(want.DeepClone());
            else
            {
                foreach (var alternate in built.Values.Select(c => c.Assembly.GetTypeByMetadataName(name)).OfType<INamedTypeSymbol>())
                    Include(alternate);
            }
        }

        File.WriteAllText(args[1], new JsonObject {
            ["types"] = output, ["scriptBindings"] = scriptBindings, ["unresolvedScripts"] = unresolvedScripts,
            ["unresolvedManagedRoots"] = managedMissing,
            ["files"] = bindings.Count, ["lines"] = lines
        }.ToJsonString());
    }
}
