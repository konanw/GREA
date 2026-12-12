// Declaration closure for an exported candidate corpus.
//
// The corpus is compiled as one diagnostic context. Types it references but does
// not declare are rendered from pinned declaration assemblies as declaration-only
// source: exact signatures, every body throws. Nothing here recovers behaviour,
// executes source code or adopts files into a project.
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.Text;

public static class CandidateCorpusClosure
{
    private static readonly SymbolDisplayFormat TypeFormat = SymbolDisplayFormat.FullyQualifiedFormat;
    private const string Reason = "Declaration closure: this member is outside the recovered scope";

    private sealed class Unit
    {
        public string Name;
        public List<SyntaxTree> Trees = new List<SyntaxTree>();
        public List<string> Dependencies = new List<string>();
        public bool ClosureOnly;
        public CSharpCompilation Compilation;
    }

    public static int Main(string[] args)
    {
        var request = JsonDocument.Parse(File.ReadAllText(args[0])).RootElement;
        string output = request.GetProperty("output").GetString();
        int limit = request.TryGetProperty("maxIterations", out var raw) ? raw.GetInt32() : 16;
        var parse = new CSharpParseOptions(LanguageVersion.CSharp9, preprocessorSymbols: Strings(request, "defines"));
        var references = Strings(request, "references").Select(p => (MetadataReference)MetadataReference.CreateFromFile(p)).ToList();
        bool emit = request.TryGetProperty("emitAssemblies", out var emitFlag) && emitFlag.GetBoolean();
        var binaries = new List<object>();
        var surfaces = new List<object>();
        var options = new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: true, concurrentBuild: true, deterministic: emit);

        // Declaration assemblies are read with every member visible; the corpus never references them.
        var declarationReferences = Strings(request, "declarationAssemblies").Select(p => MetadataReference.CreateFromFile(p)).ToList();
        var declarationContext = Strings(request, "declarationReferences").Select(p => (MetadataReference)MetadataReference.CreateFromFile(p)).ToList();
        if (request.TryGetProperty("providerSurfaces", out var surfaceArray))
            foreach (var surface in surfaceArray.EnumerateArray())
            {
                string target = surface.GetProperty("target").GetString();
                int index = references.FindIndex(r => r.Display == target);
                string adapted = CorpusProviderSurface.Restore(surface, output, references, declarationContext, surfaces);
                references[index] = MetadataReference.CreateFromFile(adapted);
            }
        var declarations = CSharpCompilation.Create("Declarations", null, (declarationContext.Count > 0 ? declarationContext : references).Concat(declarationReferences),
            options.WithMetadataImportOptions(MetadataImportOptions.All));
        var byName = new Dictionary<string, List<INamedTypeSymbol>>(StringComparer.Ordinal);
        var byShort = new Dictionary<string, List<INamedTypeSymbol>>(StringComparer.Ordinal);
        var declaredDependencies = new Dictionary<string, List<string>>(StringComparer.Ordinal);
        foreach (var reference in declarationReferences)
        {
            if (!(declarations.GetAssemblyOrModuleSymbol(reference) is IAssemblySymbol assembly)) continue;
            declaredDependencies[assembly.Name] = assembly.Modules.SelectMany(m => m.ReferencedAssemblySymbols).Select(a => a.Name).Distinct().ToList();
            foreach (var type in TopLevel(assembly.GlobalNamespace))
            {
                Add(byName, QualifiedName(type), type);
                Add(byShort, type.Name, type);
            }
        }

        // One compilation per source assembly, linked by the dependencies the declarations record.
        var units = new Dictionary<string, Unit>(StringComparer.Ordinal);
        var shared = Strings(request, "sharedSources");
        var logicalPaths = request.TryGetProperty("logicalPaths", out var logical)
            ? logical.EnumerateObject().ToDictionary(p => p.Name, p => p.Value.GetString(), StringComparer.Ordinal) : null;
        var sourceTrees = new Dictionary<string, SyntaxTree>(StringComparer.Ordinal);
        var sourceHashes = new Dictionary<string, string>(StringComparer.Ordinal);
        int sourceFiles = 0;
        foreach (var row in request.GetProperty("assemblies").EnumerateArray())
        {
            var unit = new Unit { Name = row.GetProperty("name").GetString() };
            foreach (string path in Strings(row, "sources").Concat(shared))
            {
                if (!sourceTrees.TryGetValue(path, out var tree))
                {
                    byte[] bytes = File.ReadAllBytes(path);
                    using var stream = new MemoryStream(bytes, false);
                    tree = CSharpSyntaxTree.ParseText(SourceText.From(stream, Encoding.UTF8), parse, logicalPaths == null ? path : logicalPaths[path]);
                    sourceHashes.Add(path, Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant());
                    sourceTrees.Add(path, tree);
                }
                unit.Trees.Add(tree);
            }
            sourceFiles += unit.Trees.Count;
            units[unit.Name] = unit;
        }
        // Types the corpus itself declares, by owning assembly: a reference to one from another
        // assembly needs an assembly reference, not a declaration.
        var corpusByName = new Dictionary<string, HashSet<string>>(StringComparer.Ordinal);
        var corpusByShort = new Dictionary<string, HashSet<string>>(StringComparer.Ordinal);
        foreach (var unit in units.Values)
            foreach (var tree in unit.Trees)
                foreach (var node in tree.GetRoot().DescendantNodes(n => !(n is Microsoft.CodeAnalysis.CSharp.Syntax.BaseTypeDeclarationSyntax)))
                {
                    string simple = node is Microsoft.CodeAnalysis.CSharp.Syntax.BaseTypeDeclarationSyntax type ? type.Identifier.ValueText
                        : node is Microsoft.CodeAnalysis.CSharp.Syntax.DelegateDeclarationSyntax callback ? callback.Identifier.ValueText : null;
                    if (simple == null) continue;
                    string space = string.Join(".", node.Ancestors().OfType<Microsoft.CodeAnalysis.CSharp.Syntax.NamespaceDeclarationSyntax>().Reverse().Select(n => n.Name.ToString()));
                    string qualified = space.Length == 0 ? simple : space + "." + simple;
                    if (!corpusByName.TryGetValue(qualified, out var owners)) corpusByName[qualified] = owners = new HashSet<string>(StringComparer.Ordinal);
                    owners.Add(unit.Name);
                    if (!corpusByShort.TryGetValue(simple, out var shortOwners)) corpusByShort[simple] = shortOwners = new HashSet<string>(StringComparer.Ordinal);
                    shortOwners.Add(unit.Name);
                }
        var graph = request.TryGetProperty("assemblyGraph", out var fixedGraph) ? fixedGraph.EnumerateArray()
            .ToDictionary(r => r.GetProperty("name").GetString(), r => Strings(r, "projectReferences").ToList(), StringComparer.Ordinal) : null;
        Func<string, Unit> ensure = name =>
        {
            if (graph != null && !graph.ContainsKey(name))
                throw new InvalidDataException("Declaration assembly is absent from the pinned graph: " + name);
            if (!units.TryGetValue(name, out var unit)) units[name] = unit = new Unit { Name = name, ClosureOnly = true };
            return unit;
        };
        // Declaration assemblies record signature dependencies only; method bodies may use more.
        var observed = new Dictionary<string, HashSet<string>>(StringComparer.Ordinal);
        Func<string, IEnumerable<string>> edges = name => graph != null ? graph[name] :
            (declaredDependencies.TryGetValue(name, out var declared) ? declared : new List<string>()).Concat(observed.TryGetValue(name, out var extra) ? extra : new HashSet<string>());
        Func<string, string, bool> reaches = (from, to) =>
        {
            var seen = new HashSet<string>(StringComparer.Ordinal) { from };
            var todo = new Stack<string>(); todo.Push(from);
            while (todo.Count > 0) foreach (string next in edges(todo.Pop())) { if (next == to) return true; if (seen.Add(next)) todo.Push(next); }
            return false;
        };
        Action link = () =>
        {
            foreach (var unit in units.Values)
                unit.Dependencies = edges(unit.Name).Where(n => n != unit.Name && units.ContainsKey(n)).Distinct().ToList();
            var done = new HashSet<string>(StringComparer.Ordinal);
            Action<Unit, int> build = null;
            build = (unit, depth) =>
            {
                if (done.Contains(unit.Name) || depth > units.Count) return;
                foreach (string name in unit.Dependencies) build(units[name], depth + 1);
                done.Add(unit.Name);
                unit.Compilation = CSharpCompilation.Create(unit.Name, unit.Trees,
                    references.Concat(unit.Dependencies.Where(n => units[n].Compilation != null).Select(n => (MetadataReference)units[n].Compilation.ToMetadataReference())), options);
            };
            foreach (var unit in units.Values.OrderBy(u => u.Name, StringComparer.Ordinal).ToList()) build(unit, 0);
        };
        Func<Unit, HashSet<string>> reachable = start =>
        {
            var seen = new HashSet<string>(StringComparer.Ordinal) { start.Name };
            var todo = new Stack<string>(); todo.Push(start.Name);
            while (todo.Count > 0)
            {
                string current = todo.Pop();
                foreach (string name in edges(current)) if (seen.Add(name)) todo.Push(name);
            }
            return seen;
        };

        var emitted = new Dictionary<string, JsonRow>(StringComparer.Ordinal);
        var generatedSourceHashes = new Dictionary<string, string>(StringComparer.Ordinal);
        var unresolved = new SortedDictionary<string, int>(StringComparer.Ordinal);
        var iterations = new List<object>();
        Func<List<KeyValuePair<Unit, Diagnostic>>> diagnose = () =>
        {
            link();
            var all = new List<KeyValuePair<Unit, Diagnostic>>();
            foreach (var unit in units.Values.OrderBy(u => u.Name, StringComparer.Ordinal))
                foreach (var diagnostic in unit.Compilation.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error))
                    all.Add(new KeyValuePair<Unit, Diagnostic>(unit, diagnostic));
            return all;
        };
        List<KeyValuePair<Unit, Diagnostic>> errors = null;
        for (int iteration = 0; iteration < limit; iteration++)
        {
            errors = diagnose();
            var wanted = new Dictionary<string, INamedTypeSymbol>(StringComparer.Ordinal);
            int linked = 0;
            unresolved.Clear();
            foreach (var pair in errors)
            {
                var found = Resolve(pair.Value, byName, byShort);
                if (found == null) continue;
                if (found.Count > 1)
                {
                    // Same name in several assemblies: prefer the referencing assembly, then what it can reference.
                    var own = found.Where(t => t.ContainingAssembly.Name == pair.Key.Name).ToList();
                    var scope = reachable(pair.Key);
                    var near = own.Count > 0 ? own : found.Where(t => scope.Contains(t.ContainingAssembly.Name)).ToList();
                    if (near.Count > 0) found = near;
                }
                if (found.Count == 0)
                {
                    string owner = CorpusOwner(pair.Value, corpusByName, corpusByShort, pair.Key.Name);
                    if (owner != null)
                    {
                        if (graph == null && !edges(pair.Key.Name).Contains(owner) && !reaches(owner, pair.Key.Name))
                        {
                            if (!observed.TryGetValue(pair.Key.Name, out var links)) observed[pair.Key.Name] = links = new HashSet<string>(StringComparer.Ordinal);
                            if (links.Add(owner)) linked++;
                        }
                        continue;
                    }
                    string key = pair.Value.Id + " " + Quoted(pair.Value).FirstOrDefault(); unresolved[key] = unresolved.TryGetValue(key, out int n) ? n + 1 : 1; continue;
                }
                foreach (var type in found)
                {
                    string key = type.ContainingAssembly.Name + "|" + MetadataName(type);
                    string provider = type.ContainingAssembly.Name;
                    // A compilation needs a direct reference even where the provider is reachable transitively.
                    if (graph == null && provider != pair.Key.Name && !edges(pair.Key.Name).Contains(provider) && !reaches(provider, pair.Key.Name))
                    {
                        if (!observed.TryGetValue(pair.Key.Name, out var extra)) observed[pair.Key.Name] = extra = new HashSet<string>(StringComparer.Ordinal);
                        if (extra.Add(provider)) linked++;
                    }
                    if (emitted.ContainsKey(key)) continue;
                    if (units.TryGetValue(type.ContainingAssembly.Name, out var owner) && owner.Compilation.Assembly.GetTypeByMetadataName(MetadataName(type)) != null) continue;
                    wanted[key] = type;
                }
            }
            iterations.Add(new { index = iteration, errors = errors.Count, newDeclarations = wanted.Count, newAssemblyReferences = linked });
            if (wanted.Count == 0 && linked == 0) break;
            foreach (var pair in wanted.OrderBy(p => p.Key, StringComparer.Ordinal))
            {
                string source = Render(pair.Value);
                string assembly = pair.Value.ContainingAssembly.Name;
                // Unity treats folders named like *.framework or *.bundle as native plug-ins and skips their scripts.
                string relative = Path.Combine("DeclarationClosure", Safe(assembly).Replace('.', '_'), Safe(MetadataName(pair.Value)) + ".cs");
                string path = Path.Combine(output, relative);
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                File.WriteAllText(path, source, new UTF8Encoding(false));
                if (emit) generatedSourceHashes.Add(relative.Replace(Path.DirectorySeparatorChar, '/'),
                    Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(source))).ToLowerInvariant());
                var unit = ensure(assembly);
                emitted[pair.Key] = new JsonRow { type = MetadataName(pair.Value), assembly = assembly, kind = Kind(pair.Value), path = relative.Replace('\\', '/'), members = Members(pair.Value), closureOnlyAssembly = unit.ClosureOnly };
                unit.Trees.Add(CSharpSyntaxTree.ParseText(source, parse, logicalPaths == null ? path : relative.Replace(Path.DirectorySeparatorChar, '/'), Encoding.UTF8));
            }
        }
        errors = diagnose();
        var invalid = errors.Select(pair => pair.Key).ToHashSet();
        foreach (var unit in units.Values.Where(u => !invalid.Contains(u)).OrderBy(u => u.Name, StringComparer.Ordinal))
        {
            using var image = new MemoryStream();
            var emittedAssembly = unit.Compilation.Emit(image);
            foreach (var diagnostic in emittedAssembly.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error))
                errors.Add(new KeyValuePair<Unit, Diagnostic>(unit, diagnostic));
            if (emit && emittedAssembly.Success)
            {
                byte[] data = image.ToArray();
                string relative = "Assemblies/" + unit.Name + ".dll";
                Directory.CreateDirectory(Path.Combine(output, "Assemblies"));
                File.WriteAllBytes(Path.Combine(output, relative), data);
                binaries.Add(new { name = unit.Name, path = relative, closureOnly = unit.ClosureOnly,
                    sha256 = Convert.ToHexString(SHA256.HashData(data)).ToLowerInvariant() });
            }
        }
        var codes = errors.GroupBy(d => d.Value.Id).OrderByDescending(g => g.Count()).ThenBy(g => g.Key, StringComparer.Ordinal).Select(g => new
        {
            code = g.Key,
            count = g.Count(),
            files = g.Select(d => d.Value.Location.SourceTree?.FilePath).Distinct().Count(),
            tokens = g.GroupBy(d => Quoted(d.Value).FirstOrDefault() ?? "").OrderByDescending(t => t.Count()).Take(10).Select(t => new { token = t.Key, count = t.Count() }),
            example = Describe(g.First().Value),
        }).ToList();
        var report = new
        {
            schemaVersion = 1, binaries, providerSurfaces = surfaces,
            status = errors.Count == 0 ? "closed" : "remaining_errors",
            sourceFiles,
            sourceHashes, generatedSourceHashes,
            assemblies = units.Values.OrderBy(u => u.Name, StringComparer.Ordinal).Select(u => new
            {
                name = u.Name,
                closureOnly = u.ClosureOnly,
                files = u.Trees.Count,
                references = u.Dependencies.OrderBy(n => n, StringComparer.Ordinal),
                referencesObservedInBodies = (observed.TryGetValue(u.Name, out var seenInBodies) ? seenInBodies : new HashSet<string>()).OrderBy(n => n, StringComparer.Ordinal),
                deepestNesting = Deepest(u.Trees),
                unsafeCode = u.Trees.Any(t => t.GetText().ToString().Contains("unsafe") && t.GetRoot().DescendantTokens().Any(k => k.IsKind(SyntaxKind.UnsafeKeyword))),
                // Target reference assemblies this assembly actually binds to, for assembly-definition references.
                usedTargetReferences = u.Compilation.GetUsedAssemblyReferences().OfType<PortableExecutableReference>()
                    .Select(r => Path.GetFileNameWithoutExtension(r.FilePath)).Distinct().OrderBy(n => n, StringComparer.Ordinal),
                errors = errors.Count(e => e.Key == u),
            }),
            iterations,
            declarations = emitted.Values.OrderBy(r => r.assembly, StringComparer.Ordinal).ThenBy(r => r.type, StringComparer.Ordinal).ToList(),
            declarationsByAssembly = emitted.Values.GroupBy(r => r.assembly).OrderBy(g => g.Key, StringComparer.Ordinal).ToDictionary(g => g.Key, g => g.Count()),
            remainingErrors = errors.Count,
            remainingByCode = codes,
            remainingFiles = errors.Select(d => d.Value.Location.SourceTree?.FilePath).Distinct().Count(),
            unresolvedNames = unresolved.Select(p => new { name = p.Key, count = p.Value }).ToList(),
            boundary = "One diagnostic compilation per source assembly. Declarations carry exact signatures and throwing bodies; no behaviour is recovered, executed or adopted.",
        };
        File.WriteAllText(Path.Combine(output, "closure-report.json"), JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = true }));
        Console.WriteLine(JsonSerializer.Serialize(new { report.status, declarations = emitted.Count, report.remainingErrors }));
        return 0;
    }

    // Deepest brace nesting per assembly: host compilers with a small stack reject very deep bodies (CS8078).
    private static object Deepest(List<SyntaxTree> trees)
    {
        int best = 0; string file = null;
        foreach (var tree in trees)
        {
            int depth = 0, top = 0;
            foreach (var token in tree.GetRoot().DescendantTokens())
            {
                if (token.IsKind(SyntaxKind.OpenBraceToken)) { if (++depth > top) top = depth; }
                else if (token.IsKind(SyntaxKind.CloseBraceToken)) depth--;
            }
            if (top > best) { best = top; file = tree.FilePath; }
        }
        return new { depth = best, file = Path.GetFileName(file ?? "") };
    }

    private sealed class JsonRow { public string type { get; set; } public string assembly { get; set; } public string kind { get; set; } public string path { get; set; } public int members { get; set; } public bool closureOnlyAssembly { get; set; } }

    private static string[] Strings(JsonElement request, string name) =>
        request.TryGetProperty(name, out var value) ? value.EnumerateArray().Select(v => v.GetString()).ToArray() : new string[0];
    private static void Add(Dictionary<string, List<INamedTypeSymbol>> map, string key, INamedTypeSymbol type)
    { if (!map.TryGetValue(key, out var list)) map[key] = list = new List<INamedTypeSymbol>(); list.Add(type); }
    private static IEnumerable<INamedTypeSymbol> TopLevel(INamespaceSymbol space)
    {
        foreach (var type in space.GetTypeMembers()) if (!type.Name.Contains('<')) yield return type;
        foreach (var child in space.GetNamespaceMembers()) foreach (var type in TopLevel(child)) yield return type;
    }
    private static string Namespace(INamedTypeSymbol type) => type.ContainingNamespace == null || type.ContainingNamespace.IsGlobalNamespace ? "" : type.ContainingNamespace.ToDisplayString();
    private static string QualifiedName(INamedTypeSymbol type) => (Namespace(type).Length == 0 ? "" : Namespace(type) + ".") + type.Name;
    private static string MetadataName(INamedTypeSymbol type) => (Namespace(type).Length == 0 ? "" : Namespace(type) + ".") + type.MetadataName;
    private static string Safe(string name) => Regex.Replace(name, @"[^A-Za-z0-9_.\-]", "_");
    private static List<string> Quoted(Diagnostic diagnostic) =>
        Regex.Matches(diagnostic.GetMessage(CultureInfo.InvariantCulture), "'([^']*)'").Select(m => m.Groups[1].Value).ToList();
    private static string Describe(Diagnostic diagnostic)
    {
        var span = diagnostic.Location.GetLineSpan();
        return Path.GetFileName(span.Path ?? "") + "(" + (span.StartLinePosition.Line + 1) + "): " + diagnostic.GetMessage(CultureInfo.InvariantCulture);
    }
    private static string Bare(string name) { int generic = name.IndexOf('<'); return generic < 0 ? name : name.Substring(0, generic); }

    // The dotted name around a diagnostic, e.g. Vendor.Api.Client for an unknown root Vendor.
    private static string Chain(Diagnostic diagnostic)
    {
        var root = diagnostic.Location.SourceTree?.GetRoot();
        if (root == null) return null;
        var node = root.FindNode(diagnostic.Location.SourceSpan, getInnermostNodeForTie: true);
        while (node.Parent is Microsoft.CodeAnalysis.CSharp.Syntax.QualifiedNameSyntax
               || node.Parent is Microsoft.CodeAnalysis.CSharp.Syntax.MemberAccessExpressionSyntax access && access.Kind() == SyntaxKind.SimpleMemberAccessExpression
               || node.Parent is Microsoft.CodeAnalysis.CSharp.Syntax.AliasQualifiedNameSyntax)
            node = node.Parent;
        string text = Regex.Replace(node.ToString(), @"\s+", "");
        text = Regex.Replace(text, @"<[^<>]*(?:<[^<>]*>[^<>]*)*>", "");
        return text.StartsWith("global::", StringComparison.Ordinal) ? text.Substring(8) : text;
    }
    private static List<INamedTypeSymbol> LongestPrefix(string chain, Dictionary<string, List<INamedTypeSymbol>> byName)
    {
        if (string.IsNullOrEmpty(chain) || !Regex.IsMatch(chain, @"^[A-Za-z_@][\w@]*(\.[A-Za-z_@][\w@]*)*$")) return null;
        for (string prefix = chain.Replace("@", ""); prefix.Length > 0; prefix = prefix.Contains('.') ? prefix.Substring(0, prefix.LastIndexOf('.')) : "")
            if (byName.TryGetValue(prefix, out var found)) return found;
        return null;
    }

    // The other corpus assembly that declares the missing name, or null.
    private static string CorpusOwner(Diagnostic diagnostic, Dictionary<string, HashSet<string>> byName, Dictionary<string, HashSet<string>> byShort, string current)
    {
        var quoted = Quoted(diagnostic);
        string name = Bare(quoted[0]);
        HashSet<string> owners = null;
        if ((diagnostic.Id == "CS0234" && quoted.Count > 1 && byName.TryGetValue(quoted[1] + "." + name, out owners)) || (diagnostic.Id == "CS0400" && byName.TryGetValue(name, out owners))) { }
        else
        {
            string chain = Chain(diagnostic);
            if (!string.IsNullOrEmpty(chain) && Regex.IsMatch(chain, @"^[A-Za-z_@][\w@]*(\.[A-Za-z_@][\w@]*)*$"))
                for (string prefix = chain.Replace("@", ""); prefix.Length > 0 && owners == null; prefix = prefix.Contains('.') ? prefix.Substring(0, prefix.LastIndexOf('.')) : "")
                    byName.TryGetValue(prefix, out owners);
            if (owners == null) byShort.TryGetValue(name, out owners);
        }
        if (owners == null || owners.Contains(current) || owners.Count != 1) return null;
        return owners.First();
    }

    // null: not a missing-declaration diagnostic. Empty: missing, but no pinned declaration provides it.
    private static List<INamedTypeSymbol> Resolve(Diagnostic diagnostic, Dictionary<string, List<INamedTypeSymbol>> byName, Dictionary<string, List<INamedTypeSymbol>> byShort)
    {
        var quoted = Quoted(diagnostic);
        if (quoted.Count == 0) return null;
        string name = Bare(quoted[0]);
        if (diagnostic.Id == "CS0400") return LongestPrefix(Chain(diagnostic), byName) ?? new List<INamedTypeSymbol>();
        if (diagnostic.Id == "CS0234" && quoted.Count > 1)
            return byName.TryGetValue(quoted[1] + "." + name, out var exact) ? exact : LongestPrefix(Chain(diagnostic), byName) ?? new List<INamedTypeSymbol>();
        if (diagnostic.Id != "CS0246" && diagnostic.Id != "CS0103") return null;
        if (!byShort.TryGetValue(name, out var candidates))
        {
            // The unknown name may be a namespace root: resolve the type the reference goes through.
            var through = LongestPrefix(Chain(diagnostic), byName);
            if (through != null) return through;
            return diagnostic.Location.SourceTree?.GetRoot().FindNode(diagnostic.Location.SourceSpan).FirstAncestorOrSelf<Microsoft.CodeAnalysis.CSharp.Syntax.UsingDirectiveSyntax>() != null
                ? null : new List<INamedTypeSymbol>();
        }
        if (candidates.Count == 1) return candidates;
        // Several namespaces declare this name: keep those visible from the reference site.
        var visible = new HashSet<string>(StringComparer.Ordinal) { "" };
        var root = diagnostic.Location.SourceTree?.GetRoot();
        if (root != null)
        {
            foreach (var node in root.DescendantNodes(n => !(n is Microsoft.CodeAnalysis.CSharp.Syntax.TypeDeclarationSyntax)))
            {
                if (node is Microsoft.CodeAnalysis.CSharp.Syntax.UsingDirectiveSyntax import && import.Alias == null) visible.Add(import.Name.ToString());
                if (node is Microsoft.CodeAnalysis.CSharp.Syntax.NamespaceDeclarationSyntax space)
                {
                    string full = space.Name.ToString();
                    visible.Add(full);
                    for (int dot = full.LastIndexOf('.'); dot > 0; dot = full.LastIndexOf('.', dot - 1)) visible.Add(full.Substring(0, dot));
                }
            }
        }
        var scoped = candidates.Where(c => visible.Contains(Namespace(c))).ToList();
        return scoped.Count > 0 ? scoped : candidates;
    }

    // Declaration assemblies may bind to a different core library than the target; classify by base name.
    private static string Kind(INamedTypeSymbol type)
    {
        if (type.TypeKind == TypeKind.Interface) return "interface";
        string parent = type.BaseType == null ? "" : type.BaseType.ToDisplayString();
        if (type.TypeKind == TypeKind.Enum || parent == "System.Enum") return "enum";
        if (type.TypeKind == TypeKind.Delegate || parent == "System.MulticastDelegate" || parent == "System.Delegate") return "delegate";
        if (type.TypeKind == TypeKind.Struct || parent == "System.ValueType") return "struct";
        return "class";
    }

    private static int Members(INamedTypeSymbol type) => type.GetMembers().Count(m => Declared(m, type)) + type.GetTypeMembers().Sum(Members);

    private static string Render(INamedTypeSymbol type)
    {
        var text = new StringBuilder();
        text.Append("// DECLARATION ONLY. Generated from a pinned declaration assembly; every body throws.\n");
        text.Append("// Type: ").Append(MetadataName(type)).Append("  Assembly: ").Append(type.ContainingAssembly.Name).Append('\n');
        text.Append("#pragma warning disable\n");
        string space = Namespace(type);
        if (space.Length > 0) text.Append("namespace ").Append(space).Append(" {\n");
        RenderType(text, type, "");
        if (space.Length > 0) text.Append("}\n");
        return text.ToString();
    }

    private static string Name(string name) => SyntaxFacts.GetKeywordKind(name) != SyntaxKind.None || SyntaxFacts.GetContextualKeywordKind(name) != SyntaxKind.None ? "@" + name : name;
    private static string Access(ISymbol symbol)
    {
        switch (symbol.DeclaredAccessibility)
        {
            case Accessibility.Public: return "public ";
            case Accessibility.Protected: return "protected ";
            case Accessibility.Internal: return "internal ";
            case Accessibility.ProtectedOrInternal: return "protected internal ";
            case Accessibility.ProtectedAndInternal: return "private protected ";
            default: return "private ";
        }
    }
    private static bool Visible(ISymbol symbol) => symbol.DeclaredAccessibility != Accessibility.Private && symbol.DeclaredAccessibility != Accessibility.NotApplicable;
    private static bool Recorded(ISymbol symbol) =>
        symbol is IMethodSymbol method ? method.ExplicitInterfaceImplementations.Length > 0
        : symbol is IPropertySymbol property ? property.ExplicitInterfaceImplementations.Length > 0
        : symbol is IEventSymbol evt && evt.ExplicitInterfaceImplementations.Length > 0;
    private static int LastDot(string name)
    {
        int depth = 0;
        for (int i = name.Length - 1; i >= 0; i--)
        {
            char c = name[i];
            if (c == '>') depth++; else if (c == '<') depth--; else if (c == '.' && depth == 0) return i;
        }
        return -1;
    }
    // Declaration assemblies may omit the implementation record; the compiler-chosen private
    // name Interface.Member still identifies an explicit interface implementation.
    private static bool Explicit(ISymbol symbol) =>
        Recorded(symbol) || symbol.DeclaredAccessibility == Accessibility.Private && !symbol.Name.StartsWith("<", StringComparison.Ordinal) && LastDot(symbol.Name) > 0
            && (symbol is IMethodSymbol || symbol is IPropertySymbol || symbol is IEventSymbol);
    private static string ExplicitName(ISymbol symbol, string indexer)
    {
        string owner, member; bool isIndexer;
        if (Recorded(symbol))
        {
            ISymbol target = symbol is IMethodSymbol method ? method.ExplicitInterfaceImplementations[0]
                : symbol is IPropertySymbol property ? (ISymbol)property.ExplicitInterfaceImplementations[0] : ((IEventSymbol)symbol).ExplicitInterfaceImplementations[0];
            owner = TypeName(target.ContainingType); member = target.Name; isIndexer = target is IPropertySymbol p && p.IsIndexer;
        }
        else
        {
            int dot = LastDot(symbol.Name);
            owner = "global::" + symbol.Name.Substring(0, dot); member = symbol.Name.Substring(dot + 1);
            isIndexer = symbol is IPropertySymbol p && p.Parameters.Length > 0;
        }
        return owner + "." + (isIndexer ? indexer : Name(member));
    }
    private static bool Declared(ISymbol member, INamedTypeSymbol owner)
    {
        if (member.IsImplicitlyDeclared || member is INamedTypeSymbol) return false;
        if (member.Name.StartsWith("<", StringComparison.Ordinal) || member.Name.Contains('<') && !Explicit(member)) return false;
        if (member is IMethodSymbol method)
        {
            if (method.AssociatedSymbol == null && method.MethodKind == MethodKind.Ordinary)
            {
                // Accessors whose property or event is declared separately are not methods of their own.
                int dot = LastDot(method.Name);
                string prefix = dot > 0 ? method.Name.Substring(0, dot + 1) : "", simple = method.Name.Substring(dot + 1);
                foreach (string accessor in new[] { "get_", "set_", "add_", "remove_" })
                    if (simple.StartsWith(accessor, StringComparison.Ordinal) && owner.GetMembers(prefix + simple.Substring(accessor.Length)).Any(m => m is IPropertySymbol || m is IEventSymbol)) return false;
            }
            if (method.MethodKind == MethodKind.StaticConstructor || method.MethodKind == MethodKind.Destructor || method.AssociatedSymbol != null) return false;
            if (method.Name == "Finalize" && method.Parameters.Length == 0) return false;
            if (method.MethodKind == MethodKind.Constructor && Kind(owner) == "struct" && method.Parameters.Length == 0) return false;
        }
        if (Kind(owner) == "interface" || Kind(owner) == "enum") return true;
        return Visible(member) || Explicit(member);
    }
    private static string TypeName(ITypeSymbol type) => type.ToDisplayString(TypeFormat);
    private static bool Unsafe(ISymbol symbol)
    {
        IEnumerable<ITypeSymbol> types = symbol is IMethodSymbol method ? method.Parameters.Select(p => p.Type).Append(method.ReturnType)
            : symbol is IPropertySymbol property ? property.Parameters.Select(p => p.Type).Append(property.Type)
            : symbol is IFieldSymbol field ? new[] { field.Type } : new ITypeSymbol[0];
        return types.Any(t => t.ToDisplayString().Contains('*'));
    }

    private static string TypeParameters(IEnumerable<ITypeParameterSymbol> parameters)
    {
        var list = parameters.ToList();
        return list.Count == 0 ? "" : "<" + string.Join(", ", list.Select(p => (p.Variance == VarianceKind.In ? "in " : p.Variance == VarianceKind.Out ? "out " : "") + Name(p.Name))) + ">";
    }
    private static string Constraints(IEnumerable<ITypeParameterSymbol> parameters, bool inherited)
    {
        if (inherited) return "";
        var text = new StringBuilder();
        foreach (var parameter in parameters)
        {
            var parts = new List<string>();
            if (parameter.HasReferenceTypeConstraint) parts.Add("class");
            if (parameter.HasUnmanagedTypeConstraint) parts.Add("unmanaged");
            else if (parameter.HasValueTypeConstraint) parts.Add("struct");
            foreach (var constraint in parameter.ConstraintTypes)
            {
                // A stripped source core library can retain the CLI marker without Roslyn's SpecialType classification.
                string assembly = constraint.ContainingAssembly?.Identity.Name;
                bool coreValueType = constraint.ContainingType == null && constraint.MetadataName == "ValueType"
                    && constraint.ContainingNamespace?.ToDisplayString() == "System"
                    && (assembly == "mscorlib" || assembly == "System.Private.CoreLib" || assembly == "System.Runtime" || assembly == "netstandard");
                if (constraint.SpecialType == SpecialType.System_ValueType || parameter.HasValueTypeConstraint && coreValueType) continue;
                parts.Add(TypeName(constraint));
            }
            if (parameter.HasConstructorConstraint && !parameter.HasValueTypeConstraint) parts.Add("new()");
            if (parts.Count > 0) text.Append(" where ").Append(Name(parameter.Name)).Append(" : ").Append(string.Join(", ", parts));
        }
        return text.ToString();
    }
    private static string Default(IParameterSymbol parameter)
    {
        object value = parameter.ExplicitDefaultValue;
        if (value == null) return "default";
        string type = TypeName(parameter.Type);
        if (value is bool flag) return flag ? "true" : "false";
        if (value is string || value is char) return SymbolDisplay.FormatPrimitive(value, true, false);
        if (value is float single) return float.IsNaN(single) ? "float.NaN" : float.IsInfinity(single) ? (single > 0 ? "float.PositiveInfinity" : "float.NegativeInfinity") : "(" + type + ")(" + single.ToString("R", CultureInfo.InvariantCulture) + "f)";
        if (value is double number) return double.IsNaN(number) ? "double.NaN" : double.IsInfinity(number) ? (number > 0 ? "double.PositiveInfinity" : "double.NegativeInfinity") : "(" + type + ")(" + number.ToString("R", CultureInfo.InvariantCulture) + "d)";
        return "unchecked((" + type + ")(" + Convert.ToString(value, CultureInfo.InvariantCulture) + (value is ulong ? "UL" : value is long ? "L" : value is uint ? "U" : value is decimal ? "m" : "") + "))";
    }
    private static string Parameters(IEnumerable<IParameterSymbol> parameters, bool defaults = true, bool indexer = false)
    {
        var used = new HashSet<string>(StringComparer.Ordinal);
        if (indexer) used.Add("value");  // reserved by the set accessor
        return string.Join(", ", parameters.Select((p, index) =>
        {
            string name = string.IsNullOrEmpty(p.Name) ? "argument" + index : p.Name;
            while (!used.Add(name)) name += index;
            return (p.IsParams ? "params " : p.RefKind == RefKind.Ref ? "ref " : p.RefKind == RefKind.Out ? "out " : p.RefKind == RefKind.In ? "in " : "")
                + TypeName(p.Type) + " " + Name(name) + (defaults && p.HasExplicitDefaultValue && !p.IsParams ? " = " + Default(p) : "");
        }));
    }
    private static string Modifiers(ISymbol member, INamedTypeSymbol owner)
    {
        if (Kind(owner) == "interface" || Explicit(member)) return Unsafe(member) ? "unsafe " : "";
        string text = Access(member);
        if (member.IsStatic) text += "static ";
        if (Unsafe(member)) text += "unsafe ";
        if (member.IsAbstract) text += member.IsOverride ? "abstract override " : "abstract ";
        else if (member.IsOverride) text += member.IsSealed ? "sealed override " : "override ";
        else if (member.IsVirtual) text += "virtual ";
        return text;
    }
    private static string Throw() => "throw new global::System.NotSupportedException(" + SymbolDisplay.FormatLiteral(Reason, true) + ")";

    private static void RenderType(StringBuilder text, INamedTypeSymbol type, string pad)
    {
        string access = type.ContainingType != null ? Access(type) : type.DeclaredAccessibility == Accessibility.Public ? "public " : "internal ";
        string shape = Kind(type);
        if (shape == "enum")
        {
            var storage = type.EnumUnderlyingType ?? type.GetMembers().OfType<IFieldSymbol>().Where(f => !f.IsStatic).Select(f => f.Type).FirstOrDefault();
            string underlying = storage == null ? "int" : TypeName(storage);
            text.Append(pad).Append(access).Append("enum ").Append(Name(type.Name)).Append(" : ").Append(underlying).Append(" {\n");
            foreach (var field in type.GetMembers().OfType<IFieldSymbol>().Where(f => f.IsStatic && f.HasConstantValue))
                text.Append(pad).Append("    ").Append(Name(field.Name)).Append(" = unchecked((").Append(underlying).Append(")(")
                    .Append(Convert.ToString(field.ConstantValue, CultureInfo.InvariantCulture)).Append(field.ConstantValue is ulong ? "UL" : field.ConstantValue is long ? "L" : field.ConstantValue is uint ? "U" : "").Append(")),\n");
            text.Append(pad).Append("}\n");
            return;
        }
        if (shape == "delegate")
        {
            var invoke = type.DelegateInvokeMethod ?? type.GetMembers("Invoke").OfType<IMethodSymbol>().FirstOrDefault();
            if (invoke == null) { text.Append(pad).Append(access).Append("delegate void ").Append(Name(type.Name)).Append("();\n"); return; }
            text.Append(pad).Append(access).Append(Unsafe(invoke) ? "unsafe " : "").Append("delegate ").Append(invoke.ReturnsVoid ? "void" : TypeName(invoke.ReturnType)).Append(' ')
                .Append(Name(type.Name)).Append(TypeParameters(type.TypeParameters)).Append('(').Append(Parameters(invoke.Parameters)).Append(')')
                .Append(Constraints(type.TypeParameters, false)).Append(";\n");
            return;
        }
        string kind = shape;
        string modifiers = shape != "class" ? "" : type.IsStatic ? "static " : type.IsAbstract ? "abstract " : type.IsSealed ? "sealed " : "";
        var bases = new List<string>();
        if (shape == "class" && type.BaseType != null && type.BaseType.ToDisplayString() != "object" && type.BaseType.ToDisplayString() != "System.Object") bases.Add(TypeName(type.BaseType));
        bases.AddRange(type.Interfaces.Select(TypeName));
        text.Append(pad).Append(access).Append(modifiers).Append(kind).Append(' ').Append(Name(type.Name)).Append(TypeParameters(type.TypeParameters))
            .Append(bases.Count > 0 ? " : " + string.Join(", ", bases) : "").Append(Constraints(type.TypeParameters, false)).Append(" {\n");
        string inner = pad + "    ";
        foreach (var nested in type.GetTypeMembers().Where(t => !t.Name.Contains('<') )) RenderType(text, nested, inner);
        bool hasConstructor = false;
        foreach (var member in type.GetMembers().Where(m => Declared(m, type)))
        {
            if (member is IFieldSymbol field)
            {
                text.Append(inner).Append(Access(field)).Append(Unsafe(field) ? "unsafe " : "");
                if (field.IsConst) text.Append("const ").Append(TypeName(field.Type)).Append(' ').Append(Name(field.Name)).Append(" = ").Append(ConstantText(field)).Append(";\n");
                else text.Append(field.IsStatic ? "static " : "").Append(field.IsReadOnly ? "readonly " : "").Append(TypeName(field.Type)).Append(' ').Append(Name(field.Name)).Append(";\n");
            }
            else if (member is IEventSymbol evt)
            {
                if (Explicit(evt)) text.Append(inner).Append("event ").Append(TypeName(evt.Type)).Append(' ').Append(ExplicitName(evt, null)).Append(" { add { ").Append(Throw()).Append("; } remove { ").Append(Throw()).Append("; } }\n");
                else text.Append(inner).Append(Modifiers(evt, type)).Append("event ").Append(TypeName(evt.Type)).Append(' ').Append(Name(evt.Name)).Append(";\n");
            }
            else if (member is IPropertySymbol property)
            {
                bool body = shape != "interface" && !property.IsAbstract;
                string name = property.IsIndexer ? "this[" + Parameters(property.Parameters, true, true) + "]" : Name(property.Name);
                if (Explicit(property)) name = ExplicitName(property, "this[" + Parameters(property.Parameters, false, true) + "]");
                text.Append(inner).Append(Modifiers(property, type)).Append(property.ReturnsByRef ? "ref " : "").Append(TypeName(property.Type)).Append(' ').Append(name).Append(" { ");
                foreach (var accessor in new[] { property.GetMethod, property.SetMethod })
                {
                    if (accessor == null) continue;
                    if (!Explicit(property) && shape != "interface" && !Visible(accessor)) continue;
                    string word = object.ReferenceEquals(accessor, property.GetMethod) ? "get" : accessor.IsInitOnly ? "init" : "set";
                    string narrowed = !Explicit(property) && shape != "interface" && accessor.DeclaredAccessibility != property.DeclaredAccessibility ? Access(accessor) : "";
                    text.Append(narrowed).Append(word).Append(body ? " { " + Throw() + "; } " : "; ");
                }
                text.Append("}\n");
            }
            else if (member is IMethodSymbol method)
            {
                bool body = shape != "interface" && !method.IsAbstract;
                string tail = body ? " { " + Throw() + "; }\n" : ";\n";
                if (method.MethodKind == MethodKind.Constructor)
                {
                    hasConstructor = true;
                    text.Append(inner).Append(Access(method)).Append(Unsafe(method) ? "unsafe " : "").Append(Name(type.Name)).Append('(').Append(Parameters(method.Parameters)).Append(')')
                        .Append(BaseCall(type)).Append(tail);
                }
                else if (method.MethodKind == MethodKind.Conversion)
                    text.Append(inner).Append("public static ").Append(method.Name == "op_Implicit" ? "implicit" : "explicit").Append(" operator ").Append(TypeName(method.ReturnType)).Append('(').Append(Parameters(method.Parameters, false)).Append(')').Append(tail);
                else if (method.MethodKind == MethodKind.UserDefinedOperator)
                {
                    string token = SyntaxFacts.GetText(SyntaxFacts.GetOperatorKind(method.Name));
                    string peer = method.Name switch {
                        "op_Equality" => "op_Inequality", "op_Inequality" => "op_Equality",
                        "op_GreaterThan" => "op_LessThan", "op_LessThan" => "op_GreaterThan",
                        "op_GreaterThanOrEqual" => "op_LessThanOrEqual", "op_LessThanOrEqual" => "op_GreaterThanOrEqual",
                        "op_True" => "op_False", "op_False" => "op_True", _ => null
                    };
                    bool paired = peer == null || type.GetMembers(peer).OfType<IMethodSymbol>().Any(other =>
                        other.MethodKind == MethodKind.UserDefinedOperator && Declared(other, type) &&
                        SymbolEqualityComparer.Default.Equals(method.ReturnType, other.ReturnType) &&
                        method.Parameters.Select(p => p.Type).SequenceEqual(other.Parameters.Select(p => p.Type), SymbolEqualityComparer.Default));
                    if (token.Length > 0) text.Append(inner).Append("public static ").Append(TypeName(method.ReturnType))
                        .Append(paired ? " operator " + token : " " + Name(method.Name)).Append('(').Append(Parameters(method.Parameters, false)).Append(')').Append(tail);
                }
                else
                {
                    string name = Name(method.Name);
                    bool explicitMember = Explicit(method);
                    if (explicitMember) name = ExplicitName(method, null);
                    text.Append(inner).Append(Modifiers(method, type)).Append(method.ReturnsByRef ? "ref " : "").Append(method.ReturnsVoid ? "void" : TypeName(method.ReturnType)).Append(' ')
                        .Append(name).Append(TypeParameters(method.TypeParameters)).Append('(').Append(Parameters(method.Parameters, !explicitMember)).Append(')')
                        .Append(Constraints(method.TypeParameters, method.IsOverride || explicitMember)).Append(tail);
                }
            }
        }
        // Keep a derived declaration constructible when the base has no parameterless constructor.
        if (!hasConstructor && shape == "class" && !type.IsStatic && BaseCall(type).Length > 0)
            text.Append(inner).Append("protected ").Append(Name(type.Name)).Append("()").Append(BaseCall(type)).Append(" { ").Append(Throw()).Append("; }\n");
        text.Append(pad).Append("}\n");
    }

    private static string ConstantText(IFieldSymbol field)
    {
        object value = field.ConstantValue;
        if (value == null) return "default";
        if (value is bool flag) return flag ? "true" : "false";
        if (value is string || value is char) return SymbolDisplay.FormatPrimitive(value, true, false);
        if (value is float single) return float.IsNaN(single) ? "float.NaN" : float.IsInfinity(single) ? (single > 0 ? "float.PositiveInfinity" : "float.NegativeInfinity") : single.ToString("R", CultureInfo.InvariantCulture) + "f";
        if (value is double number) return double.IsNaN(number) ? "double.NaN" : double.IsInfinity(number) ? (number > 0 ? "double.PositiveInfinity" : "double.NegativeInfinity") : number.ToString("R", CultureInfo.InvariantCulture) + "d";
        return "unchecked((" + TypeName(field.Type) + ")(" + Convert.ToString(value, CultureInfo.InvariantCulture) + (value is ulong ? "UL" : value is long ? "L" : value is uint ? "U" : value is decimal ? "m" : "") + "))";
    }

    private static string BaseCall(INamedTypeSymbol type)
    {
        var parent = type.BaseType;
        if (Kind(type) != "class" || parent == null || parent.ToDisplayString() == "object" || parent.ToDisplayString() == "System.Object") return "";
        var constructors = parent.InstanceConstructors.Where(c => c.DeclaredAccessibility != Accessibility.Private).ToList();
        if (constructors.Count == 0 || constructors.Any(c => c.Parameters.Length == 0)) return "";
        var chosen = constructors.OrderBy(c => c.Parameters.Length).First();
        return " : base(" + string.Join(", ", chosen.Parameters.Select(p => (p.RefKind == RefKind.Out ? "out var _" : "default(" + TypeName(p.Type) + ")"))) + ")";
    }
}
