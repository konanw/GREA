// Private-at-runtime Roslyn helper. Roslyn assemblies are resolved from the installed SDK and never packaged.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.Diagnostics;
using Microsoft.CodeAnalysis.Text;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

internal sealed class Request
{
    public string mode { get; set; }
    public string projectRoot { get; set; }
    public List<AssemblyInput> assemblies { get; set; } = new List<AssemblyInput>();
    public RenameInput rename { get; set; }
    public List<PublicStaticApiInput> publicStaticApi { get; set; } = new List<PublicStaticApiInput>();
}
internal sealed class PublicStaticApiInput
{
    public string assembly { get; set; }
    public string path { get; set; }
    public string fullType { get; set; }
}
internal sealed class AssemblyInput
{
    public string name { get; set; }
    public List<string> references { get; set; } = new List<string>();
    public List<string> projectReferences { get; set; } = new List<string>();
    public List<string> defines { get; set; } = new List<string>();
    public string languageVersion { get; set; } = "default";
    public string nullable { get; set; } = "disable";
    public bool allowUnsafe { get; set; }
    public List<SourceInput> files { get; set; } = new List<SourceInput>();
    public Dictionary<string, string> referenceHashes { get; set; } = new Dictionary<string, string>();
    public List<ContextFileInput> analyzers { get; set; } = new List<ContextFileInput>();
    public List<ContextFileInput> additionalFiles { get; set; } = new List<ContextFileInput>();
}
internal sealed class ContextFileInput
{
    public string path { get; set; }
    public string sha256 { get; set; }
}
internal sealed class SourceInput
{
    public string path { get; set; }
    public string absolutePath { get; set; }
    public string sha256 { get; set; }
}
internal sealed class RenameInput
{
    public string kind { get; set; }
    public string symbol { get; set; }
    public string containingType { get; set; }
    public string newName { get; set; }
    public string assembly { get; set; }
}
internal sealed class Patch
{
    public string sourcePath { get; set; }
    public string targetPath { get; set; }
    public string expectedSha256 { get; set; }
    public string afterSha256 { get; set; }
    public string content { get; set; }
    public string metaGuidSha256 { get; set; }
    public string metaSourcePath { get; set; }
    public string metaTargetPath { get; set; }
    public bool preserveMetaGuid { get; set; }
}
internal sealed class AssemblyBuild
{
    public AssemblyInput Input;
    public CSharpCompilation Compilation;
    public List<SyntaxTree> Trees = new List<SyntaxTree>();
    public List<Diagnostic> Diagnostics = new List<Diagnostic>();
    public List<object> AnalyzerDiagnostics = new List<object>();
    public List<object> GeneratorDiagnostics = new List<object>();
    public List<object> AnalysisFailures = new List<object>();
    public List<object> GeneratedSources = new List<object>();
    public List<string> LoadedAnalyzers = new List<string>();
    public List<string> LoadedGenerators = new List<string>();
    public byte[] Emitted;
}

internal sealed class LocalAnalyzerAssemblyLoader : IAnalyzerAssemblyLoader
{
    readonly HashSet<string> locations = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    public void AddDependencyLocation(string fullPath) => locations.Add(Path.GetFullPath(fullPath));
    public Assembly LoadFromPath(string fullPath)
    {
        string path = Path.GetFullPath(fullPath);
        if (!File.Exists(path)) throw new FileNotFoundException("Analyzer dependency is missing", path);
        return AssemblyLoadContext.Default.LoadFromAssemblyPath(path);
    }
}

internal sealed class FileAdditionalText : AdditionalText
{
    readonly string path;
    public FileAdditionalText(string path) => this.path = System.IO.Path.GetFullPath(path);
    public override string Path => path;
    public override SourceText GetText(System.Threading.CancellationToken cancellationToken = default)
        => SourceText.From(File.ReadAllText(path, Encoding.UTF8), Encoding.UTF8);
}

internal static class Program
{
    static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions { PropertyNameCaseInsensitive = true, WriteIndented = true };

    static void Main(string[] args)
    {
        if (args.Length != 2) throw new ArgumentException("Usage: GreaDevelopmentSemantic request.json response.json");
        var request = JsonSerializer.Deserialize<Request>(File.ReadAllText(args[0]), JsonOptions);
        if (request == null) throw new InvalidDataException("Request JSON is empty");
        var response = request.mode == "syntax-audit" || request.mode == "syntax-audit-summary" || request.mode == "syntax-audit-profile" || request.mode == "assembly-audit" ? SyntaxAudit(request) : request.mode == "inspect" ? Inspect(request) : request.mode == "rename" ? Rename(request) :
            throw new InvalidDataException("Unsupported helper mode " + request.mode);
        File.WriteAllText(args[1], JsonSerializer.Serialize(response, JsonOptions) + "\n");
    }

    static object SyntaxAudit(Request request)
    {
        bool summary = request.mode == "syntax-audit-summary" || request.mode == "syntax-audit-profile";
        var rows = new List<object>();
        var trees = new List<SyntaxTree>();
        var byPath = new Dictionary<string, SyntaxTree>();
        foreach (var input in request.assemblies.SelectMany(a => a.files))
        {
            var bytes = File.ReadAllBytes(input.absolutePath);
            var hash = Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
            if (hash != input.sha256) throw new InvalidDataException("Source changed: " + input.path);
            if (byPath.ContainsKey(input.path)) continue;
            var tree = CSharpSyntaxTree.ParseText(Encoding.UTF8.GetString(bytes), new CSharpParseOptions(LanguageVersion.Latest), input.path);
            var root = tree.GetRoot();
            trees.Add(tree);
            byPath.Add(input.path, tree);
            if (summary)
            {
                rows.Add(new { path = input.path, sha256 = hash,
                    diagnostics = DiagnosticSummary(tree.GetDiagnostics()) });
                continue;
            }
            rows.Add(new { path = input.path, sha256 = hash,
                types = root.DescendantNodes().Where(n => n is BaseTypeDeclarationSyntax || n is DelegateDeclarationSyntax)
                    .Select(n => new { name = n is BaseTypeDeclarationSyntax t ? t.Identifier.ValueText : ((DelegateDeclarationSyntax)n).Identifier.ValueText,
                        kind = n.Kind().ToString(), nested = n.Ancestors().Any(p => p is BaseTypeDeclarationSyntax), line = n.GetLocation().GetLineSpan().StartLinePosition.Line + 1 }),
                diagnostics = tree.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).Select(DiagnosticRow).ToArray() });
        }
        var references = request.assemblies.SelectMany(a => a.references).Distinct().ToArray();
        foreach (var assembly in request.assemblies)
            foreach (var reference in assembly.references)
                if (!assembly.referenceHashes.TryGetValue(reference, out var expected) || HashFile(reference) != expected)
                    throw new InvalidDataException("Reference changed: " + reference);
        if (request.mode == "assembly-audit")
        {
            var pending = request.assemblies.ToDictionary(a => a.name);
            var builds = new Dictionary<string, CSharpCompilation>();
            var errors = new List<object>();
            var receipts = new List<object>();
            while (pending.Count != 0)
            {
                var ready = pending.Values.Where(a => a.projectReferences.All(builds.ContainsKey)).OrderBy(a => a.name).ToArray();
                if (ready.Length == 0) throw new InvalidDataException("Missing or cyclic assembly audit dependency");
                foreach (var input in ready)
                {
                    var refs = input.references.Select(r => (MetadataReference)MetadataReference.CreateFromFile(r))
                        .Concat(input.projectReferences.Select(n => builds[n].ToMetadataReference()));
                    var compilation = CSharpCompilation.Create(input.name, input.files.Select(f => byPath[f.path]), refs,
                        new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: true, deterministic: true));
                    var groupDiagnostics = compilation.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).ToArray();
                    string emittedSha256 = null;
                    if (groupDiagnostics.Length == 0)
                    {
                        using var bytes = new MemoryStream();
                        var emitted = compilation.Emit(bytes);
                        groupDiagnostics = emitted.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error).ToArray();
                        if (emitted.Success) emittedSha256 = Convert.ToHexString(SHA256.HashData(bytes.ToArray())).ToLowerInvariant();
                    }
                    errors.AddRange(groupDiagnostics.Select(DiagnosticRow));
                    receipts.Add(new { name = input.name, sourceCount = input.files.Count, projectReferences = input.projectReferences,
                        errorCount = groupDiagnostics.Length, emittedSha256, compilation = emittedSha256 != null ? "emitted_in_memory" : "blocked" });
                    builds.Add(input.name, compilation);
                    pending.Remove(input.name);
                }
            }
            return new { contract = "grea-corpus-syntax/1", files = rows, semanticCompilation = "original_assemblies",
                semanticDiagnostics = errors, assemblies = receipts, native = "not_run" };
        }
        var compilationForAudit = CSharpCompilation.Create("GreaCorpusAudit", trees,
            references.Select(r => MetadataReference.CreateFromFile(r)),
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: true));
        var diagnostics = references.Length == 0 ? Array.Empty<Diagnostic>() : compilationForAudit
            .GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).ToArray();
        if (summary)
            return new { contract = "grea-corpus-syntax-summary/1", files = rows,
                semanticCompilation = references.Length == 0 ? "not_run" : "aggregate_candidate",
                semanticFiles = diagnostics.GroupBy(d => d.Location.GetLineSpan().Path).OrderBy(g => g.Key)
                    .Select(g => new { path = g.Key, errorCount = g.Count(),
                        diagnostics = g.GroupBy(d => d.Id).OrderBy(c => c.Key)
                            .Select(c => new { code = c.Key, count = c.Count(), example = DiagnosticRow(c.First()) }).ToArray() }).ToArray(),
                semanticDiagnostics = DiagnosticSummary(diagnostics),
                diagnosticProfile = request.mode == "syntax-audit-profile" ? ProfileDiagnostics(compilationForAudit, diagnostics) : null,
                native = "not_run" };
        return new { contract = "grea-corpus-syntax/1", files = rows, semanticCompilation = references.Length == 0 ? "not_run" : "aggregate_candidate",
            semanticDiagnostics = diagnostics.Select(DiagnosticRow).ToList(), native = "not_run" };
    }

    static object ProfileDiagnostics(CSharpCompilation compilation, Diagnostic[] diagnostics)
    {
        var markers = new Dictionary<SyntaxTree, Dictionary<TextSpan, string>>();
        var markerCounts = new Dictionary<SyntaxTree, Dictionary<string, int>>();
        var unboundMarkers = new List<object>();
        var models = new Dictionary<SyntaxTree, SemanticModel>();
        foreach (var tree in compilation.SyntaxTrees)
        {
            models[tree] = compilation.GetSemanticModel(tree);
            var map = new Dictionary<TextSpan, string>();
            var counts = new Dictionary<string, int>();
            foreach (var trivia in tree.GetRoot().DescendantTrivia())
            {
                if (!trivia.IsKind(SyntaxKind.MultiLineCommentTrivia)) continue;
                var match = System.Text.RegularExpressions.Regex.Match(trivia.ToString(), @"^/\* source-function:((?:method|function)@[A-Za-z0-9_.:/-]+) \*/$");
                if (!match.Success) continue;
                string sourceMarker = match.Groups[1].Value;
                counts[sourceMarker] = counts.TryGetValue(sourceMarker, out int count) ? count + 1 : 1;
                // The marker belongs to the following expression/local declaration,
                // not every later statement or its containing method.
                var token = trivia.Token.LeadingTrivia.Any(t => t.Span == trivia.Span) ? trivia.Token : trivia.Token.GetNextToken();
                var node = token.Parent?.AncestorsAndSelf()
                    .TakeWhile(n => n.SpanStart == token.SpanStart)
                    .Where(n => n is ExpressionSyntax || n is LocalFunctionStatementSyntax || n is MethodDeclarationSyntax).LastOrDefault();
                if (node == null || map.ContainsKey(node.Span))
                    unboundMarkers.Add(new { path = tree.FilePath, marker = sourceMarker,
                        line = tree.GetLineSpan(trivia.Span).StartLinePosition.Line + 1,
                        reason = node == null ? "no_following_expression_or_method" : "multiple_markers_same_span",
                        nodeKind = node?.Kind().ToString() ?? "none", token = token.ValueText,
                        existingMarker = node != null && map.TryGetValue(node.Span, out string existing) ? existing : "" });
                if (node != null) map[node.Span] = match.Groups[1].Value;
            }
            markers[tree] = map;
            markerCounts[tree] = counts;
        }
        var rows = diagnostics.Select(d =>
        {
            var tree = d.Location.SourceTree;
            var node = tree?.GetRoot().FindToken(d.Location.SourceSpan.Start).Parent;
            var method = node?.AncestorsAndSelf().OfType<MethodDeclarationSyntax>().FirstOrDefault();
            var owner = node?.AncestorsAndSelf().OfType<TypeDeclarationSyntax>().FirstOrDefault();
            var name = node?.AncestorsAndSelf().OfType<SimpleNameSyntax>().FirstOrDefault();
            var member = name?.Parent as MemberAccessExpressionSyntax;
            string role = name?.Parent?.Kind().ToString() ?? node?.Kind().ToString() ?? "assembly";
            if (member != null) role = member.Name == name ? "member-name" : "member-receiver";
            else if (name?.Parent is InvocationExpressionSyntax call && call.Expression == name) role = "direct-call";
            else if (name?.Parent is AssignmentExpressionSyntax assign) role = assign.Left == name ? "assignment-target" : "assignment-value";
            string receiverKind = "none", receiverType = "", symbolKind = "";
            if (member != null && (d.Id == "CS1061" || d.Id == "CS0117"))
            {
                ExpressionSyntax receiver = member.Expression;
                while (receiver is ParenthesizedExpressionSyntax paren) receiver = paren.Expression;
                receiverKind = receiver is ThisExpressionSyntax ? "this" : receiver is IdentifierNameSyntax ? "identifier" : receiver.Kind().ToString();
                receiverType = models[tree].GetTypeInfo(receiver).Type?.ToDisplayString() ?? "unknown";
            }
            if (d.Id == "CS0119" && name != null)
            {
                var symbol = models[tree].GetSymbolInfo(name);
                symbolKind = (symbol.Symbol ?? symbol.CandidateSymbols.FirstOrDefault())?.Kind.ToString() ?? "unknown";
            }
            string marker = "";
            if (node != null)
                foreach (var ancestor in node.AncestorsAndSelf())
                    if (markers[tree].TryGetValue(ancestor.Span, out marker)) break;
            return new { code = d.Id, token = tree?.GetRoot().FindToken(d.Location.SourceSpan.Start).ValueText ?? "<assembly>",
                role, receiverKind, receiverType, symbolKind, path = tree?.FilePath ?? "<assembly>",
                method = method?.Identifier.ValueText ?? "<initializer>", owner = owner?.Identifier.ValueText ?? "",
                marker = marker ?? "", line = d.Location.GetLineSpan().StartLinePosition.Line + 1 };
        }).ToArray();
        var frames = rows.GroupBy(r => new { r.path, r.owner, r.method, r.marker }).OrderByDescending(g => g.Count()).ThenBy(g => g.Key.path, StringComparer.Ordinal)
            .Select(g => new { g.Key.path, g.Key.owner, g.Key.method, g.Key.marker, count = g.Count(),
                codes = g.GroupBy(r => r.code).OrderBy(c => c.Key).ToDictionary(c => c.Key, c => c.Count()) }).ToArray();
        var keptFrames = frames.Take(50000).ToArray();
        var symbols = rows.GroupBy(r => r.code).OrderBy(g => g.Key).Select(g =>
        {
            var groups = g.GroupBy(r => new { r.token, r.receiverType, r.symbolKind }).OrderByDescending(s => s.Count()).ThenBy(s => s.Key.token, StringComparer.Ordinal).ToArray();
            var kept = groups.Take(200).ToArray();
            return new { code = g.Key, count = g.Count(), groups = groups.Length, otherErrors = groups.Skip(200).Sum(s => s.Count()),
                top = kept.Select(s => new { s.Key.token, s.Key.receiverType, s.Key.symbolKind, count = s.Count(), affectedFiles = s.Select(r => r.path).Distinct().Count(),
                    example = s.First() }).ToArray() };
        }).ToArray();
        return new { schemaVersion = 1, errorCount = rows.Length,
            methodDefinitions = compilation.SyntaxTrees.SelectMany(tree => tree.GetRoot().DescendantNodes().OfType<MethodDeclarationSyntax>()
                .Where(method => method.Body != null || method.ExpressionBody != null).Select(method => new {
                    path = tree.FilePath, owner = method.Ancestors().OfType<TypeDeclarationSyntax>().FirstOrDefault()?.Identifier.ValueText ?? "",
                    method = method.Identifier.ValueText, marker = markers[tree].TryGetValue(method.Span, out string marker) ? marker : ""
                })).ToArray(),
            emissionMarkers = markerCounts.SelectMany(t => t.Value.Select(m => new { path = t.Key.FilePath, marker = m.Key, copies = m.Value })).ToArray(),
            unboundMarkerOccurrences = markerCounts.Sum(t => t.Value.Values.Sum()) - markers.Sum(t => t.Value.Count),
            unboundMarkers = unboundMarkers.ToArray(),
            frames = keptFrames, frameGroups = frames.Length, otherFrameErrors = frames.Skip(50000).Sum(g => g.count),
            shapes = rows.GroupBy(r => new { r.code, r.role, r.receiverKind, r.symbolKind }).OrderByDescending(g => g.Count())
                .Select(g => new { g.Key.code, g.Key.role, g.Key.receiverKind, g.Key.symbolKind, count = g.Count() }).ToArray(),
            symbols, boundary = "Overlapping diagnostic dimensions, not independently fixable causes. Source markers identify emitted copies, not semantic equivalence. All counts retained; bounded examples/groups report the remaining error count explicitly." };
    }

    // Count every diagnostic. Only examples are bounded, so large erroneous draft
    // corpora do not exceed the JSON reader's budget or silently lose coverage.
    static object[] DiagnosticSummary(IEnumerable<Diagnostic> diagnostics) => diagnostics
        .Where(d => d.Severity == DiagnosticSeverity.Error).GroupBy(d => d.Id).OrderBy(g => g.Key)
        .Select(g => (object)new { code = g.Key, count = g.Count(),
            affectedFiles = g.Select(d => d.Location.GetLineSpan().Path).Distinct().Count(),
            symbols = g.GroupBy(d => d.Location.IsInSource
                    ? d.Location.SourceTree.GetRoot().FindToken(d.Location.SourceSpan.Start).ValueText : "<assembly>")
                .OrderByDescending(s => s.Count()).ThenBy(s => s.Key, StringComparer.Ordinal).Take(10)
                .Select(s => new { token = s.Key, count = s.Count(),
                    affectedFiles = s.Select(d => d.Location.GetLineSpan().Path).Distinct().Count() }).ToArray(),
            examples = g.Take(3).Select(DiagnosticRow).ToArray() }).ToArray();

    static object Inspect(Request request)
    {
        var builds = BuildAll(request, null);
        var diagnostics = builds.SelectMany(x => x.Diagnostics).Where(x => x.Severity == DiagnosticSeverity.Error).Select(DiagnosticRow).ToList();
        diagnostics.AddRange(builds.SelectMany(x => x.AnalysisFailures));
        return new
        {
            contract = "grea-development-csharp-helper/1",
            status = diagnostics.Count == 0 ? "ok" : "blocked",
            assemblies = builds.Select(x => new
            {
                name = x.Input.name,
                sourceCount = x.Trees.Count,
                sourceFiles = x.Input.files.Select(f => f.path).OrderBy(f => f),
                sources = x.Input.files.Select(f => new { path = f.path, sha256 = f.sha256 }),
                references = x.Input.references,
                referenceHashes = x.Input.referenceHashes,
                projectReferences = x.Input.projectReferences,
                defines = x.Input.defines,
                languageVersion = x.Input.languageVersion,
                analyzerInputs = x.Input.analyzers,
                additionalFileInputs = x.Input.additionalFiles,
                analyzerDiagnostics = x.AnalyzerDiagnostics,
                generatorDiagnostics = x.GeneratorDiagnostics,
                analysisFailures = x.AnalysisFailures,
                loadedAnalyzers = x.LoadedAnalyzers,
                loadedGenerators = x.LoadedGenerators,
                generatedSources = x.GeneratedSources,
                errors = x.Diagnostics.Count(d => d.Severity == DiagnosticSeverity.Error),
                warnings = x.Diagnostics.Count(d => d.Severity == DiagnosticSeverity.Warning),
                sourceSemantics = SourceSemantics(x, request.publicStaticApi),
                declaredTypes = x.Compilation.Assembly.GlobalNamespace.GetNamespaceMembers().SelectMany(FlattenTypes).Select(t => new
                {
                    symbol = Display(t), kind = t.TypeKind.ToString(), partialParts = t.DeclaringSyntaxReferences.Length,
                    source = t.Locations.Any(l => l.IsInSource), unityObject = IsUnityObject(t)
                }).OrderBy(t => t.symbol)
            }).ToArray(),
            diagnostics
        };
    }

    static object[] SourceSemantics(AssemblyBuild build, List<PublicStaticApiInput> publicStaticApi)
    {
        var suppliedPaths = new HashSet<string>(build.Trees.Select(t => NormalizePath(t.FilePath)), StringComparer.Ordinal);
        bool unityEditorDefined = (build.Input.defines ?? new List<string>()).Contains("UNITY_EDITOR", StringComparer.Ordinal);
        bool editorReference = (build.Input.references ?? new List<string>()).Any(p =>
            Path.GetFileNameWithoutExtension(p).StartsWith("UnityEditor", StringComparison.Ordinal));
        bool editorAssembly = build.Input.name.EndsWith("-Editor", StringComparison.Ordinal);
        // A runtime assembly can be compiled in the Editor domain and can reference
        // UnityEditor APIs under UNITY_EDITOR. Only Unity's reserved default editor
        // assembly identity proves that every source in this input is editor-only.
        bool editorDomain = unityEditorDefined && build.Input.name == "Assembly-CSharp-Editor";
        var result = new List<object>();
        foreach (var tree in build.Trees.OrderBy(t => t.FilePath, StringComparer.Ordinal))
        {
            var model = build.Compilation.GetSemanticModel(tree, ignoreAccessibility: false);
            var root = tree.GetRoot();
            var declared = root.DescendantNodes().OfType<BaseTypeDeclarationSyntax>()
                .Select(n => (node: n, symbol: model.GetDeclaredSymbol(n) as INamedTypeSymbol))
                .Where(x => x.symbol != null).ToArray();
            var typeRows = declared.Select(x => TypeSemanticRow(x.symbol, declared.Length,
                (publicStaticApi ?? new List<PublicStaticApiInput>()).Any(row =>
                    row.assembly == build.Input.name && row.path == NormalizePath(tree.FilePath) &&
                    row.fullType == ReflectionFullName(x.symbol)))).ToArray();

            var dependencies = new Dictionary<string, object>(StringComparer.Ordinal);
            foreach (var node in root.DescendantNodes())
            {
                if (node is ExpressionSyntax || node is TypeSyntax || node is AttributeSyntax)
                {
                    var info = model.GetSymbolInfo(node);
                    var symbol = info.Symbol ?? (info.CandidateSymbols.Length == 1 ? info.CandidateSymbols[0] : null);
                    AddSourceDependency(symbol, tree, suppliedPaths, dependencies);
                }
                if (node is ExpressionSyntax || node is TypeSyntax)
                {
                    var typeInfo = model.GetTypeInfo(node);
                    AddSourceDependency(typeInfo.Type, tree, suppliedPaths, dependencies);
                    AddSourceDependency(typeInfo.ConvertedType, tree, suppliedPaths, dependencies);
                }
            }

            var unresolved = build.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error &&
                    d.Location != Location.None && d.Location.SourceTree == tree)
                .Select(d => (object)new { code = d.Id, message = d.GetMessage(), span = d.Location.SourceSpan.Start })
                .ToArray();
            var lateBound = new List<object>();
            foreach (var invocation in root.DescendantNodes().OfType<InvocationExpressionSyntax>())
            {
                var method = model.GetSymbolInfo(invocation).Symbol as IMethodSymbol;
                if (IsLateBoundMethod(method))
                {
                    var strings = invocation.ArgumentList.Arguments.Select(a => model.GetConstantValue(a.Expression))
                        .Where(v => v.HasValue && v.Value is string).Select(v => (string)v.Value).ToArray();
                    lateBound.Add(new { symbol = FullSourceSymbolName(method), path = tree.FilePath,
                        span = invocation.SpanStart, stringValues = strings, reason = "reflection or dynamic lookup can depend on runtime names" });
                }
                else if (method == null && (model.GetTypeInfo(invocation.Expression).Type?.TypeKind == TypeKind.Dynamic ||
                    model.GetSymbolInfo(invocation).CandidateReason == CandidateReason.LateBound))
                    lateBound.Add(new { symbol = "dynamic invocation", path = tree.FilePath,
                        span = invocation.SpanStart, stringValues = Array.Empty<string>(), reason = "invocation is dynamically bound" });
            }
            var editorReasons = new List<string>();
            if (unityEditorDefined) editorReasons.Add("UNITY_EDITOR is an active compilation symbol; this alone does not prove editor-only scope");
            if (editorReference) editorReasons.Add("assembly compile references include UnityEditor metadata; this alone does not prove editor-only scope");
            if (editorAssembly) editorReasons.Add("assembly name has an Editor suffix; custom assembly scope is not inferred from its name");
            if (editorDomain) editorReasons.Add("assembly identity is Unity's reserved Assembly-CSharp-Editor default editor domain");
            result.Add(new
            {
                path = tree.FilePath,
                types = typeRows,
                dependencies = dependencies.Values.OrderBy(x => x.ToString(), StringComparer.Ordinal).ToArray(),
                unresolved,
                lateBoundDependencies = lateBound.ToArray(),
                editorOnly = editorDomain,
                editorOnlyReasons = editorReasons.ToArray(),
                editorEvidence = new { definesUnityEditor = unityEditorDefined, referencedUnityEditor = editorReference,
                    assemblyName = build.Input.name, editorSuffixHint = editorAssembly,
                    reservedDefaultEditorAssembly = editorDomain, compileDomainKnown = editorDomain }
            });
        }
        return result.ToArray();
    }

    static object TypeSemanticRow(INamedTypeSymbol type, int sourceTypeCount, bool collectPublicStaticApi)
    {
        var carrierReasons = new List<string>();
        var reasons = new List<string>();
        if (type.TypeKind != TypeKind.Class) { carrierReasons.Add("declaration is not a class"); reasons.Add("declaration is not a class"); }
        var baseType = type.BaseType;
        var baseIsSchemaRoot = false;
        for (var current = baseType; current != null; current = current.BaseType)
            if (current.ToDisplayString() == "UnityEngine.MonoBehaviour" || current.ToDisplayString() == "UnityEngine.ScriptableObject")
                baseIsSchemaRoot = true;
        if (!baseIsSchemaRoot) { carrierReasons.Add("base chain does not resolve to MonoBehaviour or ScriptableObject"); reasons.Add("base chain does not resolve to MonoBehaviour or ScriptableObject"); }
        var sourceTypeDeclarations = type.DeclaringSyntaxReferences.Select(r => r.GetSyntax())
            .OfType<BaseTypeDeclarationSyntax>().ToArray();
        if (sourceTypeDeclarations.Length != 1) { carrierReasons.Add("type has multiple declaration parts"); reasons.Add("type has multiple declaration parts"); }
        if (sourceTypeCount != 1) { carrierReasons.Add("source file does not declare exactly one type"); reasons.Add("source file does not declare exactly one type"); }
        var localTypes = sourceTypeDeclarations.SelectMany(n => n.DescendantNodesAndSelf().OfType<BaseTypeDeclarationSyntax>())
            .Where(n => n != sourceTypeDeclarations.FirstOrDefault()).ToArray();
        if (localTypes.Length != 0) { carrierReasons.Add("declaration contains nested types"); reasons.Add("declaration contains nested types"); }
        if (type.Interfaces.Length != 0) { carrierReasons.Add("type implements interfaces"); reasons.Add("type implements interfaces"); }
        if (!type.GetMembers().OfType<IFieldSymbol>().Any(f => !f.IsImplicitlyDeclared))
        { carrierReasons.Add("type declares no fields"); reasons.Add("type declares no fields"); }
        foreach (var member in type.GetMembers())
        {
            if (member is IFieldSymbol field)
            {
                if (field.IsStatic || field.IsConst) { carrierReasons.Add("type contains a static or constant field"); reasons.Add("type contains a static or constant field"); }
                if (HasFieldInitializer(field)) reasons.Add("field has an initializer");
            }
            else if (member is IMethodSymbol method && !method.IsImplicitlyDeclared && method.MethodKind == MethodKind.Constructor)
            { carrierReasons.Add("type declares a constructor"); reasons.Add("type declares a constructor"); }
            else if (!member.IsImplicitlyDeclared)
            { carrierReasons.Add("type contains non-field behavior or state members"); reasons.Add("type contains non-field behavior or state members"); }
        }
        var fields = type.GetMembers().OfType<IFieldSymbol>().Where(f => !f.IsImplicitlyDeclared)
            .OrderBy(f => f.Name, StringComparer.Ordinal)
            .Select(f => new { name = f.Name, type = ReflectionFullName(f.Type), assembly = ContainingAssemblyIdentity(f.Type)?.Name,
                serialized = IsSerializedField(f) }).ToArray();
        var hierarchy = new List<INamedTypeSymbol>();
        for (var current = type; current != null && current.ToDisplayString() != "UnityEngine.MonoBehaviour" &&
             current.ToDisplayString() != "UnityEngine.ScriptableObject"; current = current.BaseType)
            hierarchy.Add(current);
        var serializedFields = hierarchy.SelectMany(t => t.GetMembers().OfType<IFieldSymbol>())
            .Where(IsSerializedField).Select(f => new { name = f.Name, type = ReflectionFullName(f.Type),
                assembly = ContainingAssemblyIdentity(f.Type)?.Name, declaringType = ReflectionFullName(f.ContainingType),
                serializationMode = f.GetAttributes().Any(a => a.AttributeClass?.ToDisplayString() == "UnityEngine.SerializeReference") ? "managed-reference" : "inline-or-unity-object",
                formerlySerializedAs = f.GetAttributes().Where(a => a.AttributeClass?.ToDisplayString() == "UnityEngine.Serialization.FormerlySerializedAsAttribute")
                    .Select(a => a.ConstructorArguments.Length == 1 ? a.ConstructorArguments[0].Value as string : null).Where(v => v != null).ToArray() })
            .OrderBy(f => f.declaringType).ThenBy(f => f.name).ToArray();
        var eventMethods = hierarchy.SelectMany(t => t.GetMembers().OfType<IMethodSymbol>())
            .Where(m => m.MethodKind == MethodKind.Ordinary && !m.IsStatic && m.DeclaredAccessibility == Accessibility.Public)
            .Select(m => new { name = m.Name, returnType = ReflectionFullName(m.ReturnType),
                returnAssembly = ContainingAssemblyIdentity(m.ReturnType)?.Name,
                parameters = m.Parameters.Select(p => new { type = ReflectionFullName(p.Type), assembly = ContainingAssemblyIdentity(p.Type)?.Name, refKind = p.RefKind.ToString() }).ToArray(),
                genericArity = m.Arity }).OrderBy(m => m.name).ToArray();
        return new
        {
            fullName = ReflectionFullName(type), assembly = type.ContainingAssembly?.Identity.Name,
            baseType = baseType == null ? null : ReflectionFullName(baseType),
            baseAssembly = baseType?.ContainingAssembly?.Identity.Name,
            interfaces = type.Interfaces.Select(i => new { type = ReflectionFullName(i), assembly = i.ContainingAssembly?.Identity.Name }).ToArray(),
            kind = type.TypeKind.ToString(), isStatic = type.IsStatic, unityObject = IsUnityObject(type), fields, serializedFields, eventMethods,
            typeAccessibility = type.DeclaredAccessibility.ToString(), typeAttributes = ApiAttributes(type),
            typeParameters = ApiTypeParameters(type.TypeParameters),
            publicStaticApiCollected = collectPublicStaticApi,
            publicStaticMembers = collectPublicStaticApi ? type.GetMembers().Where(m => m.DeclaredAccessibility == Accessibility.Public &&
                (m.IsStatic || m is INamedTypeSymbol)).OrderBy(ApiMemberKey, StringComparer.Ordinal).Select(PublicApiMember).ToArray() : Array.Empty<object>(),
            fieldCarrier = carrierReasons.Count == 0,
            fieldCarrierReasons = carrierReasons.Distinct().ToArray(),
            schemaOnly = reasons.Count == 0, schemaOnlyReasons = reasons.Distinct().ToArray()
        };
    }

    static string ApiMemberKey(ISymbol member) => member.Kind + ":" + member.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat);
    static string ApiType(ITypeSymbol type)
    {
        if (type == null) return null;
        string value = ReflectionFullName(type) + "@" + ContainingAssemblyIdentity(type)?.Name + ":" + type.NullableAnnotation;
        if (type is IArrayTypeSymbol array) return value + "[" + array.Rank + ":" + ApiType(array.ElementType) + "]";
        if (type is IPointerTypeSymbol pointer) return value + "[" + ApiType(pointer.PointedAtType) + "]";
        if (type is INamedTypeSymbol named && named.TypeArguments.Length != 0)
            value += "[" + string.Join(",", named.TypeArguments.Select(ApiType)) + "]";
        return value;
    }
    static object[] ApiAttributes(ISymbol member) => member.GetAttributes().Select(a => new
    {
        type = ApiType(a.AttributeClass),
        arguments = a.ConstructorArguments.Select(v => v.ToCSharpString()).ToArray(),
        namedArguments = a.NamedArguments.OrderBy(v => v.Key, StringComparer.Ordinal).Select(v => new { name = v.Key, value = v.Value.ToCSharpString() }).ToArray()
    }).OrderBy(a => a.type, StringComparer.Ordinal).Cast<object>().ToArray();
    static object[] ApiTypeParameters(IEnumerable<ITypeParameterSymbol> parameters) => parameters.Select(p => new
    {
        name = p.Name, variance = p.Variance.ToString(), p.Ordinal, p.HasConstructorConstraint,
        p.HasReferenceTypeConstraint, p.HasValueTypeConstraint, p.HasUnmanagedTypeConstraint, p.HasNotNullConstraint,
        constraints = p.ConstraintTypes.Select(ApiType).OrderBy(v => v, StringComparer.Ordinal).ToArray()
    }).Cast<object>().ToArray();
    static object[] ApiParameters(IEnumerable<IParameterSymbol> parameters) => parameters.Select(p => new
    {
        name = p.Name, type = ApiType(p.Type), refKind = p.RefKind.ToString(), p.IsOptional, p.IsParams,
        p.HasExplicitDefaultValue, defaultValue = p.HasExplicitDefaultValue ? SymbolDisplay.FormatPrimitive(p.ExplicitDefaultValue, true, false) : null,
        attributes = ApiAttributes(p)
    }).Cast<object>().ToArray();
    static object PublicApiMember(ISymbol member)
    {
        var method = member as IMethodSymbol; var property = member as IPropertySymbol;
        var field = member as IFieldSymbol; var eventSymbol = member as IEventSymbol; var nested = member as INamedTypeSymbol;
        var display = SymbolDisplayFormat.FullyQualifiedFormat.WithMemberOptions(SymbolDisplayMemberOptions.IncludeAccessibility |
            SymbolDisplayMemberOptions.IncludeModifiers | SymbolDisplayMemberOptions.IncludeType | SymbolDisplayMemberOptions.IncludeParameters |
            SymbolDisplayMemberOptions.IncludeRef | SymbolDisplayMemberOptions.IncludeConstantValue | SymbolDisplayMemberOptions.IncludeExplicitInterface)
            .WithParameterOptions(SymbolDisplayParameterOptions.IncludeType | SymbolDisplayParameterOptions.IncludeName |
                SymbolDisplayParameterOptions.IncludeParamsRefOut | SymbolDisplayParameterOptions.IncludeDefaultValue)
            .WithGenericsOptions(SymbolDisplayGenericsOptions.IncludeTypeParameters | SymbolDisplayGenericsOptions.IncludeTypeConstraints |
                SymbolDisplayGenericsOptions.IncludeVariance);
        return new
        {
            kind = member.Kind.ToString(), name = member.MetadataName, member.IsStatic, accessibility = member.DeclaredAccessibility.ToString(),
            signature = member.ToDisplayString(display), attributes = ApiAttributes(member),
            type = ApiType(method?.ReturnType ?? property?.Type ?? field?.Type ?? eventSymbol?.Type ?? nested),
            refKind = method?.RefKind.ToString() ?? property?.RefKind.ToString(), methodKind = method?.MethodKind.ToString(),
            extension = method?.IsExtensionMethod ?? false,
            parameters = ApiParameters(method != null ? method.Parameters : property != null ? property.Parameters : Enumerable.Empty<IParameterSymbol>()),
            typeParameters = ApiTypeParameters(method != null ? method.TypeParameters : nested != null ? nested.TypeParameters : Enumerable.Empty<ITypeParameterSymbol>()),
            constant = field?.HasConstantValue == true ? SymbolDisplay.FormatPrimitive(field.ConstantValue, true, false) : null,
            readOnly = field?.IsReadOnly ?? property?.IsReadOnly ?? false,
            getter = property?.GetMethod?.DeclaredAccessibility.ToString(), setter = property?.SetMethod?.DeclaredAccessibility.ToString(),
            initOnly = property?.SetMethod?.IsInitOnly ?? false,
            nestedKind = nested?.TypeKind.ToString(), nestedBase = ApiType(nested?.BaseType),
            nestedInterfaces = nested == null ? Array.Empty<string>() : nested.Interfaces.Select(ApiType).OrderBy(v => v, StringComparer.Ordinal).ToArray(),
            members = nested == null ? Array.Empty<object>() : nested.GetMembers().Where(m =>
                m.DeclaredAccessibility == Accessibility.Public).OrderBy(ApiMemberKey, StringComparer.Ordinal).Select(PublicApiMember).ToArray()
        };
    }

    static bool HasFieldInitializer(IFieldSymbol field)
        => field.DeclaringSyntaxReferences.Select(r => r.GetSyntax()).OfType<VariableDeclaratorSyntax>()
            .Any(v => v.Initializer != null);

    static void AddSourceDependency(ISymbol symbol, SyntaxTree fromTree, HashSet<string> suppliedPaths,
        Dictionary<string, object> dependencies)
    {
        if (symbol == null) return;
        if (symbol is IAliasSymbol alias) symbol = alias.Target;
        if (symbol == null || symbol is INamespaceSymbol || symbol is IAssemblySymbol || symbol is IModuleSymbol) return;
        if (symbol is IMethodSymbol method) AddSourceDependencyLocation(method.ContainingType, fromTree, suppliedPaths, dependencies);
        else if (symbol is IFieldSymbol field) AddSourceDependencyLocation(field.ContainingType, fromTree, suppliedPaths, dependencies);
        AddSourceDependencyLocation(symbol, fromTree, suppliedPaths, dependencies);
    }

    static void AddSourceDependencyLocation(ISymbol symbol, SyntaxTree fromTree, HashSet<string> suppliedPaths,
        Dictionary<string, object> dependencies)
    {
        if (symbol == null || symbol is INamespaceSymbol || symbol is IAssemblySymbol || symbol is IModuleSymbol) return;
        foreach (var location in symbol.Locations.Where(l => l.IsInSource && l.SourceTree != null))
        {
            string path = NormalizePath(location.SourceTree.FilePath);
            if (!suppliedPaths.Contains(path) || location.SourceTree == fromTree) continue;
            string assembly = symbol.ContainingAssembly?.Identity.Name ?? "";
            string display = FullSourceSymbolName(symbol);
            string key = path + "\n" + assembly + "\n" + display;
            dependencies[key] = new { path = location.SourceTree.FilePath, assembly, symbol = display };
        }
    }

    static string NormalizePath(string value) => (value ?? "").Replace('\\', '/');

    static string FullSourceSymbolName(ISymbol symbol)
    {
        if (symbol is IMethodSymbol method)
            return ReflectionFullName(method.ContainingType) + "." + method.MetadataName + "(" +
                string.Join(",", method.Parameters.Select(p => ReflectionFullName(p.Type))) + ")";
        if (symbol is IFieldSymbol field) return ReflectionFullName(field.ContainingType) + "." + field.MetadataName;
        if (symbol is IPropertySymbol property) return ReflectionFullName(property.ContainingType) + "." + property.MetadataName;
        if (symbol is IEventSymbol eventSymbol) return ReflectionFullName(eventSymbol.ContainingType) + "." + eventSymbol.MetadataName;
        if (symbol is INamedTypeSymbol type) return ReflectionFullName(type);
        return Display(symbol);
    }

    static bool IsLateBoundMethod(IMethodSymbol method)
    {
        if (method == null || method.ContainingType == null) return false;
        string type = method.ContainingType.ToDisplayString();
        string ns = method.ContainingType.ContainingNamespace?.ToDisplayString() ?? "";
        if (type == "System.Type" && (method.Name == "GetType" || method.Name == "GetMethod" ||
            method.Name == "GetField" || method.Name == "GetProperty" || method.Name == "GetMembers")) return true;
        if (ns == "System.Reflection" && (method.Name.StartsWith("Invoke", StringComparison.Ordinal) ||
            method.Name.StartsWith("Load", StringComparison.Ordinal))) return true;
        if (type == "System.Activator" && method.Name == "CreateInstance") return true;
        if (type == "UnityEngine.Resources" && method.Name.StartsWith("Load", StringComparison.Ordinal)) return true;
        return type == "UnityEngine.AssetBundle" && method.Name.StartsWith("Load", StringComparison.Ordinal);
    }

    static string ReflectionFullName(ITypeSymbol type)
    {
        if (type == null) return null;
        if (type is IArrayTypeSymbol array)
            return ReflectionFullName(array.ElementType) + "[" + new string(',', Math.Max(0, array.Rank - 1)) + "]";
        if (type is IPointerTypeSymbol pointer) return ReflectionFullName(pointer.PointedAtType) + "*";
        if (type is ITypeParameterSymbol parameter) return (parameter.TypeParameterKind == TypeParameterKind.Method ? "!!" : "!") + parameter.Ordinal;
        if (type is not INamedTypeSymbol named) return type.ToDisplayString();
        var name = ReflectionMetadataName(named.OriginalDefinition);
        if (!named.IsGenericType || named.TypeArguments.Length == 0) return name;
        return name + "[" + string.Join(",", named.TypeArguments.Select(argument => "[" + ReflectionFullName(argument) + ", " + ReflectionAssemblyIdentity(ContainingAssemblyIdentity(argument)) + "]")) + "]";
    }

    static AssemblyIdentity ContainingAssemblyIdentity(ITypeSymbol type)
        => type is IArrayTypeSymbol array ? ContainingAssemblyIdentity(array.ElementType) :
           type is IPointerTypeSymbol pointer ? ContainingAssemblyIdentity(pointer.PointedAtType) : type?.ContainingAssembly?.Identity;

    static string ReflectionMetadataName(INamedTypeSymbol type)
    {
        string name = type.MetadataName;
        if (type.ContainingType != null) return ReflectionMetadataName(type.ContainingType) + "+" + name;
        string ns = type.ContainingNamespace == null || type.ContainingNamespace.IsGlobalNamespace ? "" : type.ContainingNamespace.ToDisplayString() + ".";
        return ns + name;
    }

    static string ReflectionAssemblyIdentity(AssemblyIdentity identity)
    {
        if (identity == null) return "";
        string culture = string.IsNullOrEmpty(identity.CultureName) ? "neutral" : identity.CultureName;
        string token = identity.PublicKeyToken == null || identity.PublicKeyToken.Length == 0 ? "null" :
            string.Concat(identity.PublicKeyToken.Select(b => b.ToString("x2")));
        return identity.Name + ", Version=" + identity.Version + ", Culture=" + culture + ", PublicKeyToken=" + token;
    }

    static IEnumerable<INamedTypeSymbol> FlattenTypes(INamespaceSymbol ns)
    {
        foreach (var type in ns.GetTypeMembers()) yield return type;
        foreach (var child in ns.GetNamespaceMembers())
            foreach (var type in FlattenTypes(child)) yield return type;
    }

    static object Rename(Request request)
    {
        if (request.rename == null) throw new InvalidDataException("Rename details are required");
        var builds = BuildAll(request, null);
        var errors = builds.SelectMany(x => x.Diagnostics).Where(x => x.Severity == DiagnosticSeverity.Error).Select(DiagnosticRow).ToList();
        errors.AddRange(builds.SelectMany(x => x.AnalysisFailures));
        if (errors.Count != 0)
            return Failure("Baseline compilation contains errors; Roslyn symbol identity is not complete.", errors);
        var targetBuild = builds.SingleOrDefault(x => x.Input.name == request.rename.assembly);
        if (targetBuild == null) return Failure("Requested assembly is not present in the compile input.", new object[] { new { code = "ASSEMBLY_NOT_FOUND", assembly = request.rename.assembly } });
        ISymbol target = ResolveTarget(targetBuild.Compilation, request.rename);
        if (target == null) return Failure("Requested symbol is missing, ambiguous, or not source-backed.", new object[] { new { code = "SYMBOL_NOT_SOURCE_BACKED", symbol = request.rename.symbol, kind = request.rename.kind } });
        if (target.Locations.Any(l => !l.IsInSource))
            return Failure("A symbol reference resolves outside the supplied source set.", new object[] { new { code = "EXTERNAL_SYMBOL_REFERENCE", symbol = Display(target) } });
        if (request.rename.kind == "type" && target is INamedTypeSymbol movedType && IsUnityObject(movedType) &&
            HasMovedFrom(movedType) && !MovedFromAllowsMultiple(targetBuild.Compilation))
            return Failure("The type already carries a single-use MovedFrom identity; adding the current type as another migration source would break that identity.",
                new object[] { new { code = "MOVED_FROM_MIGRATION_CHAIN_UNSUPPORTED", symbol = Display(target),
                    existingMovedFrom = movedType.GetAttributes().Where(a => a.AttributeClass?.ToDisplayString() == "UnityEngine.Scripting.APIUpdating.MovedFromAttribute")
                        .Select(a => a.ToString()).ToArray(), allowMultiple = false } });
        if (request.rename.kind == "namespace" && target is INamespaceSymbol && !MovedFromAllowsMultiple(targetBuild.Compilation))
        {
            var affected = builds.SelectMany(build => FlattenTypes(build.Compilation.Assembly.GlobalNamespace))
                .Where(type => type.Locations.Any(location => location.IsInSource) && IsUnityObject(type) &&
                    NamespaceHasPrefix(type.ContainingNamespace, request.rename.symbol) && HasMovedFrom(type))
                .Select(type => new { symbol = Display(type), existingMovedFrom = type.GetAttributes()
                    .Where(a => a.AttributeClass?.ToDisplayString() == "UnityEngine.Scripting.APIUpdating.MovedFromAttribute")
                    .Select(a => a.ToString()).ToArray() }).ToArray();
            if (affected.Length != 0)
                return Failure("Namespace migration would add a second single-use MovedFrom identity to existing Unity types.",
                    affected.Select(type => (object)new { code = "MOVED_FROM_MIGRATION_CHAIN_UNSUPPORTED",
                        symbol = type.symbol, existingMovedFrom = type.existingMovedFrom, allowMultiple = false }));
        }
        if (request.rename.kind == "type" && target is INamedTypeSymbol generic && generic.Arity != 0)
            return Failure("Generic type renames are outside the supported subset.", new object[] { new { code = "GENERIC_TYPE_UNSUPPORTED", symbol = Display(target) } });
        if (request.rename.kind == "serialized_field" && !(target is IFieldSymbol serialized && IsSerializedField(serialized)))
            return Failure("The selected field is not a supported serialized field on a Unity object.", new object[] { new { code = "FIELD_NOT_SERIALIZED", symbol = Display(target) } });
        if (HasCollision(targetBuild.Compilation, target, request.rename))
            return Failure("The destination symbol already exists in the containing scope.", new object[] { new { code = "RENAME_COLLISION", symbol = request.rename.newName } });
        if (request.rename.kind == "serialized_field" && targetBuild.Compilation.GetTypeByMetadataName("UnityEngine.Serialization.FormerlySerializedAsAttribute") == null)
            return Failure("Unity FormerlySerializedAsAttribute is absent from the compilation references.", new object[] { new { code = "FORMERLY_SERIALIZED_AS_UNAVAILABLE" } });

        var targetKey = SymbolKey(target);
        var unknown = new List<object>();
        var patches = new List<Patch>();
        int boundReferenceCount = 0;
        int declarationCount = 0;
        bool partialTarget = target is INamedTypeSymbol named && named.DeclaringSyntaxReferences.Length > 1;
        foreach (var build in builds)
        {
            foreach (var tree in build.Trees)
            {
                var model = build.Compilation.GetSemanticModel(tree, ignoreAccessibility: false);
                string before = tree.GetText().ToString();
                var root = tree.GetRoot();
                var oldSimple = request.rename.kind == "serialized_field" ? request.rename.symbol : target.Name;
                foreach (var text in root.DescendantTrivia(descendIntoTrivia: true).Where(t => t.IsKind(SyntaxKind.DisabledTextTrivia)))
                {
                    var disabledTokens = CSharpSyntaxTree.ParseText(text.ToString(), tree.Options as CSharpParseOptions).GetRoot().DescendantTokens();
                    if (disabledTokens.Any(t => t.IsKind(SyntaxKind.IdentifierToken) && t.ValueText == oldSimple))
                        unknown.Add(new { code = "CONDITIONAL_DISABLED_REFERENCE", path = tree.FilePath, span = text.SpanStart, symbol = oldSimple });
                }
                var checkedConstantSpans = new HashSet<Microsoft.CodeAnalysis.Text.TextSpan>();
                foreach (var expression in root.DescendantNodes().OfType<ExpressionSyntax>())
                {
                    var constant = model.GetConstantValue(expression);
                    if (!constant.HasValue || constant.Value is not string value || !checkedConstantSpans.Add(expression.Span) ||
                        IsAssetAddressExpression(model, expression) || !ContainsSymbolText(value, request.rename, target)) continue;
                    unknown.Add(new { code = "UNKNOWN_STRING_REFERENCE", path = tree.FilePath, span = expression.SpanStart, value });
                }
                foreach (var textPart in root.DescendantNodes().OfType<InterpolatedStringTextSyntax>())
                    if (ContainsSymbolText(textPart.TextToken.ValueText, request.rename, target))
                        unknown.Add(new { code = "UNKNOWN_INTERPOLATED_STRING_REFERENCE", path = tree.FilePath, span = textPart.SpanStart, value = textPart.TextToken.ValueText });
                foreach (var invocation in root.DescendantNodes().OfType<InvocationExpressionSyntax>().Where(invocation => IsReflectionTypeLookup(model, invocation)))
                    foreach (var argument in invocation.ArgumentList.Arguments)
                    {
                        if (IsAssetAddressInvocation(model, invocation, argument)) continue;
                        var constant = model.GetConstantValue(argument.Expression);
                        if (constant.HasValue && constant.Value is string) continue;
                        if (IsClosedSafeStringParameter(model, argument.Expression, request.rename, target)) continue;
                        if (model.GetTypeInfo(argument.Expression).ConvertedType?.SpecialType == SpecialType.System_String)
                            unknown.Add(new { code = "UNKNOWN_DYNAMIC_REFLECTION_REFERENCE", path = tree.FilePath,
                                span = argument.Expression.SpanStart, api = model.GetSymbolInfo(invocation).Symbol?.ToDisplayString(),
                                expression = argument.Expression.ToString() });
                    }

                var rewriter = new BoundRenameRewriter(model, request.rename, targetKey, target);
                var changedRoot = rewriter.Visit(root);
                boundReferenceCount += rewriter.ReferenceCount;
                declarationCount += rewriter.DeclarationCount;
                if (rewriter.Unsupported.Count != 0) unknown.AddRange(rewriter.Unsupported);
                string after = changedRoot.ToFullString();
                if (after == before) continue;
                var source = request.projectRoot == null ? null : Path.GetFullPath(Path.IsPathRooted(tree.FilePath) ? tree.FilePath : Path.Combine(request.projectRoot, tree.FilePath));
                string relative = Path.GetRelativePath(request.projectRoot, source).Replace('\\', '/');
                string targetPath = relative;
                string metaHash = null;
                bool preserveMeta = false;
                if (request.rename.kind == "type" && target is INamedTypeSymbol type && IsUnityObject(type) &&
                    Path.GetFileNameWithoutExtension(relative) == target.Name)
                {
                    targetPath = Path.Combine(Path.GetDirectoryName(relative) ?? "", request.rename.newName + ".cs").Replace('\\', '/');
                    string metaPath = source + ".meta";
                    if (!File.Exists(metaPath))
                        unknown.Add(new { code = "MONOSCRIPT_META_MISSING", path = relative, message = "Unity script GUID cannot be preserved without the adjacent .meta." });
                    else
                    {
                        metaHash = HashFile(metaPath);
                        preserveMeta = true;
                    }
                }
                patches.Add(new Patch { sourcePath = relative, targetPath = targetPath, expectedSha256 = tree.FilePath == null ? HashText(before) : FindSourceHash(request, relative),
                    afterSha256 = HashText(after), content = after, metaGuidSha256 = metaHash,
                    metaSourcePath = preserveMeta ? relative + ".meta" : null,
                    metaTargetPath = preserveMeta ? targetPath + ".meta" : null, preserveMetaGuid = preserveMeta });
            }
            var generatedTrees = build.Compilation.SyntaxTrees.Where(tree => !build.Trees.Contains(tree));
            foreach (var tree in generatedTrees)
            {
                var root = tree.GetRoot();
                string oldSimple = request.rename.kind == "serialized_field" ? request.rename.symbol : target.Name;
                foreach (var literal in root.DescendantNodes().OfType<LiteralExpressionSyntax>().Where(n => n.IsKind(SyntaxKind.StringLiteralExpression)))
                    if (ContainsSymbolText(literal.Token.ValueText, request.rename, target))
                        unknown.Add(new { code = "UNKNOWN_GENERATED_STRING_REFERENCE", path = tree.FilePath,
                            span = literal.SpanStart, value = literal.Token.ValueText });
                foreach (var token in root.DescendantTokens().Where(t => t.IsKind(SyntaxKind.IdentifierToken) && t.ValueText == oldSimple))
                    if (token.Parent is null || build.Compilation.GetSemanticModel(tree).GetSymbolInfo(token.Parent).Symbol is not ISymbol)
                        unknown.Add(new { code = "UNKNOWN_GENERATED_IDENTIFIER_REFERENCE", path = tree.FilePath,
                            span = token.SpanStart, value = token.ValueText });
            }
        }
        if (unknown.Count != 0)
            return Failure("Unknown, inactive-conditional, or serialized migration references prevent an automatic candidate.", unknown);
        if (declarationCount == 0 || boundReferenceCount == 0 && request.rename.kind != "namespace")
            return Failure("Roslyn did not bind a complete declaration/reference set for this rename.", new object[] { new { code = "SYMBOL_BINDING_INCOMPLETE", declarations = declarationCount, references = boundReferenceCount } });
        var emittedRequest = CloneWithPatches(request, builds, patches);
        var afterBuilds = BuildAll(emittedRequest, patches);
        var afterErrors = afterBuilds.SelectMany(x => x.Diagnostics).Where(x => x.Severity == DiagnosticSeverity.Error).Select(DiagnosticRow).ToList();
        afterErrors.AddRange(afterBuilds.SelectMany(x => x.AnalysisFailures));
        if (afterErrors.Count != 0)
        {
            if (request.rename.kind == "type")
            {
                var afterTargetAssembly = afterBuilds.SingleOrDefault(x => x.Input.name == request.rename.assembly);
                string requestedType = request.rename.symbol.TrimStart("global::".ToCharArray());
                int separator = requestedType.LastIndexOf('.');
                string candidateType = (separator < 0 ? "" : requestedType.Substring(0, separator + 1)) + request.rename.newName;
                var declaration = afterTargetAssembly?.Compilation.GetTypeByMetadataName(candidateType);
                afterErrors.Add(new { code = "CANDIDATE_TYPE_BINDING_SUMMARY", assembly = request.rename.assembly,
                    candidateType, candidateDeclarationFound = declaration != null,
                    candidateDeclarationIsSourceBacked = declaration?.Locations.Any(location => location.IsInSource) ?? false,
                    assemblyBindings = afterBuilds.Select(build => new { name = build.Input.name,
                        resolvesCandidate = build.Compilation.GetTypeByMetadataName(candidateType) != null,
                        hasEmittedImage = build.Emitted != null, projectReferences = build.Input.projectReferences }).ToArray(),
                    editedSources = patches.Select(p => new { path = p.sourcePath, targetPath = p.targetPath,
                        sha256 = p.afterSha256, length = p.content.Length,
                        qualifiedCandidateReferences = CountText(p.content, request.rename.symbol.Substring(0, Math.Max(0, request.rename.symbol.LastIndexOf('.') + 1)) + request.rename.newName),
                        simpleCandidateReferences = CountText(p.content, request.rename.newName),
                        candidateLines = p.content.Split('\n').Where(line => line.Contains(request.rename.newName, StringComparison.Ordinal)).Take(4).ToArray() }).ToArray() });
            }
            return Failure("Candidate compilation introduced or retained compiler errors.", afterErrors);
        }
        return new
        {
            contract = "grea-development-csharp-helper/1",
            status = "ok",
            kind = request.rename.kind,
            symbol = Display(target),
            assembly = targetBuild.Input.name,
            declarationCount,
            boundReferenceCount,
            partialTypeSupported = partialTarget,
            inheritanceReferences = "Roslyn-bound type references, including base lists, are rewritten when present in supplied source assemblies.",
            aliasReferences = "Roslyn-bound alias targets are rewritten; alias identifiers are retained.",
            reflection = "String-valued dynamic references are not rewritten; matching string literals block the plan.",
            defines = builds.Select(x => new { assembly = x.Input.name, symbols = x.Input.defines }).ToArray(),
            assemblies = builds.Select(x => new { name = x.Input.name,
                sources = x.Input.files.Select(f => new { path = f.path, sha256 = f.sha256 }),
                references = x.Input.references, referenceHashes = x.Input.referenceHashes,
                projectReferences = x.Input.projectReferences,
                analyzerInputs = x.Input.analyzers, additionalFileInputs = x.Input.additionalFiles,
                analyzerDiagnostics = x.AnalyzerDiagnostics, generatorDiagnostics = x.GeneratorDiagnostics,
                analysisFailures = x.AnalysisFailures, loadedAnalyzers = x.LoadedAnalyzers,
                loadedGenerators = x.LoadedGenerators, generatedSources = x.GeneratedSources }).ToArray(),
            candidateAssemblies = afterBuilds.Select(x => new { name = x.Input.name,
                analyzerDiagnostics = x.AnalyzerDiagnostics, generatorDiagnostics = x.GeneratorDiagnostics,
                analysisFailures = x.AnalysisFailures, generatedSources = x.GeneratedSources }).ToArray(),
            baselineDiagnostics = builds.SelectMany(x => x.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Warning)).Select(DiagnosticRow).ToArray(),
            candidateErrors = afterErrors,
            patches,
            unknownReferences = unknown
        };
    }

    static object Failure(string message, IEnumerable<object> diagnostics) => new
    {
        contract = "grea-development-csharp-helper/1", status = "blocked", message, patches = Array.Empty<Patch>(),
        diagnostics = diagnostics.ToArray(), unknownReferences = diagnostics.ToArray()
    };

    static Request CloneWithPatches(Request request, List<AssemblyBuild> builds, List<Patch> patches)
    {
        var clone = JsonSerializer.Deserialize<Request>(JsonSerializer.Serialize(request, JsonOptions), JsonOptions);
        var map = patches.ToDictionary(p => p.sourcePath, p => p.content, StringComparer.Ordinal);
        foreach (var assembly in clone.assemblies)
            foreach (var file in assembly.files)
                if (map.TryGetValue(file.path, out string text))
                {
                    string from = Path.GetFullPath(Path.Combine(request.projectRoot, file.path));
                    file.absolutePath = from;
                    file.sha256 = HashText(text);
                    // Reuse the original logical path; BuildAll reads overlay content below.
                }
        // The helper reuses an explicit overlay for verification rather than writing candidate sources.
        _overlays = map;
        return clone;
    }
    static Dictionary<string, string> _overlays;

    static List<AssemblyBuild> BuildAll(Request request, List<Patch> overlays)
    {
        if (overlays != null) _overlays = overlays.ToDictionary(p => p.sourcePath, p => p.content, StringComparer.Ordinal);
        else if (_overlays == null) _overlays = new Dictionary<string, string>();
        var specs = request.assemblies.ToDictionary(x => x.name, StringComparer.Ordinal);
        var ordered = new List<AssemblyInput>();
        var visiting = new HashSet<string>(); var visited = new HashSet<string>();
        Action<AssemblyInput> visit = null;
        visit = item =>
        {
            if (visited.Contains(item.name)) return;
            if (!visiting.Add(item.name)) throw new InvalidDataException("Compilation project reference cycle at " + item.name);
            foreach (var dep in item.projectReferences ?? new List<string>())
                if (specs.TryGetValue(dep, out var dependency)) visit(dependency);
                else throw new InvalidDataException("Project reference is not supplied: " + dep);
            visiting.Remove(item.name); visited.Add(item.name); ordered.Add(item);
        };
        foreach (var item in request.assemblies) visit(item);
        var result = new List<AssemblyBuild>();
        var emitted = new Dictionary<string, byte[]>(StringComparer.Ordinal);
        foreach (var item in ordered)
        {
            var references = new List<MetadataReference>();
            foreach (var path in item.references.Distinct(StringComparer.OrdinalIgnoreCase))
            {
                if (!File.Exists(path)) throw new FileNotFoundException("Metadata reference missing", path);
                references.Add(MetadataReference.CreateFromFile(path));
            }
            foreach (var dependency in item.projectReferences ?? new List<string>())
            {
                if (emitted.TryGetValue(dependency, out var image)) references.Add(MetadataReference.CreateFromImage(image));
            }
            if (!LanguageVersionFacts.TryParse(item.languageVersion ?? "default", out var language))
                throw new InvalidDataException("Unsupported C# languageVersion " + item.languageVersion);
            var parse = new CSharpParseOptions(language, preprocessorSymbols: item.defines ?? new List<string>());
            var trees = new List<SyntaxTree>();
            foreach (var source in item.files)
            {
                string text;
                if (_overlays.TryGetValue(source.path, out var overlay)) text = overlay;
                else
                {
                    if (HashFile(source.absolutePath) != source.sha256)
                        throw new InvalidDataException("Compile input changed after inventory: " + source.path);
                    text = File.ReadAllText(source.absolutePath);
                }
                trees.Add(CSharpSyntaxTree.ParseText(text, parse, source.path));
            }
            var nullable = (item.nullable ?? "disable").ToLowerInvariant() switch
            {
                "enable" => NullableContextOptions.Enable,
                "annotations" => NullableContextOptions.Annotations,
                "warnings" => NullableContextOptions.Warnings,
                _ => NullableContextOptions.Disable
            };
            var compilation = CSharpCompilation.Create(item.name, trees, references,
                new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: item.allowUnsafe, nullableContextOptions: nullable));
            var build = new AssemblyBuild { Input = item, Compilation = compilation, Trees = trees };
            foreach (var input in item.analyzers ?? new List<ContextFileInput>())
                if (!File.Exists(input.path) || HashFile(input.path) != input.sha256)
                    throw new InvalidDataException("Analyzer input changed after context inventory: " + input.path);
            foreach (var input in item.additionalFiles ?? new List<ContextFileInput>())
                if (!File.Exists(input.path) || HashFile(input.path) != input.sha256)
                    throw new InvalidDataException("Additional file changed after context inventory: " + input.path);
            var additionalTexts = (item.additionalFiles ?? new List<ContextFileInput>())
                .Select(x => (AdditionalText)new FileAdditionalText(x.path)).ToList();
            if ((item.analyzers?.Count ?? 0) != 0)
            {
                var loader = new LocalAnalyzerAssemblyLoader();
                foreach (var analyzer in item.analyzers) loader.AddDependencyLocation(analyzer.path);
                var analyzerLoadFailures = new List<object>();
                var analyzerReferences = new List<AnalyzerFileReference>();
                foreach (var analyzer in item.analyzers)
                {
                    var reference = new AnalyzerFileReference(analyzer.path, loader);
                    reference.AnalyzerLoadFailed += (_, args) => analyzerLoadFailures.Add(new {
                        code = "ANALYZER_LOAD_FAILED", path = analyzer.path, message = args.Message, typeName = args.TypeName });
                    analyzerReferences.Add(reference);
                }
                var generators = analyzerReferences.SelectMany(x => x.GetGenerators(LanguageNames.CSharp)).ToList();
                build.LoadedGenerators.AddRange(generators.Select(x => x.GetType().FullName).Where(x => x != null));
                if (generators.Count != 0)
                {
                    GeneratorDriver driver = CSharpGeneratorDriver.Create(generators, additionalTexts, parse, null);
                    driver = driver.RunGeneratorsAndUpdateCompilation(compilation, out var generatedCompilation, out var generatorDiagnostics);
                    compilation = (CSharpCompilation)generatedCompilation;
                    build.GeneratorDiagnostics.AddRange(generatorDiagnostics.Select(DiagnosticRow));
                    build.Diagnostics.AddRange(generatorDiagnostics);
                    foreach (var diagnostic in generatorDiagnostics.Where(d => d.Id == "CS8784" || d.Id == "CS8785"))
                        build.AnalysisFailures.Add(new { code = "SOURCE_GENERATOR_FAILED", id = diagnostic.Id,
                            message = diagnostic.GetMessage(), path = diagnostic.Location.IsInSource ? diagnostic.Location.SourceTree.FilePath : null });
                    var run = driver.GetRunResult();
                    foreach (var generatorResult in run.Results)
                        foreach (var generated in generatorResult.GeneratedSources)
                        {
                            string generatedText = generated.SourceText.ToString();
                            build.GeneratedSources.Add(new { generator = generatorResult.Generator.GetType().FullName,
                                hintName = generated.HintName, sha256 = HashText(generatedText), textLength = generatedText.Length });
                        }
                }
                var analyzers = analyzerReferences.SelectMany(x => x.GetAnalyzers(LanguageNames.CSharp)).ToList();
                build.LoadedAnalyzers.AddRange(analyzers.Select(x => x.GetType().FullName).Where(x => x != null));
                build.AnalysisFailures.AddRange(analyzerLoadFailures);
                if (analyzers.Count != 0)
                {
                    var analyzerDiagnostics = compilation.WithAnalyzers(System.Collections.Immutable.ImmutableArray.CreateRange(analyzers))
                        .GetAnalyzerDiagnosticsAsync().GetAwaiter().GetResult();
                    build.AnalyzerDiagnostics.AddRange(analyzerDiagnostics.Select(DiagnosticRow));
                    build.Diagnostics.AddRange(analyzerDiagnostics);
                    foreach (var diagnostic in analyzerDiagnostics.Where(d => d.Id == "AD0001"))
                        build.AnalysisFailures.Add(new { code = "DIAGNOSTIC_ANALYZER_FAILED", id = diagnostic.Id,
                            message = diagnostic.GetMessage(), path = diagnostic.Location.IsInSource ? diagnostic.Location.SourceTree.FilePath : null });
                }
            }
            build.Compilation = compilation;
            build.Diagnostics.AddRange(compilation.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error || d.Severity == DiagnosticSeverity.Warning));
            build.Diagnostics = build.Diagnostics.Distinct().ToList();
            using var stream = new MemoryStream();
            var emit = compilation.Emit(stream);
            if (emit.Success) { build.Emitted = stream.ToArray(); emitted[item.name] = build.Emitted; }
            result.Add(build);
        }
        return result;
    }

    static string FindSourceHash(Request request, string relativePath)
    {
        string normalized = relativePath.Replace('\\', '/');
        return request.assemblies.SelectMany(a => a.files).First(f => f.path.Replace('\\', '/') == normalized).sha256;
    }

    static ISymbol ResolveTarget(CSharpCompilation compilation, RenameInput rename)
    {
        ISymbol target = null;
        if (rename.kind == "type") target = compilation.GetTypeByMetadataName(rename.symbol.TrimStart("global::".ToCharArray()));
        else if (rename.kind == "namespace") target = FindNamespace(compilation.Assembly.GlobalNamespace, rename.symbol.Split('.'));
        else if (rename.kind == "serialized_field")
        {
            var type = compilation.GetTypeByMetadataName(rename.containingType.TrimStart("global::".ToCharArray()));
            var members = type?.GetMembers(rename.symbol).OfType<IFieldSymbol>().ToArray() ?? Array.Empty<IFieldSymbol>();
            if (members.Length == 1) target = members[0];
        }
        return target != null && target.Locations.Any(l => l.IsInSource) ? target : null;
    }

    static INamespaceSymbol FindNamespace(INamespaceSymbol current, string[] parts, int index = 0)
    {
        if (index == parts.Length) return current;
        var matches = current.GetNamespaceMembers().Where(x => x.Name == parts[index]).ToArray();
        return matches.Length == 1 ? FindNamespace(matches[0], parts, index + 1) : null;
    }

    static bool HasCollision(CSharpCompilation compilation, ISymbol target, RenameInput rename)
    {
        if (rename.kind == "type" && target is INamedTypeSymbol type)
        {
            string ns = type.ContainingNamespace.IsGlobalNamespace ? "" : type.ContainingNamespace.ToDisplayString();
            string metadataName = (ns.Length == 0 ? "" : ns + ".") + rename.newName;
            return compilation.GetTypeByMetadataName(metadataName) != null;
        }
        if (rename.kind == "serialized_field" && target is IFieldSymbol field)
            return field.ContainingType.GetMembers(rename.newName).Length != 0;
        if (rename.kind == "namespace" && target is INamespaceSymbol nsym)
        {
            var parent = nsym.ContainingNamespace;
            return parent.GetNamespaceMembers().Any(x => x.Name == rename.newName);
        }
        return false;
    }

    static bool IsSerializedField(IFieldSymbol field)
    {
        if (field.IsStatic || field.IsConst || field.IsReadOnly || !IsUnityObject(field.ContainingType)) return false;
        if (field.GetAttributes().Any(a => a.AttributeClass?.ToDisplayString() == "System.NonSerializedAttribute")) return false;
        return field.DeclaredAccessibility == Accessibility.Public || field.GetAttributes().Any(a =>
            a.AttributeClass?.ToDisplayString() == "UnityEngine.SerializeField" ||
            a.AttributeClass?.ToDisplayString() == "UnityEngine.SerializeReference");
    }

    static bool IsUnityObject(INamedTypeSymbol type)
    {
        for (var current = type; current != null; current = current.BaseType)
        {
            var name = current.ToDisplayString();
            if (name == "UnityEngine.MonoBehaviour" || name == "UnityEngine.ScriptableObject") return true;
        }
        return false;
    }

    static bool HasMovedFrom(INamedTypeSymbol type)
        => type.GetAttributes().Any(a => a.AttributeClass?.ToDisplayString() == "UnityEngine.Scripting.APIUpdating.MovedFromAttribute");

    static bool MovedFromAllowsMultiple(CSharpCompilation compilation)
    {
        var movedFrom = compilation.GetTypeByMetadataName("UnityEngine.Scripting.APIUpdating.MovedFromAttribute");
        var usageAttribute = compilation.GetTypeByMetadataName("System.AttributeUsageAttribute");
        if (movedFrom == null || usageAttribute == null) return false;
        var usage = movedFrom.GetAttributes().FirstOrDefault(a => SymbolEqualityComparer.Default.Equals(a.AttributeClass, usageAttribute));
        return usage != null && usage.NamedArguments.Any(pair => pair.Key == "AllowMultiple" && pair.Value.Value is bool value && value);
    }

    static string Display(ISymbol symbol) => symbol.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat).Replace("global::", "");
    static string SymbolKey(ISymbol symbol)
    {
        if (symbol is INamespaceSymbol ns) return "N:" + Display(ns) + "@" + ns.ContainingAssembly?.Identity.Name;
        if (symbol is IFieldSymbol field) return "F:" + Display(field.ContainingType) + "." + field.Name + "@" + field.ContainingAssembly.Identity.Name;
        return "T:" + Display(symbol) + "@" + symbol.ContainingAssembly?.Identity.Name;
    }
    static bool Same(ISymbol symbol, string key) => symbol != null && SymbolKey(symbol) == key;

    static bool IsAssetAddressExpression(SemanticModel model, ExpressionSyntax expression)
    {
        var argument = expression.AncestorsAndSelf().OfType<ArgumentSyntax>().FirstOrDefault();
        var invocation = argument?.Parent?.Parent as InvocationExpressionSyntax;
        return invocation != null && IsAssetAddressInvocation(model, invocation, argument);
    }

    static bool IsAssetAddressInvocation(SemanticModel model, InvocationExpressionSyntax invocation, ArgumentSyntax argument)
    {
        var method = model.GetSymbolInfo(invocation).Symbol as IMethodSymbol;
        if (method == null || invocation.ArgumentList.Arguments.Count == 0 ||
            invocation.ArgumentList.Arguments[0].Span != argument.Span) return false;
        string type = method.ContainingType?.ToDisplayString();
        return type == "UnityEngine.Resources" && method.Name == "Load" ||
            type == "UnityEngine.SceneManagement.SceneManager" && (method.Name == "LoadScene" || method.Name == "LoadSceneAsync") ||
            type == "UnityEngine.AddressableAssets.Addressables" && method.Name == "LoadAssetAsync";
    }

    static bool IsReflectionTypeLookup(SemanticModel model, InvocationExpressionSyntax invocation)
    {
        var method = model.GetSymbolInfo(invocation).Symbol as IMethodSymbol;
        if (method == null) return false;
        string type = method.ContainingType?.ToDisplayString();
        return type == "System.Type" && method.Name == "GetType" ||
            type == "System.Reflection.Assembly" && method.Name == "GetType" ||
            type == "System.Activator" && method.Name == "CreateInstance";
    }

    // Resolve the narrow case where reflection receives a method parameter and every
    // source callsite supplies a compile-time string that cannot name the symbol being
    // changed. This keeps generic reflection dynamic while proving constant wrappers
    // such as FindEditorType("UnityEditor.GameView") safe.
    static bool IsClosedSafeStringParameter(SemanticModel model, ExpressionSyntax expression, RenameInput rename, ISymbol target)
    {
        if (expression is not IdentifierNameSyntax identifier ||
            model.GetSymbolInfo(identifier).Symbol is not IParameterSymbol parameter) return false;
        var method = parameter.ContainingSymbol as IMethodSymbol;
        if (method == null) return false;
        int calls = 0;
        foreach (var tree in model.Compilation.SyntaxTrees)
        {
            var callerModel = model.Compilation.GetSemanticModel(tree);
            foreach (var invocation in tree.GetRoot().DescendantNodes().OfType<InvocationExpressionSyntax>())
            {
                if (!SymbolEqualityComparer.Default.Equals(callerModel.GetSymbolInfo(invocation).Symbol, method)) continue;
                int ordinal = parameter.Ordinal;
                if (invocation.ArgumentList.Arguments.Count <= ordinal) return false;
                var supplied = invocation.ArgumentList.Arguments[ordinal].Expression;
                var constant = callerModel.GetConstantValue(supplied);
                if (!constant.HasValue || constant.Value is not string value || ContainsSymbolText(value, rename, target)) return false;
                calls++;
            }
        }
        return calls > 0;
    }

    static bool ContainsSymbolText(string text, RenameInput rename, ISymbol target)
    {
        if (string.IsNullOrEmpty(text)) return false;
        var full = Display(target);
        var simple = rename.kind == "serialized_field" ? rename.symbol : target.Name;
        if (rename.kind == "namespace")
            return text == rename.symbol || text == "global::" + rename.symbol || text.StartsWith(rename.symbol + ".", StringComparison.Ordinal);
        if (text == full || text == "global::" + full || text == simple) return true;
        return false;
    }

    static string HashText(string text) => Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(text))).ToLowerInvariant();
    static int CountText(string source, string value)
    {
        if (string.IsNullOrEmpty(value)) return 0;
        int count = 0, index = 0;
        while ((index = source.IndexOf(value, index, StringComparison.Ordinal)) >= 0) { count++; index += value.Length; }
        return count;
    }
    static string HashFile(string path) => Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(path))).ToLowerInvariant();
    static object DiagnosticRow(Diagnostic d) => new
    {
        code = d.Id, severity = d.Severity.ToString(), message = d.GetMessage(),
        path = d.Location.IsInSource ? d.Location.SourceTree.FilePath : null,
        line = d.Location.IsInSource ? d.Location.GetLineSpan().StartLinePosition.Line + 1 : 0,
        column = d.Location.IsInSource ? d.Location.GetLineSpan().StartLinePosition.Character + 1 : 0
    };

    static bool NamespaceHasPrefix(INamespaceSymbol symbol, string prefix)
    {
        string value = symbol.IsGlobalNamespace ? "" : symbol.ToDisplayString();
        return value == prefix || value.StartsWith(prefix + ".", StringComparison.Ordinal);
    }

    sealed class BoundRenameRewriter : CSharpSyntaxRewriter
    {
        readonly SemanticModel model; readonly RenameInput rename; readonly string key; readonly ISymbol target;
        readonly string assembly;
        public int ReferenceCount; public int DeclarationCount;
        public readonly List<object> Unsupported = new List<object>();
        public BoundRenameRewriter(SemanticModel model, RenameInput rename, string key, ISymbol target)
        { this.model = model; this.rename = rename; this.key = key; this.target = target; assembly = target.ContainingAssembly?.Identity.Name ?? rename.assembly; }
        bool IsTarget(SyntaxNode node)
        {
            var symbol = model.GetSymbolInfo(node).Symbol;
            if (symbol == null && node is QualifiedNameSyntax qualified) symbol = model.GetSymbolInfo(qualified.Right).Symbol;
            if (symbol == null && node is AliasQualifiedNameSyntax aliasQualified) symbol = model.GetSymbolInfo(aliasQualified.Name).Symbol;
            if (symbol == null && node is IdentifierNameSyntax identifier) symbol = model.GetAliasInfo(identifier)?.Target;
            if (symbol == null && node is GenericNameSyntax generic) symbol = model.GetAliasInfo(generic)?.Target;
            return Same(symbol, key);
        }
        SyntaxToken RenameToken(SyntaxToken token)
        {
            ReferenceCount++;
            return SyntaxFactory.Identifier(token.LeadingTrivia, rename.newName, token.TrailingTrivia);
        }
        public override SyntaxNode VisitIdentifierName(IdentifierNameSyntax node)
        {
            // `var` binds to the inferred type semantically, but remains a contextual
            // keyword and must never be rewritten as a type identifier.
            if (rename.kind == "type" && node.Identifier.ValueText == "var") return base.VisitIdentifierName(node);
            if (rename.kind == "namespace")
            {
                var ns = model.GetSymbolInfo(node).Symbol as INamespaceSymbol;
                if (ns != null && Same(ns, key) && node.Parent is NamespaceDeclarationSyntax declaration && declaration.Name == node)
                    return SyntaxFactory.ParseName(rename.newName).WithTriviaFrom(node);
            }
            return IsTarget(node) ? node.WithIdentifier(RenameToken(node.Identifier)) : base.VisitIdentifierName(node);
        }
        public override SyntaxNode VisitGenericName(GenericNameSyntax node)
            => IsTarget(node) ? node.WithIdentifier(RenameToken(node.Identifier)) : base.VisitGenericName(node);
        public override SyntaxNode VisitQualifiedName(QualifiedNameSyntax node)
        {
            if (rename.kind == "namespace")
            {
                var full = model.GetSymbolInfo(node).Symbol as INamespaceSymbol;
                if (full != null && Same(full, key)) return NamespaceReference(rename.newName).WithTriviaFrom(node);
                var left = model.GetSymbolInfo(node.Left).Symbol as INamespaceSymbol;
                if (left != null && Same(left, key)) return node.WithLeft(NamespaceReference(rename.newName).WithTriviaFrom(node.Left)).WithRight((SimpleNameSyntax)Visit(node.Right));
            }
            // A fully-qualified type reference must retain its left-hand qualifier.  Rewriting
            // the bound type's identifier in place avoids turning
            // `global::A.B.OldType` into an unqualified `NewType`.
            if (rename.kind == "type" && IsTarget(node))
            {
                if (node.Right is IdentifierNameSyntax rightIdentifier)
                    return node.WithRight(rightIdentifier.WithIdentifier(RenameToken(rightIdentifier.Identifier)));
                if (node.Right is GenericNameSyntax rightGeneric)
                    return node.WithRight(rightGeneric.WithIdentifier(RenameToken(rightGeneric.Identifier)));
            }
            return base.VisitQualifiedName(node);
        }
        public override SyntaxNode VisitAliasQualifiedName(AliasQualifiedNameSyntax node)
        {
            if (rename.kind == "namespace")
            {
                var ns = model.GetSymbolInfo(node).Symbol as INamespaceSymbol;
                if (ns != null && Same(ns, key)) return NamespaceReference(rename.newName).WithTriviaFrom(node);
            }
            if (rename.kind == "type" && IsTarget(node) && node.Name is IdentifierNameSyntax rightIdentifier)
                return node.WithName(rightIdentifier.WithIdentifier(RenameToken(rightIdentifier.Identifier)));
            return base.VisitAliasQualifiedName(node);
        }
        public override SyntaxNode VisitUsingDirective(UsingDirectiveSyntax node)
        {
            if (rename.kind == "namespace" && node.Name != null && IsTarget(node.Name))
            {
                ReferenceCount++;
                return node.WithName(NamespaceReference(rename.newName).WithTriviaFrom(node.Name));
            }
            return base.VisitUsingDirective(node);
        }
        public override SyntaxNode VisitNamespaceDeclaration(NamespaceDeclarationSyntax node)
        {
            var declared = model.GetDeclaredSymbol(node) as INamespaceSymbol;
            if (rename.kind == "namespace" && declared != null && NamespaceHasPrefix(declared, rename.symbol))
            {
                var enclosing = node.Ancestors().OfType<BaseNamespaceDeclarationSyntax>().FirstOrDefault();
                var enclosingSymbol = enclosing == null ? null : model.GetDeclaredSymbol(enclosing) as INamespaceSymbol;
                if (enclosingSymbol != null && NamespaceHasPrefix(enclosingSymbol, rename.symbol))
                    return base.VisitNamespaceDeclaration(node);
                if (enclosingSymbol != null)
                {
                    Unsupported.Add(new { code = "NESTED_NAMESPACE_MOVE_UNSUPPORTED", path = node.SyntaxTree.FilePath, span = node.SpanStart,
                        message = "A matching namespace declaration is nested under a namespace outside the move target." });
                    return base.VisitNamespaceDeclaration(node);
                }
                DeclarationCount++;
                var replacement = NamespaceReplacement(declared, node.Name);
                return node.WithName(replacement).WithExterns(VisitList(node.Externs)).WithUsings(VisitList(node.Usings)).WithMembers(VisitList(node.Members));
            }
            return base.VisitNamespaceDeclaration(node);
        }
        public override SyntaxNode VisitFileScopedNamespaceDeclaration(FileScopedNamespaceDeclarationSyntax node)
        {
            var declared = model.GetDeclaredSymbol(node) as INamespaceSymbol;
            if (rename.kind == "namespace" && declared != null && NamespaceHasPrefix(declared, rename.symbol))
            {
                DeclarationCount++;
                var replacement = NamespaceReplacement(declared, node.Name);
                return node.WithName(replacement).WithExterns(VisitList(node.Externs)).WithUsings(VisitList(node.Usings));
            }
            return base.VisitFileScopedNamespaceDeclaration(node);
        }
        NameSyntax NamespaceReplacement(INamespaceSymbol declared, NameSyntax original)
        {
            string oldName = declared.ToDisplayString();
            string suffix = oldName.Length == rename.symbol.Length ? "" : oldName.Substring(rename.symbol.Length);
            return SyntaxFactory.ParseName(rename.newName + suffix).WithTriviaFrom(original);
        }
        NameSyntax NamespaceReference(string name) => SyntaxFactory.ParseName("global::" + name);
        public override SyntaxNode VisitClassDeclaration(ClassDeclarationSyntax node)
        {
            var visited = (ClassDeclarationSyntax)base.VisitClassDeclaration(node);
            var symbol = model.GetDeclaredSymbol(node) as INamedTypeSymbol;
            if (rename.kind == "type" && Same(symbol, key))
            {
                DeclarationCount++;
                visited = visited.WithIdentifier(DeclarationToken(node.Identifier));
                return IsFirstPart(symbol, node) ? AddMovedFrom(visited, symbol, node.Identifier.ValueText) : visited;
            }
            if (rename.kind == "namespace" && symbol != null && IsUnityObject(symbol) && NamespaceHasPrefix(symbol.ContainingNamespace, rename.symbol) && IsFirstPart(symbol, node))
                return AddMovedFrom(visited, symbol, symbol.Name);
            return visited;
        }
        public override SyntaxNode VisitConstructorDeclaration(ConstructorDeclarationSyntax node)
        {
            var symbol = model.GetDeclaredSymbol(node) as IMethodSymbol;
            if (rename.kind != "type" || symbol?.MethodKind != MethodKind.Constructor || !Same(symbol.ContainingType, key))
                return base.VisitConstructorDeclaration(node);
            ReferenceCount++;
            return node.WithIdentifier(RenameToken(node.Identifier));
        }
        public override SyntaxNode VisitDestructorDeclaration(DestructorDeclarationSyntax node)
        {
            var symbol = model.GetDeclaredSymbol(node) as IMethodSymbol;
            if (rename.kind != "type" || symbol?.MethodKind != MethodKind.Destructor || !Same(symbol.ContainingType, key))
                return base.VisitDestructorDeclaration(node);
            ReferenceCount++;
            return node.WithIdentifier(RenameToken(node.Identifier));
        }
        public override SyntaxNode VisitStructDeclaration(StructDeclarationSyntax node)
        {
            var visited = (StructDeclarationSyntax)base.VisitStructDeclaration(node);
            if (rename.kind != "type" || !Same(model.GetDeclaredSymbol(node), key)) return visited;
            DeclarationCount++; return visited.WithIdentifier(DeclarationToken(node.Identifier));
        }
        public override SyntaxNode VisitInterfaceDeclaration(InterfaceDeclarationSyntax node)
        {
            var visited = (InterfaceDeclarationSyntax)base.VisitInterfaceDeclaration(node);
            if (rename.kind != "type" || !Same(model.GetDeclaredSymbol(node), key)) return visited;
            DeclarationCount++; return visited.WithIdentifier(DeclarationToken(node.Identifier));
        }
        public override SyntaxNode VisitEnumDeclaration(EnumDeclarationSyntax node)
        {
            var visited = (EnumDeclarationSyntax)base.VisitEnumDeclaration(node);
            if (rename.kind != "type" || !Same(model.GetDeclaredSymbol(node), key)) return visited;
            DeclarationCount++; return visited.WithIdentifier(DeclarationToken(node.Identifier));
        }
        public override SyntaxNode VisitRecordDeclaration(RecordDeclarationSyntax node)
        {
            var visited = (RecordDeclarationSyntax)base.VisitRecordDeclaration(node);
            var symbol = model.GetDeclaredSymbol(node) as INamedTypeSymbol;
            if (rename.kind == "type" && Same(symbol, key))
            {
                DeclarationCount++;
                visited = visited.WithIdentifier(DeclarationToken(node.Identifier));
                return IsFirstPart(symbol, node) ? AddMovedFrom(visited, symbol, node.Identifier.ValueText) : visited;
            }
            if (rename.kind == "namespace" && symbol != null && IsUnityObject(symbol) && NamespaceHasPrefix(symbol.ContainingNamespace, rename.symbol) && IsFirstPart(symbol, node))
                return AddMovedFrom(visited, symbol, symbol.Name);
            return visited;
        }
        static bool IsFirstPart(INamedTypeSymbol type, SyntaxNode node) => type.DeclaringSyntaxReferences
            .OrderBy(r => r.SyntaxTree.FilePath, StringComparer.Ordinal).ThenBy(r => r.Span.Start)
            .FirstOrDefault()?.Span.Start == node.SpanStart;
        public override SyntaxNode VisitDelegateDeclaration(DelegateDeclarationSyntax node)
        {
            if (rename.kind == "type" && Same(model.GetDeclaredSymbol(node), key))
            { DeclarationCount++; return node.WithIdentifier(DeclarationToken(node.Identifier)); }
            return base.VisitDelegateDeclaration(node);
        }
        SyntaxToken DeclarationToken(SyntaxToken token) => SyntaxFactory.Identifier(token.LeadingTrivia, rename.newName, token.TrailingTrivia);
        SyntaxNode AddMovedFrom(SyntaxNode node, INamedTypeSymbol type, string priorName)
        {
            if (type == null || !IsUnityObject(type)) return node;
            string oldNamespace = type.ContainingNamespace.IsGlobalNamespace ? "" : type.ContainingNamespace.ToDisplayString();
            string fromName = rename.kind == "type" ? priorName : type.Name;
            var attribute = ParseAttribute("[global::UnityEngine.Scripting.APIUpdating.MovedFromAttribute(true, " +
                JsonSerializer.Serialize(oldNamespace) + ", " + JsonSerializer.Serialize(assembly) + ", " + JsonSerializer.Serialize(fromName) + ")] ");
            return node switch
            {
                ClassDeclarationSyntax c => c.AddAttributeLists(attribute.WithTrailingTrivia(SyntaxFactory.ElasticCarriageReturnLineFeed)),
                RecordDeclarationSyntax r => r.AddAttributeLists(attribute.WithTrailingTrivia(SyntaxFactory.ElasticCarriageReturnLineFeed)),
                _ => node
            };
        }
        static AttributeListSyntax ParseAttribute(string text) => SyntaxFactory.ParseCompilationUnit(text + "class __GreaDevelopmentAttributeHost {}")
            .Members.OfType<ClassDeclarationSyntax>().Single().AttributeLists.Single();
        bool HasFormerlySerializedAs(FieldDeclarationSyntax field, string oldName) => field.AttributeLists.SelectMany(x => x.Attributes).Any(attribute =>
            (attribute.Name.ToString().EndsWith("FormerlySerializedAs", StringComparison.Ordinal) ||
             attribute.Name.ToString().EndsWith("FormerlySerializedAsAttribute", StringComparison.Ordinal)) &&
            attribute.ArgumentList?.Arguments.FirstOrDefault()?.Expression is LiteralExpressionSyntax literal &&
            literal.IsKind(SyntaxKind.StringLiteralExpression) && literal.Token.ValueText == oldName);
        public override SyntaxNode VisitFieldDeclaration(FieldDeclarationSyntax node)
        {
            bool selected = rename.kind == "serialized_field" && node.Declaration.Variables.Any(v => Same(model.GetDeclaredSymbol(v), key));
            if (selected && node.Declaration.Variables.Count != 1)
            {
                Unsupported.Add(new { code = "MULTI_VARIABLE_FIELD_UNSUPPORTED", path = node.SyntaxTree.FilePath, span = node.SpanStart });
                return base.VisitFieldDeclaration(node);
            }
            var visited = (FieldDeclarationSyntax)base.VisitFieldDeclaration(node);
            if (!selected || HasFormerlySerializedAs(node, target.Name)) return visited;
            var attribute = ParseAttribute("[global::UnityEngine.Serialization.FormerlySerializedAsAttribute(" + JsonSerializer.Serialize(target.Name) + ")] ");
            return visited.AddAttributeLists(attribute.WithTrailingTrivia(SyntaxFactory.ElasticCarriageReturnLineFeed));
        }
        public override SyntaxNode VisitVariableDeclarator(VariableDeclaratorSyntax node)
        {
            if (rename.kind == "serialized_field" && Same(model.GetDeclaredSymbol(node), key))
            { DeclarationCount++; return node.WithIdentifier(DeclarationToken(node.Identifier)); }
            return base.VisitVariableDeclarator(node);
        }
    }
}
