// Read the active C# declarations without requiring the restored assemblies to compile.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static class GreaUnitySourceIndex
{
    static string Compact(SyntaxNode node) => string.Concat(node.DescendantTokens().Select(t => t.ValueText));

    static string TypeName(BaseTypeDeclarationSyntax type) =>
        type.Identifier.ValueText + (type is TypeDeclarationSyntax declared && declared.Arity != 0 ? "`" + declared.Arity : "");

    static IEnumerable<string> Namespaces(SyntaxNode node) => node.Ancestors().OfType<BaseNamespaceDeclarationSyntax>()
        .Reverse().Select(n => Compact(n.Name));

    static string FullName(BaseTypeDeclarationSyntax type) =>
        string.Join(".", Namespaces(type).Concat(type.Ancestors().OfType<BaseTypeDeclarationSyntax>()
            .Reverse().Select(TypeName)).Append(TypeName(type)));

    static bool HasAttribute(SyntaxList<AttributeListSyntax> attributes, string name) =>
        attributes.SelectMany(a => a.Attributes).Any(a =>
        {
            var shortName = Compact(a.Name).Split('.').Last();
            return shortName == name || shortName == name + "Attribute";
        });

    static bool Serialized(SyntaxTokenList modifiers, SyntaxList<AttributeListSyntax> attributes) =>
        !modifiers.Any(SyntaxKind.StaticKeyword) && !modifiers.Any(SyntaxKind.ConstKeyword) &&
        !modifiers.Any(SyntaxKind.ReadOnlyKeyword) && !HasAttribute(attributes, "NonSerialized") &&
        (modifiers.Any(SyntaxKind.PublicKeyword) || HasAttribute(attributes, "SerializeField") ||
            HasAttribute(attributes, "SerializeReference"));

    static object PropertyField(PropertyDeclarationSyntax property, SyntaxList<AttributeListSyntax> attributes) =>
        new { name = "<" + property.Identifier.ValueText + ">k__BackingField", type = Compact(property.Type),
              managedReference = HasAttribute(attributes, "SerializeReference") };

    static IEnumerable<object> Fields(BaseTypeDeclarationSyntax type)
    {
        if (type is not TypeDeclarationSyntax declared) yield break;
        foreach (var field in declared.Members.OfType<FieldDeclarationSyntax>())
        {
            if (!Serialized(field.Modifiers, field.AttributeLists)) continue;
            foreach (var variable in field.Declaration.Variables)
                yield return new { name = variable.Identifier.ValueText, type = Compact(field.Declaration.Type),
                                   managedReference = HasAttribute(field.AttributeLists, "SerializeReference") };
        }
        foreach (var property in declared.Members.OfType<PropertyDeclarationSyntax>())
        {
            var attributes = SyntaxFactory.List(property.AttributeLists.Where(a => a.Target?.Identifier.ValueText == "field"));
            if ((HasAttribute(attributes, "SerializeField") || HasAttribute(attributes, "SerializeReference")) &&
                Serialized(property.Modifiers, attributes))
                yield return PropertyField(property, attributes);
        }
    }

    static object Describe(BaseTypeDeclarationSyntax type, Dictionary<string, string> aliases) => new
    {
        name = type.Identifier.ValueText,
        fullName = FullName(type),
        ns = string.Join(".", Namespaces(type)),
        kind = type.Keyword().ValueText,
        nested = type.Ancestors().OfType<BaseTypeDeclarationSyntax>().Any(),
        abstractType = type.Modifiers.Any(SyntaxKind.AbstractKeyword),
        partial = type.Modifiers.Any(SyntaxKind.PartialKeyword),
        bases = type.BaseList?.Types.Select(b => Compact(b.Type).Split('<')[0].Replace("global::", ""))
            .Select(b => aliases.TryGetValue(b, out var expanded) ? expanded : b).ToArray() ?? Array.Empty<string>(),
        fields = Fields(type).ToArray(),
    };

    static SyntaxToken Keyword(this BaseTypeDeclarationSyntax type) => type is EnumDeclarationSyntax e
        ? e.EnumKeyword : ((TypeDeclarationSyntax)type).Keyword;

    static object Read(string path, CSharpParseOptions options, bool references)
    {
        var text = File.ReadAllText(path);
        var tree = CSharpSyntaxTree.ParseText(text, options, path);
        var root = tree.GetRoot();
        var declarations = root.DescendantNodes(n => n is CompilationUnitSyntax or BaseNamespaceDeclarationSyntax
            or TypeDeclarationSyntax).OfType<BaseTypeDeclarationSyntax>().ToArray();
        var aliases = root.DescendantNodes(n => n is CompilationUnitSyntax or BaseNamespaceDeclarationSyntax)
            .OfType<UsingDirectiveSyntax>().Where(u => u.Alias != null && u.Name != null)
            .GroupBy(u => u.Alias.Name.Identifier.ValueText).ToDictionary(g => g.Key, g => Compact(g.First().Name));
        var names = references ? root.DescendantNodes().OfType<SimpleNameSyntax>()
            .Where(n => n.Parent is not MemberAccessExpressionSyntax access || access.Name != n)
            .Select(n => n.Identifier.ValueText).Concat(aliases.Values).Distinct().OrderBy(n => n, StringComparer.Ordinal)
            .ToArray() : Array.Empty<string>();
        return new { path, lines = tree.GetText().Lines.Count - (text.Length == 0 || text.EndsWith("\n") ? 1 : 0),
                     types = declarations.Select(t => Describe(t, aliases)).ToArray(),
                     syntaxErrors = tree.GetDiagnostics().Count(d => d.Severity == DiagnosticSeverity.Error),
                     names };
    }

    static void Main(string[] args)
    {
        using var request = JsonDocument.Parse(File.ReadAllText(args[0]));
        var input = request.RootElement;
        var options = CSharpParseOptions.Default.WithLanguageVersion(LanguageVersion.Latest)
            .WithPreprocessorSymbols(input.GetProperty("defines").EnumerateArray().Select(d => d.GetString()));
        var references = input.GetProperty("references").GetBoolean();
        var files = input.GetProperty("files").EnumerateArray().Select(f => f.GetString()).ToArray();
        using var output = File.Create(args[1]);
        JsonSerializer.Serialize(output, files.AsParallel().AsOrdered().WithDegreeOfParallelism(4)
            .Select(f => Read(f, options, references)).ToArray());
    }
}
