// Use local Roslyn without Unity, analyzers, or source generators. Stage source only after both emits.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;
using Microsoft.CodeAnalysis.Text;

static partial class GreaRewriteDelift
{
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
    static readonly UTF8Encoding Utf8Bom = new UTF8Encoding(true, true);
    static readonly Regex Temporary = new Regex(@"^grea(?:StateValue|Alias|Phi|Local|Var|Object)[0-9]+(?:_[0-9]+)*$",
        RegexOptions.CultureInvariant);
    static readonly Regex StateValue = new Regex(@"\bgreaStateValue[0-9]+\b", RegexOptions.CultureInvariant);
    static readonly JsonSerializerOptions Json = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
    static readonly string[] CountKeys = { "linesBefore", "linesAfter", "stateValuesBefore", "stateValuesAfter",
        "temporaries", "verbatimIdentifiers", "while", "do", "for", "if", "ifElse", "switch" };

    sealed record SourceSpec(string Path, string Logical);
    sealed record AssemblySpec(string Name, SourceSpec[] Files, string[] Projects, string[] References, string[] Defines,
        string LanguageVersion, string Nullable, bool AllowUnsafe, bool CheckOverflow, bool Optimize);
    sealed record Request(AssemblySpec[] Assemblies, string Staged, string Work, string[] FrameworkReferences,
        string[] TidyRules, JsonElement ComplexityLimits, WindowType[] WindowTypes, bool InferPaths);
    sealed record WindowType(string SourceFile, string OldName, string NewName);
    static partial void PlanWindowTypes(Request request, string resultPath);
    sealed record DiagnosticRow(string Path, int Line, int Column, string Id, string Message);
    sealed record MethodRow(string Name, int Line, int LinesRemoved, Dictionary<string, int> Rules);
    sealed record FileRow(string Path, bool Changed, string BeforeSha256, string AfterSha256, Dictionary<string, int> Counts,
        Dictionary<string, int> Skipped, List<MethodRow> Methods,
        [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] object Complexity = null);
    sealed record AssemblyRow(string Name, int ExternalSourceFiles, string[] ProjectReferences, int MetadataReferences,
        bool CompiledBefore, bool CompiledAfter, DiagnosticRow[] DiagnosticsBefore, DiagnosticRow[] DiagnosticsAfter,
        int? NewErrors, Dictionary<string, int> Counts, Dictionary<string, int> Skipped, List<FileRow> Files);
    sealed record EmitResult(bool Success, DiagnosticRow[] Errors, MetadataReference Reference);

    sealed record NameRow(string Assembly, string Path, string Kind, string OldName, string NewName);
    sealed record SampleRow(string Assembly, string Path, string Name, int Line, string Before, string After,
        string[] Rules);
    sealed class TidyEvidence
    {
        const int SampleLimit = 20;
        readonly SortedDictionary<string, List<SampleRow>> samplesByRule = new(StringComparer.Ordinal);
        public List<NameRow> Names { get; } = new();

        public SampleRow[] Samples => Enumerable.Range(0, SampleLimit)
            .SelectMany(index => samplesByRule.Values.Where(rows => index < rows.Count).Select(rows => rows[index]))
            .DistinctBy(row => (row.Assembly, row.Path, row.Line)).Take(SampleLimit).ToArray();

        public void Sample(string assembly, string path, string name, int line, SourceText before, SourceText after, string[] rules)
        {
            SampleRow row = null;
            foreach (var rule in rules)
            {
                if (!samplesByRule.TryGetValue(rule, out var samples))
                    samplesByRule[rule] = samples = new();
                if (samples.Count == SampleLimit || samples.Count(item => item.Assembly == assembly && item.Path == path) >= 2)
                    continue;
                row ??= new SampleRow(assembly, path, name, line, before.ToString(), after.ToString(), rules);
                samples.Add(row);
            }
        }
    }
    static partial void PlanTidy(CSharpCompilation compilation, (SourceSpec Spec, SyntaxTree Tree)[] inputs,
        string[] rules, JsonElement complexityLimits, TidyEvidence evidence,
        Dictionary<SyntaxTree, (SyntaxTree Tree, FileRow Row)> edits);

    static partial void RunLayerMove(string[] args, ref bool handled);

    static partial void RunPrune(string[] args, ref bool handled);

    static int Main(string[] args)
    {
        var handled = false;
        RunLayerMove(args, ref handled);
        RunPrune(args, ref handled);
        if (handled)
            return 0;
        var request = JsonSerializer.Deserialize<Request>(File.ReadAllText(args[0]), Json);
        if (request.WindowTypes != null)
        {
            PlanWindowTypes(request, args[1]);
            return File.Exists(args[1]) ? 0 : 1;
        }
        bool tidy = request.TidyRules != null;
        var evidence = tidy ? new TidyEvidence() : null;
        var metadata = new Dictionary<string, MetadataReference>(StringComparer.Ordinal);
        MetadataReference Reference(string path)
        {
            if (!metadata.TryGetValue(path, out var entry))
                metadata[path] = entry = MetadataReference.CreateFromFile(path);
            return entry;
        }
        var before = new Dictionary<string, EmitResult>(StringComparer.Ordinal);
        var after = new Dictionary<string, EmitResult>(StringComparer.Ordinal);
        var assemblies = new List<AssemblyRow>();
        var emits = Path.Combine(request.Work, "assemblies");
        Directory.CreateDirectory(emits);

        foreach (var spec in request.Assemblies)
        {
            Console.Error.WriteLine($"{(tidy ? "Tidying" : "De-lifting")} {spec.Name} ({spec.Files.Length} compile inputs)");
            var (parse, options) = CompilerOptions(spec);
            var inputs = spec.Files.Select(s => (Spec: s, Tree: Load(s, parse))).ToArray();
            var refs = request.FrameworkReferences.Concat(spec.References).Distinct(StringComparer.Ordinal)
                .Select(Reference).ToArray();
            var baseline = CSharpCompilation.Create(spec.Name, inputs.Select(s => s.Tree),
                refs.Concat(spec.Projects.Select(n => before[n].Reference).OfType<MetadataReference>()), options);
            EmitResult original = before[spec.Name] = Emit(baseline, emits, assemblies.Count, "before", spec.Projects, before);
            var gapAliases = tidy ? null : inputs.SelectMany(file => GapAliases(file.Tree.GetRoot())).ToHashSet(StringComparer.Ordinal);
            var tidyEdits = new Dictionary<SyntaxTree, (SyntaxTree Tree, FileRow Row)>();
            if (tidy && spec.Projects.All(n => before[n].Success))
                PlanTidy(baseline, inputs, request.TidyRules, request.ComplexityLimits, evidence, tidyEdits);
            var rows = new List<FileRow>();
            var trees = new List<SyntaxTree>();
            foreach (var (source, tree) in inputs)
            {
                if (source.Logical == null)
                {
                    trees.Add(tree);
                    continue;
                }
                if (!original.Success && !tidy || tidy && !tidyEdits.ContainsKey(tree))
                {
                    rows.Add(Unchanged(tree, "baseline_compile_failed"));
                    trees.Add(tree);
                    continue;
                }
                var (rewritten, row) = tidy ? tidyEdits[tree] : RewriteFile(baseline, tree, gapAliases);
                rows.Add(row);
                trees.Add(rewritten);
                if (row.Changed)
                {
                    var staged = Path.Combine(request.Staged, source.Logical);
                    Directory.CreateDirectory(Path.GetDirectoryName(staged));
                    File.WriteAllText(staged, rewritten.GetText().ToString(), rewritten.Encoding);
                }
            }

            var dependenciesChanged = spec.Projects.Any(n => !ReferenceEquals(before[n].Reference, after[n].Reference));
            EmitResult candidate = original;
            if ((original.Success || tidy) && (dependenciesChanged || rows.Any(f => f.Changed)))
            {
                var compilation = CSharpCompilation.Create(spec.Name, trees,
                    refs.Concat(spec.Projects.Select(n => after[n].Reference).OfType<MetadataReference>()), options);
                candidate = Emit(compilation, emits, assemblies.Count, "after", spec.Projects, after);
            }
            after[spec.Name] = candidate;
            var counts = tidy ? request.TidyRules.ToDictionary(key => key, _ => 0) : NewCounts();
            var skipped = new Dictionary<string, int>(StringComparer.Ordinal);
            foreach (var file in rows)
            {
                Accumulate(counts, file.Counts);
                Accumulate(skipped, file.Skipped);
            }
            assemblies.Add(new AssemblyRow(spec.Name, spec.Files.Length - rows.Count, spec.Projects, refs.Length,
                original.Success, candidate.Success, original.Errors, candidate.Errors,
                original.Success ? candidate.Errors.Length : tidy ? AddedErrors(original, candidate) : null, counts, skipped, rows));
        }
        using var output = File.Create(args[1]);
        if (tidy)
            JsonSerializer.Serialize(output, new { assemblies, tidy = evidence }, Json);
        else
            JsonSerializer.Serialize(output, new { assemblies }, Json);
        return 0;
    }

    static int AddedErrors(EmitResult before, EmitResult after)
    {
        // Source edits can relocate an existing error without introducing a new diagnostic.
        var remaining = before.Errors.GroupBy(d => (d.Path, d.Id, d.Message))
            .ToDictionary(group => group.Key, group => group.Count());
        int added = 0;
        foreach (var error in after.Errors)
        {
            var key = (error.Path, error.Id, error.Message);
            if (remaining.TryGetValue(key, out int count) && count > 0)
                remaining[key] = count - 1;
            else
                added++;
        }
        return added;
    }

    static (CSharpParseOptions Parse, CSharpCompilationOptions Options) CompilerOptions(AssemblySpec spec)
    {
        if (!LanguageVersionFacts.TryParse(spec.LanguageVersion, out var language))
            throw new InvalidDataException($"Unknown C# language version: {spec.LanguageVersion}");
        return (new CSharpParseOptions(language, preprocessorSymbols: spec.Defines),
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: spec.AllowUnsafe,
                checkOverflow: spec.CheckOverflow, nullableContextOptions: Enum.Parse<NullableContextOptions>(spec.Nullable, true),
                optimizationLevel: spec.Optimize ? OptimizationLevel.Release : OptimizationLevel.Debug,
                deterministic: true, concurrentBuild: true));
    }

    static SyntaxTree Load(SourceSpec file, CSharpParseOptions options)
    {
        var bytes = File.ReadAllBytes(file.Path);
        var hasBom = bytes.AsSpan().StartsWith(Utf8Bom.GetPreamble());
        var encoding = hasBom ? Utf8Bom : Utf8;
        return CSharpSyntaxTree.ParseText(SourceText.From(encoding.GetString(bytes, hasBom ? 3 : 0,
            bytes.Length - (hasBom ? 3 : 0)), encoding), options, file.Logical ?? file.Path);
    }

    static EmitResult Emit(CSharpCompilation compilation, string directory, int index, string pass,
        string[] dependencies, Dictionary<string, EmitResult> prior, Action<Diagnostic> unusedUsing = null)
    {
        var failed = dependencies.Where(n => !prior[n].Success)
            .Select(n => new DiagnosticRow("", 0, 0, "DEPENDENCY_FAILED", n)).ToArray();
        if (failed.Length > 0)
            return new EmitResult(false, failed, null);
        var path = Path.Combine(directory, $"{index}-{pass}.dll");
        var result = compilation.Emit(path);
        if (result.Success && unusedUsing != null)
            foreach (var diagnostic in result.Diagnostics)
                if (diagnostic.Id == "CS8019" && diagnostic.Location.IsInSource)
                    unusedUsing(diagnostic);
        var errors = result.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error)
            .Select(d =>
            {
                var span = d.Location.GetLineSpan();
                return new DiagnosticRow(span.Path ?? "", span.StartLinePosition.Line + 1,
                    span.StartLinePosition.Character + 1, d.Id, d.GetMessage(CultureInfo.InvariantCulture));
            }).OrderBy(d => d.Path, StringComparer.Ordinal).ThenBy(d => d.Line).ThenBy(d => d.Column)
            .ThenBy(d => d.Id, StringComparer.Ordinal).ThenBy(d => d.Message, StringComparer.Ordinal).ToArray();
        return new EmitResult(result.Success, errors, result.Success ? MetadataReference.CreateFromFile(path) : null);
    }

    static void Increment(Dictionary<string, int> counts, string key, int count = 1)
    {
        counts.TryGetValue(key, out var old);
        counts[key] = old + count;
    }

    static void Accumulate(Dictionary<string, int> result, Dictionary<string, int> other)
    {
        foreach (var entry in other)
            Increment(result, entry.Key, entry.Value);
    }

    static Dictionary<string, int> NewCounts() => CountKeys.ToDictionary(key => key, _ => 0, StringComparer.Ordinal);

    static int Lines(SourceText text) => text.Length == 0 ? 0
        : text.Lines.Count - (text.Lines[text.Lines.Count - 1].Start == text.Length ? 1 : 0);

    static void Measure(Dictionary<string, int> counts, SourceText before, SourceText after)
    {
        counts["linesBefore"] = Lines(before);
        counts["linesAfter"] = Lines(after);
        counts["stateValuesBefore"] = StateValue.Count(before.ToString());
        counts["stateValuesAfter"] = ReferenceEquals(before, after)
            ? counts["stateValuesBefore"] : StateValue.Count(after.ToString());
    }

    static FileRow Unchanged(SyntaxTree tree, string reason)
    {
        var counts = NewCounts();
        Measure(counts, tree.GetText(), tree.GetText());
        var hash = ContentHash(tree.GetText());
        return new FileRow(tree.FilePath, false, hash, hash, counts,
            new Dictionary<string, int> { [reason] = 1 }, new List<MethodRow>());
    }

    static IEnumerable<string> GapAliases(SyntaxNode root) => root
        .DescendantNodes(n => n is not MemberDeclarationSyntax || n is BaseNamespaceDeclarationSyntax)
        .OfType<UsingDirectiveSyntax>().Where(u => u.Alias != null && u.Name?.GetLastToken().ValueText == "GreaGap")
        .Select(u => u.Alias.Name.Identifier.ValueText);

    static (SyntaxTree, FileRow) RewriteFile(CSharpCompilation compilation, SyntaxTree tree, HashSet<string> aliases)
    {
        var root = tree.GetRoot();
        if (root.ContainsDirectives)
            return (tree, Unchanged(tree, "preprocessor_directive"));
        var text = tree.GetText();
        var model = compilation.GetSemanticModel(tree);
        var edits = new List<TextChange>();
        var methods = new List<MethodRow>();
        var counts = NewCounts();
        var skipped = new Dictionary<string, int>(StringComparer.Ordinal);
        foreach (var declaration in root.DescendantNodes(n => !(n is BaseMethodDeclarationSyntax
                     || n is BasePropertyDeclarationSyntax || n is FieldDeclarationSyntax || n is EventFieldDeclarationSyntax))
                 .OfType<BaseMethodDeclarationSyntax>().Where(n => n.Body != null))
        {
            var method = new MethodPlan(declaration, model, text, aliases, skipped);
            method.Build();
            if (method.Edits.Count == 0)
                continue;
            edits.AddRange(method.Edits);
            Accumulate(counts, method.Rules);
            var removed = method.Edits.Sum(e => Breaks(text.ToString(e.Span)) - Breaks(e.NewText));
            methods.Add(new MethodRow(declaration.Ancestors().OfType<TypeDeclarationSyntax>().FirstOrDefault()?.Identifier.ValueText
                + "." + MethodName(declaration), text.Lines.GetLineFromPosition(declaration.SpanStart).LineNumber + 1,
                removed, method.Rules));
        }

        if (edits.Count == 0)
        {
            Measure(counts, text, text);
            var unchanged = ContentHash(text);
            return (tree, new FileRow(tree.FilePath, false, unchanged, unchanged, counts, skipped, methods));
        }
        if (HasCallerSensitiveSite(root, model))
            return (tree, Unchanged(tree, "caller_source_information"));

        var candidate = text.WithChanges(edits.OrderBy(e => e.Span.Start));
        Measure(counts, text, candidate);
        return (tree.WithChangedText(candidate), new FileRow(tree.FilePath, true, ContentHash(text),
            ContentHash(candidate), counts, skipped, methods));
    }

    static string ContentHash(SourceText text)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        hash.AppendData(text.Encoding.GetPreamble());
        hash.AppendData(text.Encoding.GetBytes(text.ToString()));
        return Convert.ToHexString(hash.GetHashAndReset()).ToLowerInvariant();
    }

    static string MethodName(BaseMethodDeclarationSyntax method) => method switch
    {
        MethodDeclarationSyntax m => m.Identifier.ValueText,
        ConstructorDeclarationSyntax c => c.Identifier.ValueText,
        DestructorDeclarationSyntax d => "~" + d.Identifier.ValueText,
        OperatorDeclarationSyntax o => "operator " + o.OperatorToken.Text,
        ConversionOperatorDeclarationSyntax c => "operator " + c.Type.ToString(),
        _ => method.Kind().ToString()
    };

    static int Breaks(string text)
    {
        int breaks = 0;
        for (int index = 0; index < text.Length; index++)
        {
            char c = text[index];
            if (c == '\n' || c == '\u0085' || c == '\u2028' || c == '\u2029'
                || (c == '\r' && (index + 1 == text.Length || text[index + 1] != '\n')))
                breaks++;
        }
        return breaks;
    }

    static bool HasCallerSensitiveSite(SyntaxNode root, SemanticModel model)
    {
        // A deleted line can change an implicit argument even in an untouched declaration later in the file.
        bool Sensitive(ISymbol symbol)
        {
            var parameters = symbol is IMethodSymbol method ? method.Parameters
                : symbol is IPropertySymbol property ? property.Parameters : default;
            return !parameters.IsDefaultOrEmpty && parameters.Any(p => p.GetAttributes().Any(a =>
                a.AttributeClass is INamedTypeSymbol type
                && (type.Name == "CallerLineNumberAttribute" || type.Name == "CallerArgumentExpressionAttribute")
                && type.ContainingNamespace.ToDisplayString() == "System.Runtime.CompilerServices"));
        }

        bool SensitiveOperation(IOperation operation)
        {
            if (operation == null)
                return false;
            if (operation is IInvocationOperation call && Sensitive(call.TargetMethod)
                || operation is IObjectCreationOperation creation && Sensitive(creation.Constructor)
                || operation is IPropertyReferenceOperation access && Sensitive(access.Property))
                return true;
            return operation.ChildOperations.Any(SensitiveOperation);
        }

        foreach (var node in root.DescendantNodes())
        {
            switch (node)
            {
                case InvocationExpressionSyntax:
                case BaseObjectCreationExpressionSyntax:
                case ElementAccessExpressionSyntax:
                case ElementBindingExpressionSyntax:
                case ConstructorInitializerSyntax:
                case AttributeSyntax:
                    if (Sensitive(model.GetSymbolInfo(node).Symbol))
                        return true;
                    break;
                case ClassDeclarationSyntax:
                case RecordDeclarationSyntax:
                    if (model.GetDeclaredSymbol(node) is INamedTypeSymbol type
                        && type.BaseType is INamedTypeSymbol baseType && baseType.InstanceConstructors.Any(Sensitive))
                        return true;
                    break;
                case InitializerExpressionSyntax initializer when initializer.IsKind(SyntaxKind.CollectionInitializerExpression):
                    if (initializer.Expressions.Any(e => Sensitive(model.GetCollectionInitializerSymbolInfo(e).Symbol)))
                        return true;
                    break;
                case CommonForEachStatementSyntax loop:
                    var enumerator = model.GetForEachStatementInfo(loop);
                    if (Sensitive(enumerator.GetEnumeratorMethod) || Sensitive(enumerator.MoveNextMethod)
                        || Sensitive(enumerator.DisposeMethod) || Sensitive(enumerator.CurrentProperty))
                        return true;
                    break;
                case AwaitExpressionSyntax awaitExpression:
                    var awaiter = model.GetAwaitExpressionInfo(awaitExpression);
                    if (Sensitive(awaiter.GetAwaiterMethod) || Sensitive(awaiter.GetResultMethod)
                        || Sensitive(awaiter.IsCompletedProperty))
                        return true;
                    break;
                case InterpolatedStringExpressionSyntax interpolation:
                    if (model.GetOperation(interpolation) is IInterpolatedStringHandlerCreationOperation
                        || model.GetOperation(interpolation)?.Parent is IInterpolatedStringHandlerCreationOperation)
                        return true;
                    break;
                case CollectionExpressionSyntax:
                case ListPatternSyntax:
                    return true; // Compiler-lowered calls can bypass ordinary invocation syntax.
                case QueryExpressionSyntax:
                case PrimaryConstructorBaseTypeSyntax:
                case RecursivePatternSyntax:
                case ImplicitElementAccessSyntax:
                    if (SensitiveOperation(model.GetOperation(node)))
                        return true;
                    break;
            }
        }
        return false;
    }

    sealed class MethodPlan
    {
        readonly BaseMethodDeclarationSyntax declaration;
        readonly BlockSyntax body;
        readonly SemanticModel model;
        readonly SourceText text;
        readonly HashSet<string> gapAliases;
        readonly Dictionary<string, int> skipped;
        readonly List<TextChange> controlEdits = new List<TextChange>();
        readonly HashSet<int> handled = new HashSet<int>();
        readonly Dictionary<int, string> rejectedJumps = new Dictionary<int, string>();
        readonly List<TextSpan> controlRegions = new List<TextSpan>();
        readonly Dictionary<string, List<GotoStatementSyntax>> incoming = new Dictionary<string, List<GotoStatementSyntax>>();
        readonly HashSet<string> duplicateLabels = new HashSet<string>();
        sealed record TemporaryEdit(TextSpan Definition, ExpressionSyntax Value, IdentifierNameSyntax Use);
        readonly List<TemporaryEdit> candidates = new List<TemporaryEdit>();

        public List<TextChange> Edits { get; } = new List<TextChange>();
        public Dictionary<string, int> Rules { get; } = new Dictionary<string, int>(StringComparer.Ordinal);

        public MethodPlan(BaseMethodDeclarationSyntax declaration, SemanticModel model, SourceText text, HashSet<string> aliases,
            Dictionary<string, int> skipped)
        {
            this.declaration = declaration;
            body = declaration.Body;
            this.model = model;
            this.text = text;
            gapAliases = aliases;
            this.skipped = skipped;
        }

        static bool Traverse(SyntaxNode node) => node is not LocalFunctionStatementSyntax and not AnonymousFunctionExpressionSyntax
            and not AttributeListSyntax;

        public void Build()
        {
            var uses = new Dictionary<string, (int Count, SyntaxToken Last)>(StringComparer.Ordinal);
            var escapes = new List<SyntaxToken>();
            bool protectedType = declaration.Ancestors().OfType<TypeDeclarationSyntax>()
                .Any(t => t.Identifier.ValueText is "GreaGap" or "GreaGapException");
            if (protectedType)
            {
                Skip("recovery_gap");
                return;
            }
            foreach (var token in body.DescendantTokens())
            {
                if (token.IsKind(SyntaxKind.StringLiteralToken)
                    && token.ValueText.StartsWith("GREA unrecovered source method ", StringComparison.Ordinal))
                {
                    Skip("placeholder_method");
                    return;
                }
                if (!token.IsKind(SyntaxKind.IdentifierToken))
                    continue;
                string name = token.ValueText;
                if (name is "GreaGap" or "Unrecovered" || gapAliases.Contains(name))
                {
                    Skip("recovery_gap");
                    return;
                }
                if (name.StartsWith("grea", StringComparison.Ordinal) && Temporary.IsMatch(name))
                {
                    uses.TryGetValue(name, out var used);
                    uses[name] = (used.Count + 1, token);
                }
                if (token.Text[0] == '@')
                {
                    if (SafeVerb(token) && token.Parent != null && !token.Parent.AncestorsAndSelf().Any(n => !Traverse(n)))
                        escapes.Add(token);
                    else
                        Skip("verbatim_required_or_protected");
                }
            }
            if (uses.Count == 0 && escapes.Count == 0 && !body.DescendantNodes(Traverse).Any(n => n is GotoStatementSyntax))
                return;

            var nodes = body.DescendantNodesAndSelf(Traverse).ToArray();
            var labels = new HashSet<string>(StringComparer.Ordinal);
            var jumps = new List<GotoStatementSyntax>();
            foreach (var node in nodes)
            {
                if (node is LabeledStatementSyntax label && !labels.Add(label.Identifier.ValueText))
                    duplicateLabels.Add(label.Identifier.ValueText);
                if (node is not GotoStatementSyntax jump)
                    continue;
                jumps.Add(jump);
                if (jump.Expression is IdentifierNameSyntax target && jump.IsKind(SyntaxKind.GotoStatement))
                {
                    if (!incoming.TryGetValue(target.Identifier.ValueText, out var targeting))
                        incoming[target.Identifier.ValueText] = targeting = new List<GotoStatementSyntax>();
                    targeting.Add(jump);
                }
            }

            var lists = nodes.Where(n => n is BlockSyntax or SwitchSectionSyntax)
                .Select(n => n is BlockSyntax b ? b.Statements : ((SwitchSectionSyntax)n).Statements).ToArray();
            if (incoming.Count > 0)
            {
                foreach (var list in lists)
                    RestoreFlow(list);
            }
            foreach (var jump in jumps.Where(j => !handled.Contains(j.SpanStart)))
                Skip(rejectedJumps.GetValueOrDefault(jump.SpanStart, "unrecognized_goto"));

            foreach (var list in lists)
                FindTemporaries(list, uses);

            int previousUseEnd = -1;
            int innerEscapeIndex = 0;
            foreach (var (definition, value, use) in candidates.OrderBy(c => c.Definition.Start))
            {
                var removal = WholeLineIfBlank(definition);
                if (removal.Start < previousUseEnd || controlEdits.Any(e => e.Span.OverlapsWith(removal)
                    || e.Span.OverlapsWith(use.Span)))
                {
                    Skip("overlapping_edit");
                    continue;
                }
                var fragment = text.ToString(value.Span);
                while (innerEscapeIndex < escapes.Count && escapes[innerEscapeIndex].SpanStart < value.SpanStart)
                    innerEscapeIndex++;
                int firstEscape = innerEscapeIndex;
                while (innerEscapeIndex < escapes.Count && escapes[innerEscapeIndex].Span.End <= value.Span.End)
                    innerEscapeIndex++;
                if (innerEscapeIndex > firstEscape)
                {
                    var cleaned = new StringBuilder(fragment);
                    for (int ix = innerEscapeIndex - 1; ix >= firstEscape; ix--)
                    {
                        var token = escapes[ix];
                        int offset = token.SpanStart - value.SpanStart;
                        cleaned.Remove(offset, 1).Insert(offset, VerbatimReplacement(token));
                    }
                    fragment = cleaned.ToString();
                    Increment(Rules, "verbatimIdentifiers", innerEscapeIndex - firstEscape);
                }
                Edits.Add(new TextChange(removal, ""));
                Edits.Add(new TextChange(use.Span, "(" + fragment + ")"));
                previousUseEnd = use.Span.End;
                Increment(Rules, "temporaries");
            }

            Edits.AddRange(controlEdits);
            var replaced = Edits.OrderBy(e => e.Span.Start).ToArray();
            int editIndex = 0;
            foreach (var escape in escapes)
            {
                while (editIndex < replaced.Length && replaced[editIndex].Span.End <= escape.SpanStart)
                    editIndex++;
                if (editIndex < replaced.Length && replaced[editIndex].Span.OverlapsWith(escape.Span))
                    continue;
                Edits.Add(new TextChange(new TextSpan(escape.SpanStart, 1), VerbatimReplacement(escape)));
                Increment(Rules, "verbatimIdentifiers");
            }
        }

        static bool SafeVerb(SyntaxToken token)
        {
            string name = token.ValueText;
            return name != "_" && name != "field" && token.Text == "@" + name
                && SyntaxFacts.GetKeywordKind(name) == SyntaxKind.None
                && SyntaxFacts.GetContextualKeywordKind(name) == SyntaxKind.None;
        }

        string VerbatimReplacement(SyntaxToken token)
        {
            if (token.SpanStart == 0)
                return "";
            char previous = text[token.SpanStart - 1];
            // Keep a separator in legal compact forms such as `return@value` and `new@Type()`.
            return SyntaxFacts.IsIdentifierPartCharacter(previous) || char.IsSurrogate(previous) ? " " : "";
        }

        void Skip(string reason) => Increment(skipped, reason);

        TextSpan WholeLineIfBlank(TextSpan span)
        {
            var first = text.Lines.GetLineFromPosition(span.Start);
            var last = text.Lines.GetLineFromPosition(span.End);
            if (string.IsNullOrWhiteSpace(text.ToString(TextSpan.FromBounds(first.Start, span.Start)))
                && string.IsNullOrWhiteSpace(text.ToString(TextSpan.FromBounds(span.End, last.End))))
                return TextSpan.FromBounds(first.Start, last.EndIncludingLineBreak);
            return span;
        }

        bool Plain(TextSpan span)
        {
            var raw = text.ToString(span);
            return !raw.Contains("//", StringComparison.Ordinal) && !raw.Contains("/*", StringComparison.Ordinal);
        }

        void FindTemporaries(SyntaxList<StatementSyntax> list, Dictionary<string, (int Count, SyntaxToken Last)> uses)
        {
            for (int index = 0; index < list.Count; index++)
            {
                if (list[index] is not LocalDeclarationStatementSyntax local)
                    continue;
                var variables = local.Declaration.Variables;
                if (!variables.Any(v => uses.ContainsKey(v.Identifier.ValueText)))
                    continue;
                if (variables.Count != 1 || local.Modifiers.Count != 0 || local.UsingKeyword.RawKind != 0
                    || local.Declaration.Type is RefTypeSyntax)
                {
                    Skip("unsupported_declaration");
                    continue;
                }

                var variable = variables[0];
                var usage = uses[variable.Identifier.ValueText];
                var definition = local.Span;
                var value = variable.Initializer?.Value;
                int next = index + 1;
                IdentifierNameSyntax write = null;
                if (value == null)
                {
                    if (next >= list.Count || list[next] is not ExpressionStatementSyntax store
                        || store.Expression is not AssignmentExpressionSyntax assignment
                        || !assignment.IsKind(SyntaxKind.SimpleAssignmentExpression)
                        || assignment.Left is not IdentifierNameSyntax target
                        || target.Identifier.ValueText != variable.Identifier.ValueText)
                    {
                        Skip("unsupported_declaration");
                        continue;
                    }
                    value = assignment.Right;
                    write = target;
                    definition = TextSpan.FromBounds(local.SpanStart, store.Span.End);
                    next++;
                }
                // A census of the entire body makes extra writes, shadows and captures conservative vetoes.
                if (usage.Count != (write == null ? 2 : 3) || usage.Last.Parent is not IdentifierNameSyntax use)
                {
                    Skip("not_single_use");
                    continue;
                }
                if (next == list.Count || !list[next].Span.Contains(use.Span))
                {
                    Skip("non_adjacent_use");
                    continue;
                }
                if (!Plain(definition))
                {
                    Skip("comment_in_edit");
                    continue;
                }
                if (!IntrinsicValue(value) || value.DescendantNodesAndSelf().Any(n => n is VariableDesignationSyntax))
                {
                    Skip("unsupported_initializer");
                    continue;
                }
                var info = model.GetTypeInfo(value);
                if (info.Type == null || info.Type.TypeKind is TypeKind.Error or TypeKind.Dynamic or TypeKind.Pointer
                    or TypeKind.FunctionPointer || info.Type.IsRefLikeType || info.Type is ITypeParameterSymbol
                    || info.Type.SpecialType is SpecialType.System_Single or SpecialType.System_Double
                    || !model.GetConversion(value).IsIdentity || model.GetConstantValue(value).HasValue)
                {
                    Skip("type_or_conversion");
                    continue;
                }
                if (!FirstValueUse(use, list[next], info.Type, value))
                {
                    Skip("evaluation_order_or_storage");
                    continue;
                }
                if (model.GetSymbolInfo(use).Symbol is not ILocalSymbol bound
                    || bound.DeclaringSyntaxReferences.Length != 1
                    || bound.DeclaringSyntaxReferences[0].Span != variable.Span
                    || (write != null && !SymbolEqualityComparer.Default.Equals(bound, model.GetSymbolInfo(write).Symbol))
                    || !SameLocalType(bound.Type, info.Type, local.Declaration.Type.IsVar))
                {
                    Skip("binding_or_local_type");
                    continue;
                }
                candidates.Add(new TemporaryEdit(definition, value, use));
            }
        }

        static bool SameLocalType(ITypeSymbol local, ITypeSymbol value, bool implicitType) =>
            local.TypeKind == value.TypeKind && SymbolEqualityComparer.Default.Equals(local, value)
                && (implicitType || local.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat)
                    == value.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat));

        static bool IntrinsicValue(ExpressionSyntax value)
        {
            if (value is ParenthesizedExpressionSyntax parent)
                return IntrinsicValue(parent.Expression);
            if (value is CheckedExpressionSyntax scope)
                return IntrinsicValue(scope.Expression);
            // Each form is typed by its own syntax, independent of the original local's target type.
            // Conditional/switch/tuple expressions, target-typed new and interpolated handlers are excluded.
            return value is IdentifierNameSyntax or MemberAccessExpressionSyntax or InvocationExpressionSyntax
                or ElementAccessExpressionSyntax or CastExpressionSyntax or ObjectCreationExpressionSyntax
                or ArrayCreationExpressionSyntax or ImplicitArrayCreationExpressionSyntax or ThisExpressionSyntax
                or BinaryExpressionSyntax or PrefixUnaryExpressionSyntax;
        }

        bool PlainValueRead(ExpressionSyntax node)
        {
            while (node is ParenthesizedExpressionSyntax parent)
                node = parent.Expression;
            return node is IdentifierNameSyntax && model.GetSymbolInfo(node).Symbol switch
            {
                ILocalSymbol local => local.RefKind == RefKind.None,
                IParameterSymbol parameter => parameter.RefKind == RefKind.None,
                _ => false
            };
        }

        bool FirstValueUse(IdentifierNameSyntax use, StatementSyntax next, ITypeSymbol type, ExpressionSyntax value)
        {
            SyntaxNode current = use;
            while (current.Parent != null)
            {
                switch (current.Parent)
                {
                    case ParenthesizedExpressionSyntax:
                    case CastExpressionSyntax cast when cast.Expression == current:
                        break;
                    case CheckedExpressionSyntax when PlainValueRead(value):
                        break;
                    case MemberAccessExpressionSyntax member when member.Expression == current && type.IsReferenceType:
                    case ElementAccessExpressionSyntax element when element.Expression == current && type is IArrayTypeSymbol:
                    case ConditionalAccessExpressionSyntax access when access.Expression == current && type.IsReferenceType:
                        break;
                    case PrefixUnaryExpressionSyntax unary when unary.IsKind(SyntaxKind.LogicalNotExpression)
                        || unary.IsKind(SyntaxKind.BitwiseNotExpression) || unary.IsKind(SyntaxKind.UnaryPlusExpression)
                        || unary.IsKind(SyntaxKind.UnaryMinusExpression):
                        break;
                    case BinaryExpressionSyntax binary when binary.Left == current
                        && !binary.IsKind(SyntaxKind.AsExpression) && !binary.IsKind(SyntaxKind.IsExpression):
                        break;
                    case AssignmentExpressionSyntax assignment when assignment.Right == current
                        && assignment.IsKind(SyntaxKind.SimpleAssignmentExpression) && SafeAssignmentTarget(assignment.Left):
                        break;
                    case ConditionalExpressionSyntax choice when choice.Condition == current:
                        break;
                    case InvocationExpressionSyntax invocation when invocation.Expression == current && current != use
                        && current is MemberAccessExpressionSyntax:
                        break;
                    case ArgumentSyntax argument when SafeFirstArgument(argument):
                        current = argument.Parent.Parent;
                        continue;
                    case ReturnStatementSyntax statement:
                        return statement == next;
                    case ThrowStatementSyntax statement:
                        return statement == next;
                    case ExpressionStatementSyntax statement:
                        return statement == next;
                    case IfStatementSyntax test when test.Condition == current:
                        return test == next && !HasDesignation(test.Condition);
                    case EqualsValueClauseSyntax clause when clause.Parent is VariableDeclaratorSyntax declarator
                        && declarator.Parent?.Parent == next && next is LocalDeclarationStatementSyntax local:
                        return local.Modifiers.Count == 0 && local.UsingKeyword.RawKind == 0
                            && local.Declaration.Type is not RefTypeSyntax && local.Declaration.Variables.Count == 1;
                    default:
                        return false;
                }
                current = current.Parent;
            }
            return false;
        }

        bool SafeAssignmentTarget(ExpressionSyntax target) => target switch
        {
            IdentifierNameSyntax => PlainValueRead(target),
            MemberAccessExpressionSyntax member when member.Expression is ThisExpressionSyntax =>
                model.GetSymbolInfo(member).Symbol is IFieldSymbol field && !field.IsStatic
                    && field.ContainingType.IsReferenceType,
            _ => false
        };

        bool SafeFirstArgument(ArgumentSyntax argument)
        {
            if (argument.Parent is not ArgumentListSyntax list || list.Arguments[0] != argument
                || argument.RefKindKeyword.RawKind != 0 || model.GetOperation(argument) is not IArgumentOperation binding
                || binding.Parameter?.RefKind != RefKind.None)
                return false;
            if (list.Parent is ObjectCreationExpressionSyntax)
                return true;
            if (list.Parent is not InvocationExpressionSyntax call || model.GetSymbolInfo(call).Symbol is not IMethodSymbol method)
                return false;
            bool ReferenceThis() =>
                model.GetEnclosingSymbol(argument.SpanStart)?.ContainingType?.IsReferenceType == true;
            if (call.Expression is MemberAccessExpressionSyntax member)
                return model.GetSymbolInfo(member.Expression).Symbol is INamespaceOrTypeSymbol
                    || (member.Expression is ThisExpressionSyntax or BaseExpressionSyntax && ReferenceThis());
            return call.Expression is SimpleNameSyntax
                && (method.MethodKind == MethodKind.LocalFunction
                    || method.MethodKind == MethodKind.Ordinary && (method.IsStatic || ReferenceThis()));
        }

        static bool HasDesignation(SyntaxNode node) => node.DescendantNodesAndSelf().Any(n => n is VariableDesignationSyntax);

        void RestoreFlow(SyntaxList<StatementSyntax> list)
        {
            for (int index = 0; index < list.Count; index++)
            {
                if (list[index] is LabeledStatementSyntax label && label.Statement is EmptyStatementSyntax)
                    RestoreLoop(list, index, label);
                else if (list[index] is IfStatementSyntax branch && DirectGoto(branch) is GotoStatementSyntax jump)
                {
                    if (!RestoreSwitch(list, index))
                        RestoreIf(list, index, branch, jump);
                }
            }
        }

        static GotoStatementSyntax DirectGoto(IfStatementSyntax test) =>
            test.Else == null && test.Statement is GotoStatementSyntax jump && jump.IsKind(SyntaxKind.GotoStatement)
                ? jump : null;

        static bool Targets(GotoStatementSyntax jump, LabeledStatementSyntax label) =>
            jump != null && jump.IsKind(SyntaxKind.GotoStatement) && jump.Expression is IdentifierNameSyntax target
                && target.Identifier.ValueText == label.Identifier.ValueText;

        bool UniqueIncoming(LabeledStatementSyntax label, GotoStatementSyntax jump) =>
            Targets(jump, label) && !duplicateLabels.Contains(label.Identifier.ValueText)
                && incoming.TryGetValue(label.Identifier.ValueText, out var queued)
                && queued.Count == 1 && queued[0] == jump;

        bool BoolCondition(IfStatementSyntax test) => !HasDesignation(test.Condition)
            && model.GetTypeInfo(test.Condition).Type?.SpecialType == SpecialType.System_Boolean;

        static bool NewScopeSafe(StatementSyntax statement) => statement is BlockSyntax
            || !statement.DescendantNodesAndSelf(n => n is not BlockSyntax).Any(n =>
                n is LocalDeclarationStatementSyntax or LocalFunctionStatementSyntax or VariableDesignationSyntax
                or LabeledStatementSyntax);

        static bool LoopBodySafe(StatementSyntax statement) =>
            !statement.DescendantNodesAndSelf(Traverse).Any(n => n is BreakStatementSyntax or ContinueStatementSyntax
                or YieldStatementSyntax or LabeledStatementSyntax);

        TextChange Replace(SyntaxNode node, string replacement) => new TextChange(node.Span, replacement);
        TextChange Remove(SyntaxNode node) => new TextChange(WholeLineIfBlank(node.Span), "");

        bool AddControl(string kind, StatementSyntax first, StatementSyntax last, IEnumerable<GotoStatementSyntax> jumps,
            params TextChange[] changes)
        {
            var region = TextSpan.FromBounds(first.SpanStart, last.Span.End);
            if (controlRegions.Any(previous => previous.OverlapsWith(region))
                || changes.Any(e => !Plain(e.Span)))
                return false;
            controlRegions.Add(region);
            controlEdits.AddRange(changes);
            foreach (var jump in jumps)
                handled.Add(jump.SpanStart);
            Increment(Rules, kind);
            return true;
        }

        static TextChange OpenNegated(IfStatementSyntax test) => new TextChange(test.OpenParenToken.Span, "(!(");
        static TextChange CloseNegated(IfStatementSyntax test) => new TextChange(test.CloseParenToken.Span, "))");

        void RestoreLoop(SyntaxList<StatementSyntax> list, int index, LabeledStatementSyntax start)
        {
            if (!incoming.TryGetValue(start.Identifier.ValueText, out var incomingJumps) || incomingJumps.Count != 1)
                return;
            var back = incomingJumps[0];
            if (!UniqueIncoming(start, back) || back.SpanStart <= start.SpanStart || index + 1 >= list.Count)
                return;

            // A recovered loop can have an additional lexical block around its pre-test.
            if (list[index + 1] is BlockSyntax block && block.Statements.Count > 0)
            {
                if (block.Statements.Last() is IfStatementSyntax nested && nested.Else == null
                    && nested.Statement is BlockSyntax inner && inner.Statements.Count > 0
                    && inner.Statements.Last() == back && LoopBodySafe(block) && BoolCondition(nested))
                {
                    if (block.Statements.Count == 1)
                    {
                        AddControl("while", start, block, new[] { back }, Remove(start),
                            new TextChange(nested.IfKeyword.Span, "while"), Remove(back));
                    }
                    else
                    {
                        // Prelude locals keep their original block and are evaluated on every test.
                        AddControl("while", start, block, new[] { back }, Replace(start, "while (true)"),
                            OpenNegated(nested), new TextChange(nested.CloseParenToken.Span, ")) break;"), Remove(back));
                    }
                    return;
                }
                if (block.Statements.Last() == back && LoopBodySafe(block))
                {
                    var exitChanges = new List<TextChange> { Replace(start, "while (true)"), Remove(back) };
                    var used = new List<GotoStatementSyntax> { back };
                    if (index + 2 < list.Count && list[index + 2] is LabeledStatementSyntax exit
                        && exit.Statement is EmptyStatementSyntax)
                    {
                        // A direct exit jumps to the very next statement. Keep any incoming edge from outside.
                        foreach (var child in block.Statements.OfType<IfStatementSyntax>())
                        {
                            if (DirectGoto(child) is GotoStatementSyntax leave && Targets(leave, exit)
                                && !duplicateLabels.Contains(exit.Identifier.ValueText) && Plain(leave.Span))
                            {
                                exitChanges.Add(Replace(leave, "break;"));
                                used.Add(leave);
                            }
                        }
                        if (incoming.TryGetValue(exit.Identifier.ValueText, out var exits) && exits.All(used.Contains))
                        {
                            exitChanges.Add(Remove(exit));
                            AddControl("while", start, exit, used, exitChanges.ToArray());
                            return;
                        }
                    }
                    AddControl("while", start, block, used, exitChanges.ToArray());
                    return;
                }
            }

            for (int tail = index + 1; tail < list.Count; tail++)
            {
                var statement = list[tail];
                if (statement == back && index + 2 <= tail && tail + 1 < list.Count
                    && list[index + 1] is IfStatementSyntax test && DirectGoto(test) is GotoStatementSyntax leave
                    && list[tail + 1] is LabeledStatementSyntax end && end.Statement is EmptyStatementSyntax
                    && UniqueIncoming(end, leave) && BoolCondition(test))
                {
                    var region = list.Skip(index + 2).Take(tail - index - 2).ToArray();
                    if (!region.All(s => NewScopeSafe(s) && LoopBodySafe(s)))
                        return;
                    if (region.LastOrDefault() is ExpressionStatementSyntax step && SimpleIncrement(step)
                        && Plain(step.Span))
                    {
                        var shortened = text.ToString(step.Expression.Span);
                        AddControl("for", start, end, new[] { back, leave }, Remove(start),
                            new TextChange(test.IfKeyword.Span, "for"), new TextChange(test.OpenParenToken.Span, "(; !("),
                            new TextChange(test.CloseParenToken.Span, "); " + shortened + ")"),
                            Replace(leave, "{"), Remove(step), Replace(back, "}"), Remove(end));
                    }
                    else
                    {
                        AddControl("while", start, end, new[] { back, leave }, Remove(start),
                            new TextChange(test.IfKeyword.Span, "while"), OpenNegated(test), CloseNegated(test),
                            Replace(leave, "{"), Replace(back, "}"), Remove(end));
                    }
                    return;
                }
                if (statement is IfStatementSyntax post && DirectGoto(post) == back && BoolCondition(post))
                {
                    if (list.Skip(index + 1).Take(tail - index - 1).All(s => NewScopeSafe(s) && LoopBodySafe(s)))
                        AddControl("do", start, post, new[] { back }, Replace(start, "do {"),
                            new TextChange(TextSpan.FromBounds(post.IfKeyword.SpanStart, post.OpenParenToken.Span.End),
                                "} while ("), Replace(back, ";"));
                    return;
                }
                if (statement.Span.End >= back.Span.End)
                    return;
            }
        }

        bool SimpleIncrement(ExpressionStatementSyntax statement) =>
            statement.Expression is PostfixUnaryExpressionSyntax step
                && (step.IsKind(SyntaxKind.PostIncrementExpression) || step.IsKind(SyntaxKind.PostDecrementExpression))
                && step.Operand is IdentifierNameSyntax name && name.Identifier.Text == name.Identifier.ValueText
                && !Temporary.IsMatch(name.Identifier.ValueText)
                && model.GetSymbolInfo(name).Symbol is ILocalSymbol local && local.RefKind == RefKind.None
                && local.Type.SpecialType == SpecialType.System_Int32;

        void RestoreIf(SyntaxList<StatementSyntax> list, int index, IfStatementSyntax branch, GotoStatementSyntax jump)
        {
            if (handled.Contains(jump.SpanStart) || jump.Expression is not IdentifierNameSyntax target
                || !incoming.TryGetValue(target.Identifier.ValueText, out var targets))
                return;
            if (targets.Count != 1)
            {
                rejectedJumps[jump.SpanStart] = "multiple_label_edges";
                return;
            }
            int alternate = FindLabel(list, index + 1, jump);
            if (alternate <= index + 1 || list[alternate] is not LabeledStatementSyntax label
                || label.Statement is not EmptyStatementSyntax || !UniqueIncoming(label, jump))
                return;
            if (!list.Skip(index + 1).Take(alternate - index - 1).All(NewScopeSafe) || !BoolCondition(branch))
            {
                rejectedJumps[jump.SpanStart] = "branch_scope_or_condition";
                return;
            }

            if (list[alternate - 1] is GotoStatementSyntax merge)
            {
                int join = FindLabel(list, alternate + 1, merge);
                if (join <= alternate || list[join] is not LabeledStatementSyntax end || end.Statement is not EmptyStatementSyntax
                    || !UniqueIncoming(end, merge) || !list.Skip(alternate + 1).Take(join - alternate - 1).All(NewScopeSafe))
                    return;
                AddControl("ifElse", branch, end, new[] { jump, merge }, OpenNegated(branch), CloseNegated(branch),
                    Replace(jump, "{"), Replace(merge, "} else {"), Remove(label), Replace(end, "}"));
                return;
            }
            AddControl("if", branch, label, new[] { jump }, OpenNegated(branch), CloseNegated(branch),
                Replace(jump, "{"), Replace(label, "}"));
        }

        static int FindLabel(SyntaxList<StatementSyntax> list, int from, GotoStatementSyntax jump)
        {
            for (int index = from; index < list.Count; index++)
                if (list[index] is LabeledStatementSyntax label && Targets(jump, label))
                    return index;
            return -1;
        }

        bool RestoreSwitch(SyntaxList<StatementSyntax> list, int index)
        {
            int cursor = index;
            ISymbol selector = null;
            string selectorText = null;
            var cases = new List<(GotoStatementSyntax Jump, string Caption)>();
            var values = new HashSet<int>();
            while (cursor < list.Count && list[cursor] is IfStatementSyntax test && DirectGoto(test) is GotoStatementSyntax jump
                && test.Condition is BinaryExpressionSyntax equal && equal.IsKind(SyntaxKind.EqualsExpression)
                && equal.Left is IdentifierNameSyntax lhs && equal.Right is LiteralExpressionSyntax rhs
                && rhs.Token.Value is int number)
            {
                var symbol = model.GetSymbolInfo(lhs).Symbol;
                if (!PlainValueRead(lhs) || model.GetTypeInfo(lhs).Type?.SpecialType != SpecialType.System_Int32
                    || selector != null && !SymbolEqualityComparer.Default.Equals(selector, symbol) || !values.Add(number))
                    return false;
                selector = symbol;
                selectorText = lhs.Identifier.Text;
                cases.Add((jump, "case " + number.ToString(CultureInfo.InvariantCulture) + ": "));
                cursor++;
            }
            if (cases.Count < 2 || cursor >= list.Count || list[cursor] is not GotoStatementSyntax fallback)
                return false;
            cases.Add((fallback, "default: "));
            int firstCase = cursor + 1;
            if (firstCase + cases.Count >= list.Count
                || list[firstCase + cases.Count] is not LabeledStatementSyntax end || end.Statement is not EmptyStatementSyntax
                || duplicateLabels.Contains(end.Identifier.ValueText))
                return false;

            var changes = new List<TextChange> { new TextChange(TextSpan.FromBounds(list[index].SpanStart, fallback.Span.End),
                "switch (" + selectorText + ") {") };
            var used = new List<GotoStatementSyntax>();
            for (int offset = 0; offset < cases.Count; offset++)
            {
                if (list[firstCase + offset] is not LabeledStatementSyntax arm || arm.Statement is not BlockSyntax block
                    || block.Statements.Count == 0 || block.Statements.Last() is not GotoStatementSyntax exit
                    || !Targets(exit, end) || !LoopBodySafe(block)
                    || block.DescendantNodes(Traverse).Any(n => n.IsKind(SyntaxKind.GotoCaseStatement)
                        || n.IsKind(SyntaxKind.GotoDefaultStatement)))
                    return false;
                var match = cases.SingleOrDefault(c => UniqueIncoming(arm, c.Jump));
                if (match.Jump == null)
                    return false;
                changes.Add(new TextChange(TextSpan.FromBounds(arm.SpanStart, arm.ColonToken.Span.End), match.Caption));
                changes.Add(Replace(exit, "break;"));
                used.Add(match.Jump);
                used.Add(exit);
            }
            if (!incoming.TryGetValue(end.Identifier.ValueText, out var joins) || !joins.All(used.Contains))
                return false;
            if (!StableSelector(selector))
            {
                foreach (var test in cases)
                    rejectedJumps[test.Jump.SpanStart] = "unstable_switch_selector";
                return false;
            }
            changes.Add(Replace(end, "}"));
            return AddControl("switch", list[index], end, used, changes.ToArray());
        }

        bool StableSelector(ISymbol selector)
        {
            var flow = model.AnalyzeDataFlow(body);
            if (!flow.Succeeded || flow.Captured.Contains(selector, SymbolEqualityComparer.Default)
                || flow.UnsafeAddressTaken.Contains(selector, SymbolEqualityComparer.Default))
                return false;
            return !body.DescendantNodes().OfType<IdentifierNameSyntax>().Any(n =>
                n.Identifier.ValueText == selector.Name && n.Ancestors().Any(a =>
                    a is RefExpressionSyntax or ArgumentSyntax || a.IsKind(SyntaxKind.MakeRefExpression)));
        }
    }
}
