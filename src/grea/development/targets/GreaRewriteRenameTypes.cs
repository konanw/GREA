using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static partial class GreaRewriteDelift
{
    sealed record TypeEdit(string Path, int Start, int End, string Old, string New);
    sealed record TypeMove(string Path, string Name);

    static partial void PlanWindowTypes(Request request, string resultPath)
    {
        var byFile = request.WindowTypes.ToLookup(row => row.SourceFile, StringComparer.Ordinal);
        var oldNames = request.WindowTypes.Select(row => row.OldName).ToHashSet(StringComparer.Ordinal);
        var byType = new Dictionary<(string Assembly, string QualifiedName), WindowType>();
        var edits = new HashSet<TypeEdit>();
        var moves = new HashSet<TypeMove>();
        var issues = new List<object>();
        var targets = new HashSet<string>(StringComparer.Ordinal);
        var emits = new Dictionary<string, EmitResult>(StringComparer.Ordinal);
        var metadata = new Dictionary<string, MetadataReference>(StringComparer.Ordinal);
        var output = Path.Combine(request.Work, "type-assemblies");
        Directory.CreateDirectory(output);

        MetadataReference Reference(string path)
        {
            if (!metadata.TryGetValue(path, out var reference))
                metadata[path] = reference = MetadataReference.CreateFromFile(path);
            return reference;
        }

        static (string, string) Identity(INamedTypeSymbol symbol) =>
            (symbol.ContainingAssembly.Name, symbol.OriginalDefinition.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat));

        var inputsByAssembly = request.InferPaths
            ? request.Assemblies.ToDictionary(spec => spec.Name, spec =>
                spec.Files.Select(file => (File: file, Tree: Load(file, CompilerOptions(spec).Parse))).ToArray())
            : null;
        var paths = request.InferPaths ? new PathSinks() : null;
        if (paths != null)
            foreach (var inputs in inputsByAssembly.Values)
                foreach (var (_, tree) in inputs)
                    paths.Index(tree.GetRoot());

        foreach (var spec in request.Assemblies)
        {
            if (!LanguageVersionFacts.TryParse(spec.LanguageVersion, out var language))
                throw new InvalidDataException("Unknown C# language version " + spec.LanguageVersion);
            var parse = new CSharpParseOptions(language, preprocessorSymbols: spec.Defines);
            var options = new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: spec.AllowUnsafe,
                checkOverflow: spec.CheckOverflow, nullableContextOptions: Enum.Parse<NullableContextOptions>(spec.Nullable, true),
                optimizationLevel: spec.Optimize ? OptimizationLevel.Release : OptimizationLevel.Debug);
            var inputs = inputsByAssembly?[spec.Name] ?? spec.Files.Select(file => (File: file, Tree: Load(file, parse))).ToArray();
            var dependencies = spec.Projects.Select(name => emits[name].Reference).OfType<MetadataReference>();
            var refs = request.FrameworkReferences.Concat(spec.References).Distinct(StringComparer.Ordinal).Select(Reference);
            var compilation = CSharpCompilation.Create(spec.Name, inputs.Select(row => row.Tree), refs.Concat(dependencies), options);
            var emitted = emits[spec.Name] = Emit(compilation, output, emits.Count, "types", spec.Projects, emits);
            if (!emitted.Success)
            {
                issues.Add(new { code = "TYPE_BASELINE_FAILED", assembly = spec.Name, errors = emitted.Errors });
                continue;
            }

            foreach (var (file, tree) in inputs.Where(x => x.File.Logical != null && byFile.Contains(x.File.Logical)))
            {
                var model = compilation.GetSemanticModel(tree);
                foreach (var row in byFile[file.Logical])
                {
                    var declarations = tree.GetRoot().DescendantNodes().OfType<ClassDeclarationSyntax>()
                        .Where(node => node.Identifier.ValueText == row.OldName && node.Parent is not TypeDeclarationSyntax)
                        .ToArray();
                    if (declarations.Length != 1 || model.GetDeclaredSymbol(declarations[0]) is not INamedTypeSymbol type ||
                        type.Arity != 0 || type.DeclaringSyntaxReferences.Length != 1)
                    {
                        issues.Add(new { code = "TYPE_DECLARATION_UNPROVEN", path = file.Logical, name = row.OldName });
                        continue;
                    }
                    if (type.ContainingNamespace.GetTypeMembers(row.NewName).Length > 0 || !byType.TryAdd(Identity(type), row))
                    {
                        issues.Add(new { code = "TYPE_DESTINATION_COLLISION", path = file.Logical, name = row.NewName });
                        continue;
                    }
                    targets.Add(file.Logical);
                    var declaration = declarations[0];
                    AddEdit(file.Logical, declaration.Identifier, row.NewName);
                    if (IsUnityType(type))
                    {
                        if (type.GetAttributes().Any(attr => attr.AttributeClass?.Name == "MovedFromAttribute") ||
                            compilation.GetTypeByMetadataName("UnityEngine.Scripting.APIUpdating.MovedFromAttribute") == null)
                        {
                            issues.Add(new { code = "TYPE_MIGRATION_ATTRIBUTE_UNPROVEN", path = file.Logical, name = row.OldName });
                            continue;
                        }
                        string priorNamespace = type.ContainingNamespace.IsGlobalNamespace ? "" : type.ContainingNamespace.ToDisplayString();
                        // Preserve the historical metadata value as a C# constant expression.
                        string attribute = "[global::UnityEngine.Scripting.APIUpdating.MovedFromAttribute(true, " +
                            JsonSerializer.Serialize(priorNamespace) + ", " + JsonSerializer.Serialize(spec.Name) +
                            ", " + JsonSerializer.Serialize(row.OldName[..1]) + " + " +
                            JsonSerializer.Serialize(row.OldName[1..]) + ")] ";
                        edits.Add(new TypeEdit(file.Logical, declaration.SpanStart, declaration.SpanStart, "", attribute));
                        moves.Add(new TypeMove(file.Logical, row.NewName));
                    }
                }
            }

            foreach (var (file, tree) in inputs)
            {
                var root = tree.GetRoot();
                var model = compilation.GetSemanticModel(tree);
                paths?.Collect(model, file.Logical);
                if (oldNames.Count == 0)
                    continue;
                foreach (var node in root.DescendantNodes())
                {
                    if (node is IdentifierNameSyntax identifier && oldNames.Contains(identifier.Identifier.ValueText))
                    {
                        if (model.GetAliasInfo(identifier) != null)
                            continue;
                        var info = model.GetSymbolInfo(identifier);
                        var type = info.Symbol as INamedTypeSymbol;
                        if (type == null && info.Symbol is IMethodSymbol method && method.MethodKind == MethodKind.Constructor)
                            type = method.ContainingType;
                        if (type != null && byType.TryGetValue(Identity(type), out var target))
                            AddEdit(file.Logical, identifier.Identifier, target.NewName);
                    }
                    else if (node is ConstructorDeclarationSyntax constructor && oldNames.Contains(constructor.Identifier.ValueText) &&
                             model.GetDeclaredSymbol(constructor) is IMethodSymbol method &&
                             byType.TryGetValue(Identity(method.ContainingType), out var target))
                        AddEdit(file.Logical, constructor.Identifier, target.NewName);
                    else if (node is DestructorDeclarationSyntax destructor && oldNames.Contains(destructor.Identifier.ValueText) &&
                             model.GetDeclaredSymbol(destructor) is IMethodSymbol finalizer &&
                             byType.TryGetValue(Identity(finalizer.ContainingType), out var owner))
                        AddEdit(file.Logical, destructor.Identifier, owner.NewName);
                }
            }
        }

        void AddEdit(string path, SyntaxToken token, string newName)
        {
            if (path == null)
                issues.Add(new { code = "TYPE_REFERENCE_OUTSIDE_PROJECT", name = token.ValueText });
            else
                edits.Add(new TypeEdit(path, token.SpanStart, token.Span.End, token.Text, newName));
        }

        File.WriteAllText(resultPath, JsonSerializer.Serialize(new {
            edits = edits.OrderBy(row => row.Path, StringComparer.Ordinal).ThenBy(row => row.Start),
            moves = moves.OrderBy(row => row.Path, StringComparer.Ordinal),
            targets = targets.OrderBy(path => path, StringComparer.Ordinal), pathSites = paths?.Finish(), issues
        }, Json));
    }

    static bool IsUnityType(INamedTypeSymbol type)
    {
        for (var parent = type.BaseType; parent != null; parent = parent.BaseType)
            if (parent.ToDisplayString() == "UnityEngine.Object")
                return true;
        return false;
    }
}
