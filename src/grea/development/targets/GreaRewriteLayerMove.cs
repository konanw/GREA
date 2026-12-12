using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static partial class GreaRewriteDelift
{
    const string MovedFrom = "UnityEngine.Scripting.APIUpdating.MovedFromAttribute";

    sealed record LayerRequest(AssemblySpec[] Assemblies, string[] FrameworkReferences, string Work, bool Analyse,
        bool Coupling, bool Imports, LayerRewriteOptions Transform, string[] SplitFiles);
    sealed record LayerType(string Key, string Name, string[] Bases, bool UnityObject, bool Serializable, bool AlreadyMoved,
        bool TopLevel, bool Attachable, int Lines, int Offset, string Kind, bool Static, bool SharedValue);
    sealed record LayerUse(string Assembly, string Type, bool Restricted);
    sealed record CouplingUse(string Source, string Assembly, string Type, string Kind, string Member, int Line);
    sealed record ImportEdit(int Start, int End, int Line);
    sealed record ImportEvidence(string Path, string Sha256, ImportEdit[] Edits);
    sealed record LayerFile(string Path, string Sha256, LayerType[] Types, LayerUse[] Uses, string[] Barriers,
        string[] ConditionalSymbols, CouplingUse[] Coupling);

    static partial void RunLayerMove(string[] args, ref bool handled)
    {
        if (args.Length != 3 || args[2] != "layer-move")
            return;
        handled = true;
        var request = JsonSerializer.Deserialize<LayerRequest>(File.ReadAllText(args[0]), Json);
        Directory.CreateDirectory(request.Work);
        var metadata = request.FrameworkReferences.Concat(request.Assemblies.SelectMany(a => a.References))
            .Distinct(StringComparer.Ordinal).ToDictionary(path => path, path => MetadataReference.CreateFromFile(path));
        var emitted = new Dictionary<string, EmitResult>(StringComparer.Ordinal);
        var references = new Dictionary<string, MetadataReference>(StringComparer.Ordinal);
        var assemblies = new List<object>();
        var transform = request.Transform == null ? null : new LayerTransforms(request.Transform);
        foreach (var spec in request.Assemblies)
        {
            var (parse, options) = CompilerOptions(spec);
            var inputs = spec.Files.Select(file => (Spec: file, Tree: Load(file, parse))).ToArray();
            var external = request.FrameworkReferences.Concat(spec.References).Distinct().Select(path => metadata[path]);
            var compilation = CSharpCompilation.Create(spec.Name, inputs.Select(input => input.Tree),
                external.Concat(spec.Projects.Select(name => references[name])), options);
            var unused = request.Imports || request.Coupling || request.SplitFiles != null ? new List<Diagnostic>() : null;
            var result = Emit(compilation, request.Work, assemblies.Count, "layer", spec.Projects, emitted,
                unused == null ? null : unused.Add);
            emitted.Add(spec.Name, result);
            references.Add(spec.Name, result.Reference ?? compilation.ToMetadataReference());

            if (result.Success)
                transform?.Observe(compilation, inputs);
            var rows = request.Analyse ? inputs.Select(input => LayerEvidence(compilation, input.Tree, request.Coupling)).ToArray() : null;
            var externalNames = request.Analyse ? external.Select(reference => compilation.GetAssemblyOrModuleSymbol(reference))
                .OfType<IAssemblySymbol>().Select(symbol => symbol.Name).Distinct().Order(StringComparer.Ordinal).ToArray() : null;
            var imports = unused == null ? null : UnusedEngineImports(compilation, unused, request.SplitFiles?.ToHashSet(StringComparer.Ordinal)).ToArray();
            assemblies.Add(new { spec.Name, result.Success, result.Errors, ExternalNames = externalNames, Files = rows, Imports = imports });
        }

        using var output = File.Create(args[1]);
        JsonSerializer.Serialize(output, new { assemblies, transform = transform?.Evidence() }, Json);
    }

    // Metadata names give the same key for source symbols and reference assemblies, including nested/generic types.
    static string MetadataName(INamedTypeSymbol type)
    {
        if (type.ContainingType != null)
            return MetadataName(type.ContainingType) + "+" + type.MetadataName;
        return type.ContainingNamespace.IsGlobalNamespace ? type.MetadataName
            : type.ContainingNamespace.ToDisplayString() + "." + type.MetadataName;
    }

    static IEnumerable<INamedTypeSymbol> BaseTypes(INamedTypeSymbol type)
    {
        for (var current = type.BaseType; current != null; current = current.BaseType)
            yield return current;
    }

    static bool Restricted(ISymbol symbol) => symbol.DeclaredAccessibility is Accessibility.Internal
        or Accessibility.ProtectedAndInternal;

    static IEnumerable<ImportEvidence> UnusedEngineImports(CSharpCompilation compilation, List<Diagnostic> diagnostics, HashSet<string> splitFiles)
    {
        foreach (var group in diagnostics.GroupBy(d => d.Location.SourceTree))
        {
            var tree = group.Key;
            var root = tree.GetRoot();
            if (root.ContainsDirectives)
                continue;
            var model = compilation.GetSemanticModel(tree);
            var text = tree.GetText();
            var edits = new List<ImportEdit>();
            foreach (var diagnostic in group)
            {
                var span = diagnostic.Location.SourceSpan;
                if (root.FindNode(span, getInnermostNodeForTie: true) is not UsingDirectiveSyntax directive
                    || directive.Name is null || directive.Alias != null || directive.StaticKeyword.RawKind != 0
                    || directive.GlobalKeyword.RawKind != 0 || directive.DescendantTrivia().Any(trivia =>
                        directive.Span.Contains(trivia.Span) && !trivia.IsKind(SyntaxKind.WhitespaceTrivia)))
                    continue;
                if (model.GetSymbolInfo(directive.Name).Symbol is not INamespaceSymbol ns
                    || ns.ToDisplayString().Split('.')[0] is not ("UnityEngine" or "UnityEditor")
                        && splitFiles?.Contains(tree.FilePath) != true)
                    continue;
                var line = text.Lines.GetLineFromPosition(span.Start);
                if (span.End > line.End || line.ToString().Trim() != directive.ToString())
                    continue;
                var bom = text.Encoding.GetPreamble().Length;
                var start = bom + Utf8.GetByteCount(text.ToString(Microsoft.CodeAnalysis.Text.TextSpan.FromBounds(0, line.Start)));
                var end = start + Utf8.GetByteCount(line.ToString());
                edits.Add(new ImportEdit(start, end, line.LineNumber + 1));
            }
            if (edits.Count > 0)
                yield return new ImportEvidence(tree.FilePath, LayerSha(text), edits.Distinct().OrderBy(edit => edit.Start).ToArray());
        }
    }

    static string LayerSha(Microsoft.CodeAnalysis.Text.SourceText text)
    {
        var bytes = text.Encoding.GetPreamble().Concat(text.Encoding.GetBytes(text.ToString())).ToArray();
        return Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
    }

    static (string Kind, string Member) CouplingSite(SyntaxNode node, ISymbol symbol)
    {
        if (node is AttributeSyntax || node.Parent is AttributeSyntax)
            return ("attribute", null);
        if (node is BaseTypeSyntax || node.Parent is BaseTypeSyntax)
            return ("inheritance", null);
        if (symbol is IMethodSymbol method)
        {
            if (method.MethodKind == MethodKind.Constructor)
                return ("construction", null);
            if (method.IsStatic && method.Name == "Get" && method.IsGenericMethod)
                return ("generic_get", MetadataName(method.ContainingType) + "." + method.Name);
            return (method.IsStatic ? "static_call" : "instance_call", null);
        }
        if (symbol is IFieldSymbol field)
        {
            if (field.ContainingType.TypeKind == TypeKind.Enum)
                return ("enum_member", null);
            if (field.IsConst)
                return ("constant", null);
            if (field.IsStatic && field.Name == "Instance")
                return ("singleton", MetadataName(field.ContainingType) + "." + field.Name);
            return (field.IsStatic ? "static_field" : "instance_field", null);
        }
        if (symbol is IPropertySymbol property)
        {
            if (property.IsStatic && property.Name == "Instance")
                return ("singleton", MetadataName(property.ContainingType) + "." + property.Name);
            return (property.IsStatic ? "static_property" : "instance_property", null);
        }
        if (symbol is IEventSymbol)
            return ("event", null);
        if (node.Parent is TypeArgumentListSyntax)
            return ("generic_argument", null);
        if (node.Parent is ParameterSyntax)
            return ("parameter_type", null);
        if (node.Parent is VariableDeclarationSyntax)
            return (node.Parent.Parent is FieldDeclarationSyntax ? "field_type" : "variable_type", null);
        if (node.Parent is MethodDeclarationSyntax or DelegateDeclarationSyntax or PropertyDeclarationSyntax)
            return ("return_type", null);
        if (node.Parent is TypeOfExpressionSyntax or SizeOfExpressionSyntax)
            return ("type_literal", null);
        return ("type_use", null);
    }

    static LayerFile LayerEvidence(CSharpCompilation compilation, SyntaxTree tree, bool coupling)
    {
        var model = compilation.GetSemanticModel(tree);
        var root = (CompilationUnitSyntax)tree.GetRoot();
        var text = tree.GetText();
        var types = new List<LayerType>();
        var uses = new Dictionary<(string Assembly, string Type), bool>();
        var detailed = coupling ? new List<CouplingUse>() : null;
        var scopes = coupling ? new Stack<(int End, string Key)>() : null;
        var seen = coupling ? new HashSet<(string Source, string Assembly, string Type, string Kind, string Member)>() : null;
        SyntaxNode site = null;
        (string Kind, string Member) context = ("type_use", null);
        var barriers = new SortedSet<string>(StringComparer.Ordinal);
        if (root.AttributeLists.Count != 0 || root.Externs.Count != 0 || root.Members.Any(node => node is GlobalStatementSyntax))
            barriers.Add("assembly_wide_declaration");
        if (root.Usings.Any(node => node.GlobalKeyword.RawKind != 0))
            barriers.Add("global_using");
        var conditional = new SortedSet<string>(StringComparer.Ordinal);
        foreach (var trivia in root.DescendantTrivia(descendIntoTrivia: true))
        {
            if (trivia.IsKind(SyntaxKind.DisabledTextTrivia))
                barriers.Add("uncovered_conditional_code");
            var condition = trivia.GetStructure() switch
            {
                IfDirectiveTriviaSyntax directive => directive.Condition,
                ElifDirectiveTriviaSyntax directive => directive.Condition,
                _ => null
            };
            if (condition != null)
                foreach (var symbol in condition.DescendantNodesAndSelf().OfType<IdentifierNameSyntax>())
                    conditional.Add(symbol.Identifier.ValueText);
        }

        void Record(string assembly, string name, bool restricted)
        {
            var key = (assembly, name);
            uses[key] = uses.GetValueOrDefault(key) || restricted;
            if (coupling && name != null && site != null && scopes.TryPeek(out var scope)
                && seen.Add((scope.Key, assembly, name, context.Kind, context.Member)))
            {
                int line = text.Lines.GetLineFromPosition(site.SpanStart).LineNumber + 1;
                detailed.Add(new CouplingUse(scope.Key, assembly, name, context.Kind, context.Member, line));
            }
        }

        void TypeUse(ITypeSymbol type, bool restricted = false)
        {
            switch (type)
            {
                case IArrayTypeSymbol array:
                    TypeUse(array.ElementType);
                    break;
                case IPointerTypeSymbol pointer:
                    TypeUse(pointer.PointedAtType);
                    break;
                case IFunctionPointerTypeSymbol pointer:
                    TypeUse(pointer.Signature.ReturnType);
                    foreach (var parameter in pointer.Signature.Parameters)
                        TypeUse(parameter.Type);
                    break;
                case INamedTypeSymbol named when named.TypeKind != TypeKind.Error:
                    var original = named.OriginalDefinition;
                    if (original.ContainingAssembly != null)
                    {
                        for (var owner = original; owner != null; owner = owner.ContainingType)
                            restricted |= Restricted(owner) || owner.IsFileLocal;
                        Record(original.ContainingAssembly.Name, MetadataName(original), restricted);
                    }
                    foreach (var argument in named.TypeArguments)
                        TypeUse(argument);
                    if (named.ContainingType != null && !SymbolEqualityComparer.Default.Equals(
                        named.ContainingType, named.ContainingType.OriginalDefinition))
                        TypeUse(named.ContainingType);
                    break;
            }
        }

        void SymbolUse(ISymbol symbol, SyntaxNode node)
        {
            if (coupling && symbol != null)
            {
                site = node;
                context = CouplingSite(node, symbol);
            }
            switch (symbol)
            {
                case ITypeSymbol type:
                    TypeUse(type);
                    break;
                case IMethodSymbol method:
                    var declaration = method.ReducedFrom ?? method;
                    TypeUse(declaration.ContainingType, Restricted(declaration));
                    TypeUse(method.ReturnType);
                    foreach (var argument in method.TypeArguments)
                        TypeUse(argument);
                    foreach (var parameter in method.Parameters)
                        TypeUse(parameter.Type);
                    break;
                case IFieldSymbol field:
                    TypeUse(field.ContainingType, Restricted(field));
                    TypeUse(field.Type);
                    break;
                case IPropertySymbol property:
                    TypeUse(property.ContainingType, Restricted(property)
                        || property.GetMethod != null && Restricted(property.GetMethod)
                        || property.SetMethod != null && Restricted(property.SetMethod));
                    TypeUse(property.Type);
                    break;
                case IEventSymbol @event:
                    TypeUse(@event.ContainingType, Restricted(@event));
                    TypeUse(@event.Type);
                    break;
            }
        }

        foreach (var node in root.DescendantNodes(descendIntoTrivia: true))
        {
            if (coupling)
                while (scopes.TryPeek(out var scope) && scope.End <= node.SpanStart)
                    scopes.Pop();
            if (node is BaseTypeDeclarationSyntax or DelegateDeclarationSyntax
                && model.GetDeclaredSymbol(node) is INamedTypeSymbol declared)
            {
                var bases = BaseTypes(declared).Select(MetadataName).ToArray();
                var attributes = declared.GetAttributes().Select(attribute => attribute.AttributeClass)
                    .OfType<INamedTypeSymbol>().Select(MetadataName).ToHashSet(StringComparer.Ordinal);
                var lines = tree.GetLineSpan(node.Span);
                var topLevel = declared.ContainingType == null;
                var unityObject = bases.Contains("UnityEngine.Object");
                var attachable = topLevel && !declared.IsAbstract && declared.Arity == 0
                    && declared.Name == Path.GetFileNameWithoutExtension(tree.FilePath) && unityObject;
                var offset = Utf8.GetByteCount(text.ToString(Microsoft.CodeAnalysis.Text.TextSpan.FromBounds(0, node.SpanStart)));
                var nestedLines = node.ChildNodes().Where(child => child is BaseTypeDeclarationSyntax or DelegateDeclarationSyntax)
                    .Select(child => tree.GetLineSpan(child.Span)).Sum(span => span.EndLinePosition.Line - span.StartLinePosition.Line + 1);
                var key = compilation.AssemblyName + "::" + MetadataName(declared);
                types.Add(new LayerType(key, declared.Name, bases,
                    unityObject, attributes.Contains("System.SerializableAttribute"), attributes.Contains(MovedFrom),
                    topLevel, attachable, Math.Max(0, lines.EndLinePosition.Line - lines.StartLinePosition.Line + 1 - nestedLines),
                    offset, declared.TypeKind.ToString(), declared.IsStatic, declared.DeclaredAccessibility == Accessibility.Public && topLevel
                    && (declared.TypeKind == TypeKind.Enum || declared.IsStatic && declared.Arity == 0
                        && declared.GetMembers() is var members && members.Length > 0
                        && members.All(member => member.IsImplicitlyDeclared || member is IFieldSymbol { IsConst: true }))));
                if (coupling)
                {
                    scopes.Push((node.Span.End, key));
                    site = node;
                    context = ("inheritance", null);
                }
                TypeUse(declared.BaseType);
                foreach (var iface in declared.Interfaces)
                    TypeUse(iface);
                if (declared.IsFileLocal)
                    barriers.Add("file_local_type");
            }

            if (node is SimpleNameSyntax or QualifiedNameSyntax or AliasQualifiedNameSyntax
                or AttributeSyntax or ConstructorInitializerSyntax or CrefSyntax
                or BaseObjectCreationExpressionSyntax or ElementAccessExpressionSyntax or ElementBindingExpressionSyntax
                or InvocationExpressionSyntax or BinaryExpressionSyntax or AssignmentExpressionSyntax
                or PrefixUnaryExpressionSyntax or PostfixUnaryExpressionSyntax or CastExpressionSyntax)
            {
                var symbol = model.GetSymbolInfo(node).Symbol;
                SymbolUse(symbol, node);
                // A namespace import is itself illegal without the engine assemblies, even if unused.
                if (node.Parent is UsingDirectiveSyntax && symbol is INamespaceSymbol ns
                    && (ns.ToDisplayString().Split('.')[0] is "UnityEngine" or "UnityEditor"))
                    Record(ns.ToDisplayString().Split('.')[0], null, false);
            }

            if (node is CommonForEachStatementSyntax loop)
            {
                var info = model.GetForEachStatementInfo(loop);
                SymbolUse(info.GetEnumeratorMethod, loop);
                SymbolUse(info.MoveNextMethod, loop);
                SymbolUse(info.CurrentProperty, loop);
                SymbolUse(info.DisposeMethod, loop);
            }
            if (node is AwaitExpressionSyntax awaitExpression)
            {
                var info = model.GetAwaitExpressionInfo(awaitExpression);
                SymbolUse(info.GetAwaiterMethod, awaitExpression);
                SymbolUse(info.IsCompletedProperty, awaitExpression);
                SymbolUse(info.GetResultMethod, awaitExpression);
            }
        }
        return new LayerFile(tree.FilePath, LayerSha(text),
            types.ToArray(), uses.OrderBy(use => use.Key.Assembly, StringComparer.Ordinal)
                .ThenBy(use => use.Key.Type, StringComparer.Ordinal)
                .Select(use => new LayerUse(use.Key.Assembly, use.Key.Type, use.Value)).ToArray(),
            barriers.ToArray(), conditional.ToArray(), detailed?.ToArray());
    }
}
