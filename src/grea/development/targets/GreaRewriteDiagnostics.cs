// Compile every assembly of a rewrite workspace in memory and list its errors, also where an assembly it references
// has errors of its own: each assembly sees its references' declarations, not their build result, so an error
// is reported once, in the assembly that holds it. Input JSON: assemblies (name, files, references, projects,
// defines, unsafeCode, langVersion), frameworkReferences, limit (most errors written per assembly).
// Output JSON: assemblies [{name, files, errors, diagnostics [{path, line, column, id, message}]}].
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;

static class GreaRewriteDiagnostics
{
    static int Main(string[] args)
    {
        var input = JsonNode.Parse(File.ReadAllText(args[0]))!;
        var framework = input["frameworkReferences"]!.AsArray().Select(x => (MetadataReference)MetadataReference.CreateFromFile((string)x!)).ToList();
        int limit = (int?)input["limit"] ?? 100000;
        var specs = input["assemblies"]!.AsArray().Select(a => a!.AsObject()).ToDictionary(a => (string)a["name"]!);
        var built = new Dictionary<string, CSharpCompilation>();
        var files = new Dictionary<string, MetadataReference>(StringComparer.Ordinal);

        CSharpCompilation Build(string name, HashSet<string> visiting)
        {
            if (built.TryGetValue(name, out var done)) return done;
            if (!visiting.Add(name)) throw new InvalidOperationException("Assembly reference cycle at " + name);
            var spec = specs[name];
            var projects = spec["projects"]!.AsArray().Select(p => (string)p!).Where(specs.ContainsKey)
                .Select(p => Build(p, visiting)).ToList();
            var defines = spec["defines"]!.AsArray().Select(x => (string)x!).ToArray();
            var version = LanguageVersionFacts.TryParse((string)spec["langVersion"] ?? "9.0", out var v) ? v : LanguageVersion.CSharp9;
            var options = new CSharpParseOptions(version, preprocessorSymbols: defines);
            var trees = spec["files"]!.AsArray().Select(f => (string)f!).Where(File.Exists)
                .Select(path => CSharpSyntaxTree.ParseText(File.ReadAllText(path), options, path)).ToList();
            var references = new List<MetadataReference>(framework);
            foreach (var path in spec["references"]!.AsArray().Select(r => (string)r!))
            {
                if (!files.TryGetValue(path, out var reference) && File.Exists(path))
                    files[path] = reference = MetadataReference.CreateFromFile(path);
                if (reference != null) references.Add(reference);
            }
            references.AddRange(projects.Select(p => p.ToMetadataReference()));
            var compilation = CSharpCompilation.Create(name, trees, references,
                new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: (bool?)spec["unsafeCode"] ?? false));
            visiting.Remove(name);
            built[name] = compilation;
            return compilation;
        }

        var output = new JsonArray();
        foreach (var name in specs.Keys.OrderBy(n => n, StringComparer.Ordinal))
        {
            var compilation = Build(name, new HashSet<string>());
            var errors = compilation.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).ToList();
            var list = new JsonArray();
            foreach (var d in errors.Take(limit))
            {
                var span = d.Location.GetLineSpan();
                list.Add(new JsonObject
                {
                    ["path"] = d.Location.IsInSource ? span.Path : "", ["line"] = span.StartLinePosition.Line + 1,
                    ["column"] = span.StartLinePosition.Character + 1, ["id"] = d.Id, ["message"] = d.GetMessage()
                });
            }
            output.Add(new JsonObject
            {
                ["name"] = name, ["files"] = compilation.SyntaxTrees.Count(), ["errors"] = errors.Count, ["diagnostics"] = list
            });
        }
        File.WriteAllText(args[1], new JsonObject { ["assemblies"] = output }.ToJsonString());
        return 0;
    }
}
