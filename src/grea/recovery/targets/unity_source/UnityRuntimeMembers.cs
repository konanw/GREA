using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

// Project reviewed non-lifecycle dependencies without replacing the existing component declaration.
internal static class UnityRuntimeMembers {
    static CompilationUnitSyntax Parse(string path) {
        var tree = CSharpSyntaxTree.ParseText(File.ReadAllText(path));
        if (tree.GetDiagnostics().Any(d => d.Severity == DiagnosticSeverity.Error))
            throw new InvalidDataException("Cannot parse " + path);
        return tree.GetCompilationUnitRoot();
    }
    static ClassDeclarationSyntax Owner(CompilationUnitSyntax unit, string fullName) {
        return unit.DescendantNodes().OfType<ClassDeclarationSyntax>().Single(c =>
            !c.Ancestors().OfType<TypeDeclarationSyntax>().Any() &&
            string.Join(".", c.Ancestors().OfType<BaseNamespaceDeclarationSyntax>().Reverse()
                .Select(n => n.Name.ToString()).Append(c.Identifier.ValueText)) == fullName);
    }
    static string Key(MemberDeclarationSyntax node) {
        if (node is FieldDeclarationSyntax f && f.Declaration.Variables.Count == 1)
            return f.Declaration.Variables[0].Identifier.ValueText;
        if (node is MethodDeclarationSyntax m)
            return m.Identifier.ValueText + "(" + string.Join(",", m.ParameterList.Parameters.Select(p =>
                string.Join(" ", p.Modifiers.Select(t => t.Text).Append(p.Type.WithoutTrivia().ToString())))) + ")";
        return null;
    }
    static int Main(string[] args) {
        foreach (var row in JsonDocument.Parse(File.ReadAllText(args[0])).RootElement.EnumerateArray()) {
            string path = row.GetProperty("destination").GetString(), name = row.GetProperty("type").GetString();
            var dest = Parse(path);
            var original = Owner(dest, name);
            var sourceUnit = Parse(row.GetProperty("source").GetString());
            var recovered = Owner(sourceUnit, name);
            var keys = row.GetProperty("members").EnumerateArray().Select(v => v.GetString()).ToArray();
            var selected = keys.Select(k => recovered.Members.Single(m => Key(m) == k)).ToArray();
            if (keys.Distinct().Count() != keys.Length || original.Members.Any(m => keys.Contains(Key(m))))
                throw new InvalidDataException("Overlapping member selection for " + name);
            var result = dest.ReplaceNode(original, original.AddMembers(selected));
            var existing = result.Usings.Select(u => u.WithoutTrivia().ToString()).ToHashSet();
            result = result.AddUsings(sourceUnit.Usings.Where(u => existing.Add(u.WithoutTrivia().ToString())).ToArray());
            File.WriteAllText(path, result.ToFullString());
        }
        return 0;
    }
}
