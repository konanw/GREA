// Rename source-engine lifecycle hooks on MonoBehaviour components to the Unity messages that replace them.
// Input JSON: assemblies (name, files, references, projects, defines, unsafeCode, langVersion), frameworkReferences,
// include (path prefixes whose declarations may change), map (source name -> Unity name), frame (names whose one
// numeric parameter becomes UnityEngine.Time.deltaTime). Output JSON: groups, edits (UTF-16 offsets), callSites, staticForms.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static class GreaRewriteLifecycle
{
    sealed class Member { public IMethodSymbol Symbol; public MethodDeclarationSyntax Syntax; public SemanticModel Model; }
    sealed class Group { public string Key; public string Source; public string Target; public List<Member> Members = new(); public string Status = "ok"; public List<string> Reasons = new(); public bool DropsParameter; }

    static readonly Dictionary<SyntaxTree, SemanticModel> models = new();
    static readonly List<CSharpCompilation> compilations = new();

    static int Main(string[] args)
    {
        var input = JsonNode.Parse(File.ReadAllText(args[0]))!;
        var map = input["map"]!.AsObject().ToDictionary(p => p.Key, p => (string)p.Value!);
        var frame = new HashSet<string>(input["frame"]!.AsArray().Select(x => (string)x!));
        var include = input["include"]!.AsArray().Select(x => (string)x!).ToList();
        var framework = input["frameworkReferences"]!.AsArray().Select(x => (MetadataReference)MetadataReference.CreateFromFile((string)x!)).ToList();
        Compile(input["assemblies"]!.AsArray(), framework);
        bool Included(string path) => include.Any(p => path.Replace(Path.DirectorySeparatorChar, '/').StartsWith(p, StringComparison.Ordinal));

        // Candidate declarations: instance methods with a mapped name on MonoBehaviour-derived classes.
        var groups = new Dictionary<string, Group>();
        var staticForms = new JsonArray();
        foreach (var (tree, model) in models)
            foreach (var syntax in tree.GetRoot().DescendantNodes().OfType<MethodDeclarationSyntax>())
            {
                if (!map.ContainsKey(syntax.Identifier.ValueText)) continue;
                var symbol = model.GetDeclaredSymbol(syntax);
                if (symbol == null || !IsBehaviour(symbol.ContainingType)) continue;
                if (symbol.IsStatic)
                {
                    staticForms.Add(new JsonObject { ["type"] = symbol.ContainingType.ToDisplayString(), ["name"] = symbol.Name, ["path"] = tree.FilePath, ["line"] = Line(syntax) });
                    continue;
                }
                var key = Key(Root(symbol));
                if (!groups.TryGetValue(key, out var group))
                    groups[key] = group = new Group { Key = key, Source = symbol.Name, Target = map[symbol.Name] };
                group.Members.Add(new Member { Symbol = symbol, Syntax = syntax, Model = model });
            }

        var behaviourTypes = AllTypes().Where(IsBehaviour).ToList();
        foreach (var group in groups.Values)
        {
            var root = Root(group.Members[0].Symbol);
            if (root.DeclaringSyntaxReferences.Length == 0 || !IsBehaviour(root.ContainingType)) group.Reasons.Add("root-outside-source: " + root.ToDisplayString());
            foreach (var m in group.Members)
            {
                var s = m.Symbol;
                if (!Included(m.Syntax.SyntaxTree.FilePath)) group.Reasons.Add("outside-scope: " + m.Syntax.SyntaxTree.FilePath);
                if (s.IsGenericMethod) group.Reasons.Add("generic: " + s.ToDisplayString());
                bool enumerator = group.Target == "Start" && s.ReturnType.ToDisplayString() == "System.Collections.IEnumerator";
                if (!s.ReturnsVoid && !enumerator) group.Reasons.Add("returns-value: " + s.ReturnType.ToDisplayString() + " " + s.ToDisplayString());
                if (s.Parameters.Length == 1 && frame.Contains(group.Source) && IsFloating(s.Parameters[0].Type) && s.Parameters[0].RefKind == RefKind.None)
                    group.DropsParameter = true;
                else if (s.Parameters.Length != 0) group.Reasons.Add("parameters: " + s.ToDisplayString());
                // A member that already has the Unity name, on this type, a base or a derived type.
                foreach (var t in Chain(s.ContainingType).Concat(behaviourTypes.Where(d => Chain(d).Any(b => Key(b) == Key(s.ContainingType)))))
                    foreach (var other in t.GetMembers(group.Target))
                        if (other.DeclaringSyntaxReferences.Length > 0 || !IsUnityBase(t))
                            group.Reasons.Add("conflict: " + other.ToDisplayString() + " at " + Where(other));
            }
            if (group.Members.Select(m => m.Symbol.Parameters.Length).Distinct().Count() > 1) group.Reasons.Add("parameters-differ");
            group.Reasons = group.Reasons.Distinct().ToList();
            if (group.Reasons.Count > 0) group.Status = "skipped";
        }

        // Two groups that would give one type two methods of the same Unity name (e.g. update() and update(double)).
        foreach (var clash in groups.Values.Where(g => g.Status == "ok")
                     .SelectMany(g => g.Members.Select(m => (g, type: Key(m.Symbol.ContainingType))))
                     .GroupBy(x => (x.type, x.g.Target)).Where(x => x.Select(y => y.g).Distinct().Count() > 1))
            foreach (var g in clash.Select(x => x.g).Distinct())
            {
                g.Status = "skipped";
                g.Reasons.Add("overload-collision: " + clash.Key.type + " " + clash.Key.Target);
            }
        var accepted = groups.Values.Where(g => g.Status == "ok").ToDictionary(g => g.Key);
        var edits = new JsonArray();
        var callSites = new JsonArray();
        void Edit(SyntaxTree tree, int start, int length, string text) =>
            edits.Add(new JsonObject { ["path"] = tree.FilePath, ["start"] = start, ["length"] = length, ["text"] = text });

        foreach (var group in accepted.Values)
            foreach (var m in group.Members)
            {
                var tree = m.Syntax.SyntaxTree;
                Edit(tree, m.Syntax.Identifier.SpanStart, m.Syntax.Identifier.Span.Length, group.Target);
                if (!group.DropsParameter) continue;
                var parameter = m.Symbol.Parameters[0];
                Edit(tree, m.Syntax.ParameterList.SpanStart, m.Syntax.ParameterList.Span.Length, "()");
                var used = m.Syntax.DescendantNodes().OfType<IdentifierNameSyntax>()
                    .Any(id => id.Identifier.ValueText == parameter.Name && SymbolEqualityComparer.Default.Equals(m.Model.GetSymbolInfo(id).Symbol, parameter));
                if (!used) continue;
                var declaration = $"{m.Syntax.ParameterList.Parameters[0].Type} {parameter.Name} = UnityEngine.Time.deltaTime;";
                if (m.Syntax.Body != null)
                {
                    var first = m.Syntax.Body.Statements.FirstOrDefault();
                    string indent = first != null ? Indent(first) : Indent(m.Syntax) + "    ";
                    Edit(tree, m.Syntax.Body.OpenBraceToken.Span.End, 0, "\n" + indent + declaration);
                }
                else if (m.Syntax.ExpressionBody != null)
                {
                    // Arrow and semicolon only, so renamed references inside the expression keep their own edits.
                    var arrow = m.Syntax.ExpressionBody.ArrowToken.Span;
                    Edit(tree, arrow.Start, arrow.Length, "{ " + declaration);
                    Edit(tree, m.Syntax.SemicolonToken.SpanStart, m.Syntax.SemicolonToken.Span.Length, "; }");
                }
            }

        // References anywhere in the project.
        foreach (var (tree, model) in models)
            foreach (var name in tree.GetRoot().DescendantNodes().OfType<SimpleNameSyntax>())
            {
                if (!map.ContainsKey(name.Identifier.ValueText)) continue;
                var info = model.GetSymbolInfo(name);
                var method = (info.Symbol ?? (info.CandidateSymbols.Length == 1 ? info.CandidateSymbols[0] : null)) as IMethodSymbol;
                if (method == null || method.MethodKind != MethodKind.Ordinary) continue;
                if (!accepted.TryGetValue(Key(Root(method.OriginalDefinition)), out var group)) continue;
                Edit(tree, name.Identifier.SpanStart, name.Identifier.Span.Length, group.Target);
                if (!group.DropsParameter) continue;
                SyntaxNode callee = name.Parent is MemberAccessExpressionSyntax ma && ma.Name == name ? ma
                    : name.Parent is MemberBindingExpressionSyntax mb ? mb : name;
                if (callee.Parent is InvocationExpressionSyntax invocation && invocation.Expression == callee)
                {
                    if (invocation.ArgumentList.Arguments.Count > 0)
                    {
                        Edit(tree, invocation.ArgumentList.SpanStart, invocation.ArgumentList.Span.Length, "()");
                        callSites.Add(new JsonObject { ["path"] = tree.FilePath, ["line"] = Line(invocation), ["kind"] = "argument-dropped",
                                                       ["text"] = invocation.ToString(), ["method"] = group.Target });
                    }
                }
                else
                    callSites.Add(new JsonObject { ["path"] = tree.FilePath, ["line"] = Line(name), ["kind"] = "method-group",
                                                   ["text"] = name.Parent?.ToString(), ["method"] = group.Target });
            }

        var outGroups = new JsonArray();
        foreach (var g in groups.Values.OrderBy(g => g.Key))
            outGroups.Add(new JsonObject
            {
                ["key"] = g.Key, ["source"] = g.Source, ["target"] = g.Target, ["status"] = g.Status, ["dropsParameter"] = g.DropsParameter,
                ["reasons"] = new JsonArray(g.Reasons.Select(r => (JsonNode)r).ToArray()),
                ["members"] = new JsonArray(g.Members.Select(m => (JsonNode)new JsonObject
                {
                    ["type"] = m.Symbol.ContainingType.ToDisplayString(), ["path"] = m.Syntax.SyntaxTree.FilePath, ["line"] = Line(m.Syntax)
                }).ToArray())
            });
        var diagnostics = new JsonObject();
        foreach (var c in compilations)
        {
            var errors = c.GetDiagnostics().Count(d => d.Severity == DiagnosticSeverity.Error);
            if (errors > 0) diagnostics[c.AssemblyName] = errors;
        }
        var result = new JsonObject { ["groups"] = outGroups, ["edits"] = edits, ["callSites"] = callSites, ["staticForms"] = staticForms, ["compileErrors"] = diagnostics };
        File.WriteAllText(args[1], result.ToJsonString());
        return 0;
    }

    static void Compile(JsonArray assemblies, List<MetadataReference> framework)
    {
        var pending = assemblies.Select(a => a!.AsObject()).ToList();
        var built = new Dictionary<string, CSharpCompilation>();
        while (pending.Count > 0)
        {
            var ready = pending.FirstOrDefault(a => a["projects"]!.AsArray().All(p => built.ContainsKey((string)p!)))
                        ?? throw new InvalidOperationException("Cyclic project references");
            pending.Remove(ready);
            var name = (string)ready["name"]!;
            var defines = ready["defines"]!.AsArray().Select(x => (string)x!).ToArray();
            var version = LanguageVersionFacts.TryParse((string)ready["langVersion"] ?? "9.0", out var v) ? v : LanguageVersion.CSharp9;
            var options = new CSharpParseOptions(version, preprocessorSymbols: defines);
            var trees = ready["files"]!.AsArray().Select(f => (string)f!)
                .Select(path => CSharpSyntaxTree.ParseText(File.ReadAllText(path), options, path)).ToList();
            var references = new List<MetadataReference>(framework);
            references.AddRange(ready["references"]!.AsArray().Select(r => MetadataReference.CreateFromFile((string)r!)));
            references.AddRange(ready["projects"]!.AsArray().Select(p => built[(string)p!].ToMetadataReference()));
            var compilation = CSharpCompilation.Create(name, trees, references,
                new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: (bool?)ready["unsafeCode"] ?? false));
            built[name] = compilation;
            compilations.Add(compilation);
            foreach (var tree in trees) models[tree] = compilation.GetSemanticModel(tree);
        }
    }

    static IEnumerable<INamedTypeSymbol> AllTypes()
    {
        foreach (var c in compilations)
        {
            var stack = new Stack<INamespaceOrTypeSymbol>();
            stack.Push(c.Assembly.GlobalNamespace);
            while (stack.Count > 0)
            {
                var item = stack.Pop();
                foreach (var member in item.GetMembers())
                    if (member is INamespaceOrTypeSymbol nested) stack.Push(nested);
                if (item is INamedTypeSymbol type) yield return type;
            }
        }
    }

    static IMethodSymbol Root(IMethodSymbol m) { while (m.OverriddenMethod != null) m = m.OverriddenMethod; return m.OriginalDefinition; }
    static string Key(ISymbol s) => s.ContainingAssembly?.Name + "|" + (s.OriginalDefinition.GetDocumentationCommentId() ?? s.ToDisplayString());
    static IEnumerable<INamedTypeSymbol> Chain(INamedTypeSymbol t) { for (var b = t; b != null; b = b.BaseType) yield return b; }
    static bool IsBehaviour(INamedTypeSymbol t) => Chain(t).Any(b => b.ToDisplayString() == "UnityEngine.MonoBehaviour");
    static bool IsUnityBase(INamedTypeSymbol t) => t.ContainingNamespace?.ToDisplayString().StartsWith("UnityEngine") == true;
    static bool IsFloating(ITypeSymbol t) => t.SpecialType is SpecialType.System_Double or SpecialType.System_Single;
    static int Line(SyntaxNode n) => n.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
    static string Where(ISymbol s)
    {
        var location = s.Locations.FirstOrDefault(l => l.IsInSource);
        return location == null ? s.ContainingAssembly?.Name ?? "?" : location.SourceTree!.FilePath + ":" + (location.GetLineSpan().StartLinePosition.Line + 1);
    }
    static string Indent(SyntaxNode node)
    {
        var trivia = node.GetLeadingTrivia().LastOrDefault(t => t.IsKind(SyntaxKind.WhitespaceTrivia));
        return trivia.ToString();
    }
}
