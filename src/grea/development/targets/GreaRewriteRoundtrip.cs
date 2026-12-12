// Offline Roslyn compilation and ILSpy source reconstruction.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Reflection.Metadata;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using ICSharpCode.Decompiler;
using ICSharpCode.Decompiler.CSharp;
using ICSharpCode.Decompiler.DebugInfo;
using ICSharpCode.Decompiler.CSharp.Transforms;
using ICSharpCode.Decompiler.IL;
using ICSharpCode.Decompiler.IL.Transforms;
using ICSharpCode.Decompiler.Documentation;
using ICSharpCode.Decompiler.Metadata;
using ICSharpCode.Decompiler.TypeSystem;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Emit;
using Microsoft.CodeAnalysis.Text;
using Ast = ICSharpCode.Decompiler.CSharp.Syntax;
using LanguageVersion = Microsoft.CodeAnalysis.CSharp.LanguageVersion;
using ISymbol = Microsoft.CodeAnalysis.ISymbol;
using DecompilerVersion = ICSharpCode.Decompiler.CSharp.LanguageVersion;

static partial class GreaRewriteRoundtrip
{
    static readonly UTF8Encoding Utf8 = new(false, true);
    static readonly UTF8Encoding Utf8Bom = new(true, true);
    static readonly StringComparer Ordinal = StringComparer.Ordinal;
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };

    sealed record SourceSpec(string Path, string Logical, string Skip, bool AllowGap);
    sealed record AssemblySpec(string Name, SourceSpec[] Files, string[] Projects, string[] References,
        string[] Defines, string LanguageVersion, string Nullable, bool AllowUnsafe, bool CheckOverflow, bool Optimize);
    sealed record Request(AssemblySpec[] Assemblies, string Staged, string Work, string[] FrameworkReferences,
        string[] Markers, string[] GapMarkers, string LocalNames, GreaExpressionComplexity.Limits ComplexityLimits);
    sealed record DiagnosticRow(string Path, int Line, int Column, string Id, string Message);
    sealed record Emission(string Path, DiagnosticRow[] Errors)
    {
        public bool Success => Path != null;
    }
    sealed record TypeMismatch(string Path, string[] Missing, string[] Unexpected, string Detail);

    sealed class Input
    {
        public readonly SourceSpec Spec;
        public readonly SyntaxTree Tree;
        public readonly CompilationUnitSyntax Root;
        public readonly string Hash;
        public readonly Dictionary<string, int> Counts;
        public string Skip;
        public SyntaxTree Candidate;
        public MemberProjection Projection;
        public bool ProjectMembers;
        GreaExpressionComplexity.Finding[] complexity;

        public Input(SourceSpec spec, CSharpParseOptions parse, string[] markers)
        {
            Spec = spec;
            byte[] bytes = File.ReadAllBytes(spec.Path);
            bool bom = bytes.AsSpan().StartsWith(Utf8Bom.GetPreamble());
            var encoding = bom ? Utf8Bom : Utf8;
            var text = encoding.GetString(bytes, bom ? 3 : 0, bytes.Length - (bom ? 3 : 0));
            Hash = Digest(bytes);
            Counts = Measure(text, markers);
            Tree = CSharpSyntaxTree.ParseText(SourceText.From(text, encoding), parse, spec.Logical ?? spec.Path);
            Root = (CompilationUnitSyntax)Tree.GetRoot();
            Candidate = Tree;
            Skip = spec.Skip;
            if (Skip == null && Root.ContainsDirectives)
                Skip = "preprocessor_directive";
            if (Skip == null && !spec.AllowGap && Counts.Values.All(count => count == 0))
                Skip = "no_residue";
        }

        public void SetCandidate(string text, GreaExpressionComplexity.Limits limits)
        {
            if (Ordinal.Equals(text, Tree.GetText().ToString()))
                return;
            var candidate = Tree.WithChangedText(SourceText.From(text, Tree.Encoding));
            complexity = GreaExpressionComplexity.Find(candidate.GetRoot(), limits);
            if (complexity.Length > 0)
                Skip = "expression_complexity";
            else
                Candidate = candidate;
        }

        public object Report(Request request)
        {
            bool changed = Skip == null && !ReferenceEquals(Tree, Candidate);
            string sha = Hash;
            var counts = Counts;
            if (changed)
            {
                var staged = Path.Combine(request.Staged, Spec.Logical);
                Directory.CreateDirectory(Path.GetDirectoryName(staged));
                string text = Candidate.GetText().ToString();
                File.WriteAllText(staged, text, Tree.Encoding);
                sha = Digest(File.ReadAllBytes(staged));
                counts = Measure(text, request.Markers);
            }
            return new { path = Tree.FilePath, changed, reason = Skip ?? (changed ? "roundtrip" : "identical"),
                beforeSha256 = Hash, afterSha256 = sha, markersBefore = Counts, markersAfter = counts,
                members = Projection?.Report(Skip), complexity };
        }
    }

    static string Digest(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();

    static Dictionary<string, int> Measure(string text, string[] markers)
    {
        var counts = new Dictionary<string, int>(Ordinal);
        foreach (var marker in markers)
        {
            int offset = 0, count = 0;
            while ((offset = text.IndexOf(marker, offset, StringComparison.Ordinal)) >= 0)
            {
                count++;
                offset += marker.Length;
            }
            counts.Add(marker, count);
        }
        return counts;
    }

    static int Main(string[] args)
    {
        var request = JsonSerializer.Deserialize<Request>(File.ReadAllText(args[0]), Json);
        var referenceCache = new Dictionary<string, MetadataReference>(Ordinal);
        MetadataReference Reference(string path)
        {
            if (!referenceCache.TryGetValue(path, out var metadata))
                referenceCache.Add(path, metadata = MetadataReference.CreateFromFile(path));
            return metadata;
        }

        var before = new Dictionary<string, Emission>(Ordinal);
        var after = new Dictionary<string, Emission>(Ordinal);
        var allReferenceDirs = request.Assemblies.SelectMany(a => a.References)
            .Concat(request.FrameworkReferences).Select(Path.GetDirectoryName).Distinct(Ordinal).ToArray();
        var results = new List<object>();
        foreach (var spec in request.Assemblies)
        {
            Console.Error.WriteLine($"Round-tripping {spec.Name} ({spec.Files.Length} inputs)");
            if (!LanguageVersionFacts.TryParse(spec.LanguageVersion, out var language))
                throw new InvalidDataException($"Unknown C# language version: {spec.LanguageVersion}");
            var parse = new CSharpParseOptions(language, preprocessorSymbols: spec.Defines);
            var options = new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary,
                allowUnsafe: spec.AllowUnsafe, checkOverflow: spec.CheckOverflow,
                nullableContextOptions: Enum.Parse<NullableContextOptions>(spec.Nullable, true),
                optimizationLevel: OptimizationLevel.Release, deterministic: true);
            var inputs = spec.Files.Select(s => new Input(s, parse, request.Markers)).ToArray();
            var shared = request.FrameworkReferences.Concat(spec.References).Distinct(Ordinal).ToArray();
            var beforeDependencies = DependencyClosure(spec, request.Assemblies).Select(n => before[n].Path)
                .Where(path => path != null).ToArray();
            var baseline = CSharpCompilation.Create(spec.Name, inputs.Select(i => i.Tree),
                shared.Concat(spec.Projects.Select(n => before[n].Path).Where(path => path != null))
                    .Select(Reference), options);
            var original = before[spec.Name] = Emit(baseline, request.Work, results.Count, "before",
                spec.Projects, before);
            var mismatches = new List<TypeMismatch>();
            if (original.Success)
                Rewrite(baseline, original.Path, parse, inputs, shared.Concat(beforeDependencies),
                    allReferenceDirs, request, mismatches);
            else
                foreach (var input in inputs.Where(i => i.Skip == null))
                    input.Skip = "baseline_compile_failed";

            var candidate = original;
            if (original.Success)
            {
                var candidateRefs = shared.Concat(spec.Projects.Select(n => after[n].Path)
                    .Where(path => path != null)).Select(Reference).ToArray();
                var candidateOptions = options.WithOptimizationLevel(spec.Optimize
                    ? OptimizationLevel.Release : OptimizationLevel.Debug);
                CSharpCompilation Compile() => CSharpCompilation.Create(spec.Name,
                    inputs.Select(i => i.Skip == null ? i.Candidate : i.Tree), candidateRefs, candidateOptions);
                var compilation = Compile();
                if (PreserveDeclarationIdentity(baseline, compilation, inputs, mismatches))
                    compilation = Compile();
                candidate = Emit(compilation, request.Work, results.Count, "after", spec.Projects, after);
            }
            after.Add(spec.Name, candidate);
            results.Add(new { name = spec.Name, projectReferences = spec.Projects, metadataReferences = shared.Length,
                compiledBefore = original.Success, compiledAfter = candidate.Success,
                verified = original.Success && candidate.Success,
                diagnosticsBefore = original.Errors, diagnosticsAfter = candidate.Errors,
                newErrors = original.Success ? candidate.Errors : Array.Empty<DiagnosticRow>(),
                typeMismatches = mismatches, files = inputs.Select(input => input.Report(request)).ToArray() });
        }

        using var output = File.Create(args[1]);
        JsonSerializer.Serialize(output, new { assemblies = results }, Json);
        return 0;
    }

    static IEnumerable<string> DependencyClosure(AssemblySpec spec, AssemblySpec[] assemblies)
    {
        var pending = new Queue<string>(spec.Projects);
        var seen = new HashSet<string>(Ordinal);
        while (pending.TryDequeue(out var name))
        {
            if (!seen.Add(name))
                continue;
            yield return name;
            foreach (var dependency in assemblies.First(a => a.Name == name).Projects)
                pending.Enqueue(dependency);
        }
    }

    static Emission Emit(CSharpCompilation compilation, string work, int index, string pass,
        string[] projects, Dictionary<string, Emission> previous)
    {
        var failed = projects.Where(project => !previous[project].Success)
            .Select(project => new DiagnosticRow("", 0, 0, "DEPENDENCY_FAILED", project)).ToArray();
        if (failed.Length != 0)
            return new(null, failed);
        var directory = Path.Combine(work, pass, index.ToString(CultureInfo.InvariantCulture));
        Directory.CreateDirectory(directory);
        var dll = Path.Combine(directory, compilation.AssemblyName + ".dll");
        using var peStream = File.Create(dll);
        using var pdbStream = File.Create(Path.ChangeExtension(dll, ".pdb"));
        var result = compilation.Emit(peStream, pdbStream,
            options: new EmitOptions(debugInformationFormat: DebugInformationFormat.PortablePdb));
        return new(result.Success ? dll : null, result.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error)
            .Select(d =>
            {
                var span = d.Location.GetLineSpan();
                return new DiagnosticRow(span.Path ?? "", span.StartLinePosition.Line + 1,
                    span.StartLinePosition.Character + 1, d.Id, d.GetMessage(CultureInfo.InvariantCulture));
            }).OrderBy(d => d.Path, Ordinal).ThenBy(d => d.Line).ThenBy(d => d.Column)
                .ThenBy(d => d.Id, Ordinal).ToArray());
    }

    static IEnumerable<MemberDeclarationSyntax> Types(SyntaxList<MemberDeclarationSyntax> members)
    {
        foreach (var member in members)
        {
            if (member is BaseNamespaceDeclarationSyntax ns)
            {
                foreach (var type in Types(ns.Members))
                    yield return type;
            }
            else if (member is BaseTypeDeclarationSyntax or DelegateDeclarationSyntax)
                yield return member;
        }
    }

    static string SyntaxName(MemberDeclarationSyntax member) => member switch
    {
        TypeDeclarationSyntax type => type.Identifier.ValueText + Arity(type.Arity),
        BaseTypeDeclarationSyntax type => type.Identifier.ValueText,
        DelegateDeclarationSyntax type => type.Identifier.ValueText + Arity(type.Arity),
        _ => throw new InvalidDataException($"Unexpected type syntax: {member.Kind()}")
    };

    static string Arity(int count) => count == 0 ? "" : "`" + count;

    static string NamespaceName(MemberDeclarationSyntax member) => string.Join(".", member.Ancestors()
        .OfType<BaseNamespaceDeclarationSyntax>().Reverse().Select(ns =>
            string.Concat(ns.Name.DescendantTokens().Select(token => token.ValueText))));

    static string TopName(MemberDeclarationSyntax member)
    {
        string ns = NamespaceName(member);
        return (ns.Length == 0 ? "" : ns + ".") + SyntaxName(member);
    }

    static IEnumerable<string> TypeNames(MemberDeclarationSyntax member, string name)
    {
        yield return name;
        if (member is TypeDeclarationSyntax type)
            foreach (var inner in Types(type.Members))
                foreach (var nested in TypeNames(inner, name + "+" + SyntaxName(inner)))
                    yield return nested;
    }

    static void PropagateSkips(Dictionary<string, Input[]> owners)
    {
        bool changed;
        do
        {
            changed = false;
            foreach (var group in owners.Values)
            {
                // In a member projection, unchanged partial parts keep their original declarations.
                if (group.Any(input => input.ProjectMembers))
                    continue;
                if (!group.Any(input => input.Skip != null))
                    continue;
                foreach (var input in group.Where(i => i.Skip == null))
                {
                    input.Skip = "shared_type_with_skipped_file";
                    changed = true;
                }
            }
        } while (changed);
    }

    static IEnumerable<ISymbol> MemberTree(INamedTypeSymbol type, bool includeImplicit)
    {
        yield return type;
        foreach (var member in type.GetMembers())
        {
            if (!includeImplicit && member.IsImplicitlyDeclared)
                continue;
            if (member is INamedTypeSymbol child)
            {
                foreach (var nested in MemberTree(child, includeImplicit))
                    yield return nested;
            }
            else
                yield return member;
        }
    }

    static IEnumerable<string> AttributeKeys(ISymbol symbol)
    {
        foreach (var attribute in symbol.GetAttributes())
            yield return attribute.ToString();
        if (symbol is IMethodSymbol method)
        {
            foreach (var attribute in method.GetReturnTypeAttributes())
                yield return "return:" + attribute;
            foreach (var parameter in method.Parameters)
                foreach (var attribute in parameter.GetAttributes())
                    yield return "parameter:" + parameter.Ordinal + ":" + attribute;
        }
    }

    static bool PreserveDeclarationIdentity(CSharpCompilation baseline, CSharpCompilation candidate,
        Input[] inputs, List<TypeMismatch> mismatches)
    {
        var changed = inputs.Where(input => input.Skip == null && input.Candidate != input.Tree).ToArray();
        if (changed.Length == 0)
            return false;
        var groups = inputs.SelectMany(input => Types(input.Root.Members)
                .Select(type => (Name: TopName(type), Input: input)))
            .GroupBy(entry => entry.Name, Ordinal).ToDictionary(g => g.Key,
                g => g.Select(entry => entry.Input).Distinct().ToArray(), Ordinal);
        bool skipped = false;
        foreach (var name in changed.SelectMany(input => Types(input.Root.Members)).Select(TopName).Distinct(Ordinal))
        {
            var original = baseline.Assembly.GetTypeByMetadataName(name);
            var replacement = candidate.Assembly.GetTypeByMetadataName(name);
            if (original == null || replacement == null)
                continue; // The compiler and type-set check diagnose unbound declarations.
            var members = MemberTree(replacement, includeImplicit: true)
                .Where(member => member.GetDocumentationCommentId() != null)
                .ToLookup(member => member.GetDocumentationCommentId(), Ordinal);
            var lost = new List<string>();
            foreach (var member in MemberTree(original, includeImplicit: false))
            {
                var id = member.GetDocumentationCommentId();
                if (id == null)
                    continue;
                var attributes = AttributeKeys(member).GroupBy(key => key, Ordinal)
                    .ToDictionary(group => group.Key, group => group.Count(), Ordinal);
                if (!members[id].Any(match =>
                {
                    var keys = AttributeKeys(match).ToLookup(key => key, Ordinal);
                    return attributes.All(attribute => keys[attribute.Key].Count() >= attribute.Value);
                }))
                    lost.Add(id);
            }
            if (lost.Count == 0)
                continue;
            foreach (var input in groups[name])
            {
                input.Skip ??= "member_identity_mismatch";
                mismatches.Add(new(input.Tree.FilePath, lost.Distinct(Ordinal).ToArray(), Array.Empty<string>(),
                    "source_member_or_attribute_missing"));
            }
            skipped = true;
        }
        if (skipped)
            PropagateSkips(groups);
        return skipped;
    }

    static void Rewrite(CSharpCompilation baseline, string dll, CSharpParseOptions parse, Input[] inputs,
        IEnumerable<string> references, string[] allReferenceDirs, Request request, List<TypeMismatch> mismatches)
    {
        var declarations = inputs.ToDictionary(i => i, i => Types(i.Root.Members).ToArray());
        var owners = declarations.SelectMany(entry => entry.Value.Select(type => (Name: TopName(type), Input: entry.Key)))
            .GroupBy(item => item.Name, Ordinal)
            .ToDictionary(group => group.Key, group => group.Select(item => item.Input).Distinct().ToArray(), Ordinal);
        foreach (var input in inputs)
        {
            if (input.Spec.AllowGap)
            {
                input.Projection = new MemberProjection(baseline.GetSemanticModel(input.Tree), input.Root, request.GapMarkers);
                if (!input.Projection.HasGap)
                    input.Skip ??= "allowed_gap";
            }
            if (input.Counts.Values.All(count => count == 0))
                input.Skip ??= "no_residue";
        }
        foreach (var input in inputs.Where(i => i.Skip == null && declarations[i].Length == 0))
            input.Skip = "no_top_level_type";
        var projected = new HashSet<Input>(inputs.Where(input => input.Projection?.HasGap == true));
        var pending = new Queue<Input>(projected);
        while (pending.TryDequeue(out var input))
        {
            input.ProjectMembers = true;
            foreach (var companion in declarations[input].SelectMany(type => owners[TopName(type)]))
                if (projected.Add(companion))
                    pending.Enqueue(companion);
        }
        PropagateSkips(owners);
        if (!inputs.Any(i => i.Skip == null))
            return;

        using var file = new PEFile(dll);
        using var resolver = new ExactResolver(dll, file, references, allReferenceDirs);
        using var pdb = request.LocalNames == "generated" ? null
            : new PdbNames(Path.ChangeExtension(dll, ".pdb"), excludeLifted: request.LocalNames == "pdb-except-lifted");
        var handles = new Dictionary<string, TypeDefinitionHandle>(Ordinal);
        foreach (var handle in file.Metadata.TypeDefinitions)
        {
            var type = file.Metadata.GetTypeDefinition(handle);
            if (type.IsNested)
                continue;
            string ns = file.Metadata.GetString(type.Namespace);
            handles[(ns.Length == 0 ? "" : ns + ".") + file.Metadata.GetString(type.Name)] = handle;
        }
        CSharpDecompiler normal = CreateDecompiler(file, resolver, pdb, parse.LanguageVersion, partial: false);
        CSharpDecompiler partial = null;
        CSharpDecompiler memberDecompiler = null;
        var memberBodies = new Dictionary<string, Dictionary<string, DecodedBody>>(Ordinal);
        foreach (var input in inputs.Where(i => i.Skip == null))
        {
            var original = declarations[input];
            var paths = original.Select(TopName).Distinct(Ordinal).ToArray();
            var missing = paths.Where(name => !handles.ContainsKey(name)).ToArray();
            if (missing.Length != 0)
            {
                mismatches.Add(new(input.Tree.FilePath, missing, Array.Empty<string>(), "type_not_emitted"));
                input.Skip = "type_mismatch";
                continue;
            }

            try
            {
                if (input.ProjectMembers)
                {
                    memberDecompiler ??= CreateDecompiler(file, resolver, pdb, parse.LanguageVersion,
                        partial: true, memberProjection: true);
                    input.Projection ??= new MemberProjection(baseline.GetSemanticModel(input.Tree), input.Root,
                        Array.Empty<string>());
                    foreach (var path in paths)
                        if (!memberBodies.ContainsKey(path))
                            memberBodies.Add(path, DecodeBodies(memberDecompiler, handles[path], parse));
                    input.SetCandidate(input.Projection.Apply(paths.SelectMany(path => memberBodies[path])),
                        request.ComplexityLimits);
                    continue;
                }

                var sharedTypes = paths.Where(name => owners[name].Length > 1
                    || original.Count(type => TopName(type) == name) > 1).ToHashSet(Ordinal);
                var ordinary = paths.Where(name => !sharedTypes.Contains(name)).Select(name => handles[name]).ToArray();
                var decoded = ordinary.Length == 0 ? SyntaxFactory.CompilationUnit()
                    : SyntaxFactory.ParseCompilationUnit(normal.DecompileTypesAsString(ordinary), options: parse);
                var decodedTypes = Types(decoded.Members).ToArray();
                var expected = original.Where(type => !sharedTypes.Contains(TopName(type)))
                    .SelectMany(type => TypeNames(type, TopName(type))).ToHashSet(Ordinal);
                var actual = decodedTypes.SelectMany(type => TypeNames(type, TopName(type))).ToHashSet(Ordinal);
                missing = expected.Except(actual).OrderBy(name => name, Ordinal).ToArray();
                var unexpected = actual.Except(expected).OrderBy(name => name, Ordinal).ToArray();
                if (missing.Length != 0 || unexpected.Length != 0)
                {
                    mismatches.Add(new(input.Tree.FilePath, missing, unexpected, "decompiled_type_set"));
                    input.Skip = "type_mismatch";
                    continue;
                }

                var root = decoded.WithAttributeLists(input.Root.AttributeLists).WithExterns(input.Root.Externs);
                var globals = input.Root.Usings.Where(u => u.GlobalKeyword.RawKind != 0);
                root = root.WithUsings(DistinctUsings(globals.Concat(root.Usings)));
                if (sharedTypes.Count != 0)
                {
                    // Reuse source declarations on each partial side, with decompiled bodies
                    // placed by declared member identity. Field initialization and declaration
                    // attributes remain owned by their original part.
                    partial ??= CreateDecompiler(file, resolver, pdb, parse.LanguageVersion, partial: true);
                    var bodies = PartialBodies(partial, sharedTypes.Select(name => handles[name]), parse);
                    var model = baseline.GetSemanticModel(input.Tree);
                    var partialRoot = (CompilationUnitSyntax)new PartialRewriter(model, bodies)
                        .Visit(input.Root);
                    var stripped = partialRoot.RemoveNodes(Types(partialRoot.Members)
                        .Where(type => !sharedTypes.Contains(TopName(type))), SyntaxRemoveOptions.KeepNoTrivia);
                    // Keep existing namespace and using scopes for the partial declarations.
                    // Ordinary declarations are placed in their own namespace scopes below.
                    root = CombinePartial(stripped, root);
                }
                input.SetCandidate(root.NormalizeWhitespace(eol: "\n").ToFullString() + "\n", request.ComplexityLimits);
            }
            catch (ICSharpCode.Decompiler.DecompilerException error)
            {
                mismatches.Add(new(input.Tree.FilePath, Array.Empty<string>(), Array.Empty<string>(), error.Message));
                input.Skip = "decompiler_failed";
            }
        }
        PropagateSkips(owners);
    }

    static SyntaxList<UsingDirectiveSyntax> DistinctUsings(IEnumerable<UsingDirectiveSyntax> usings) =>
        SyntaxFactory.List(usings.GroupBy(u => u.WithoutTrivia().NormalizeWhitespace().ToFullString(), Ordinal)
            .Select(group => group.First()));

    static CompilationUnitSyntax CombinePartial(CompilationUnitSyntax partial, CompilationUnitSyntax ordinary)
    {
        // A file-scoped namespace would also capture the generated declarations.
        if (ordinary.Members.Count > 0)
            partial = partial.WithMembers(SyntaxFactory.List(partial.Members.Select(member =>
                member is FileScopedNamespaceDeclarationSyntax ns
                    ? SyntaxFactory.NamespaceDeclaration(ns.Name).WithExterns(ns.Externs).WithUsings(ns.Usings)
                        .WithMembers(ns.Members)
                    : member)));
        return partial.WithUsings(DistinctUsings(partial.Usings.Concat(ordinary.Usings)))
            .AddMembers(ordinary.Members.ToArray());
    }

    static CSharpDecompiler CreateDecompiler(PEFile file, IAssemblyResolver resolver, PdbNames pdb,
        LanguageVersion language, bool partial, bool memberProjection = false)
    {
        string display = language.ToDisplayString();
        string version = "CSharp" + (display.EndsWith(".0", StringComparison.Ordinal)
            && int.TryParse(display.Split('.')[0], out int major) && major < 8 ? display.Split('.')[0]
                : display.Replace('.', '_'));
        if (!Enum.TryParse<DecompilerVersion>(version, out var selected))
        {
            if (language < LanguageVersion.CSharp12)
                throw new InvalidDataException($"Unsupported round-trip language version: {display}");
            selected = DecompilerVersion.Latest;
        }
        var settings = new DecompilerSettings(selected)
        {
            AlwaysQualifyMemberReferences = false,
            AlwaysUseGlobal = partial,
            UsingDeclarations = !partial,
            ExtensionMethods = !partial,
            FileScopedNamespaces = false,
            UseDebugSymbols = pdb != null,
            ThrowOnAssemblyResolveErrors = false,
        };
        if (memberProjection)
            settings.UseExpressionBodyForCalculatedGetterOnlyProperties = false;
        var decompiler = new CSharpDecompiler(file, resolver, settings) { DebugInfoProvider = pdb };
        decompiler.ILTransforms.Add(new ValidLocalNames());
        decompiler.AstTransforms.Add(new NumericSyntax());
        return decompiler;
    }

    // ILSpy may derive an invalid local name from identifiers such as a field
    // starting with m_ followed by a digit. Work on the IL variable object so
    // every reference follows the same rename.
    sealed class ValidLocalNames : IILTransform
    {
        public void Run(ILFunction function, ILTransformContext context)
        {
            var names = function.Variables.Select(variable => variable.Name).ToHashSet(Ordinal);
            int index = 0;
            foreach (var variable in function.Variables)
            {
                if (variable.Kind == VariableKind.Parameter || string.IsNullOrEmpty(variable.Name)
                    || SyntaxFacts.IsValidIdentifier(variable.Name)
                    || SyntaxFacts.GetKeywordKind(variable.Name) != SyntaxKind.None)
                    continue;
                string safe = "_" + variable.Name;
                if (!SyntaxFacts.IsValidIdentifier(safe) || !names.Add(safe))
                {
                    do
                        safe = "local" + index++;
                    while (!names.Add(safe));
                }
                variable.Name = safe;
            }
        }
    }

    // The IL stack represents bool and char as integers. ILSpy 9 can print
    // the implicit stack conversion in forms that C# does not accept.
    sealed class NumericSyntax : IAstTransform
    {
        public void Run(Ast.AstNode tree, TransformContext context)
        {
            foreach (var cast in tree.Descendants.OfType<Ast.CastExpression>().ToArray())
            {
                if (cast.Expression.GetResolveResult().Type.GetDefinition()?.KnownTypeCode != KnownTypeCode.Boolean
                    || cast.Type is not Ast.PrimitiveType target || (target.Keyword != "float" && target.Keyword != "double"))
                    continue;
                object one = target.Keyword == "float" ? (object)1f : 1d;
                object zero = target.Keyword == "float" ? (object)0f : 0d;
                cast.ReplaceWith(new Ast.ParenthesizedExpression(new Ast.ConditionalExpression(
                    (Ast.Expression)cast.Expression.Clone(), new Ast.PrimitiveExpression(one), new Ast.PrimitiveExpression(zero))));
            }
            foreach (var statement in tree.Descendants.OfType<Ast.SwitchStatement>())
            {
                if (statement.Expression.GetResolveResult().Type.GetDefinition()?.KnownTypeCode != KnownTypeCode.Char)
                    continue;
                foreach (var label in statement.SwitchSections.SelectMany(section => section.CaseLabels))
                    if (label.Expression is Ast.PrimitiveExpression literal && literal.Value is int value
                        && value >= char.MinValue && value <= char.MaxValue)
                        label.Expression = new Ast.PrimitiveExpression((char)value);
            }
        }
    }

    static Dictionary<string, MethodDeclarationSyntax> PartialBodies(CSharpDecompiler decompiler,
        IEnumerable<TypeDefinitionHandle> handles, CSharpParseOptions parse)
    {
        var result = new Dictionary<string, MethodDeclarationSyntax>(Ordinal);
        var tree = decompiler.DecompileTypes(handles);
        foreach (var method in tree.Descendants.OfType<Ast.MethodDeclaration>())
            if (method.GetSymbol() is IMethod symbol
                && SyntaxFactory.ParseMemberDeclaration(method.ToString(), options: parse) is MethodDeclarationSyntax code
                && (code.Body != null || code.ExpressionBody != null))
                result.TryAdd(IdStringProvider.GetIdString(symbol), code);
        return result;
    }

    sealed class PartialRewriter : CSharpSyntaxRewriter
    {
        readonly SemanticModel model;
        readonly Dictionary<string, MethodDeclarationSyntax> bodies;

        public PartialRewriter(SemanticModel model, Dictionary<string, MethodDeclarationSyntax> bodies)
        {
            this.model = model;
            this.bodies = bodies;
        }

        public override SyntaxNode VisitMethodDeclaration(MethodDeclarationSyntax node)
        {
            if ((node.Body != null || node.ExpressionBody != null)
                && model.GetDeclaredSymbol(node)?.GetDocumentationCommentId() is string id
                && bodies.TryGetValue(id, out var method)
                && node.ParameterList.Parameters.Select(p => p.Identifier.ValueText)
                    .SequenceEqual(method.ParameterList.Parameters.Select(p => p.Identifier.ValueText), Ordinal))
                return node.WithBody(method.Body).WithExpressionBody(method.ExpressionBody)
                    .WithSemicolonToken(method.SemicolonToken);
            return node;
        }
    }

    sealed class ExactResolver : IAssemblyResolver, IDisposable
    {
        readonly UniversalAssemblyResolver fallback;
        readonly Dictionary<string, string> paths = new(Ordinal);
        readonly Dictionary<string, PEFile> files = new(Ordinal);

        public ExactResolver(string path, PEFile file, IEnumerable<string> references, string[] directories)
        {
            fallback = new UniversalAssemblyResolver(path, false, file.DetectTargetFrameworkId());
            foreach (var reference in references.Distinct(Ordinal))
            {
                paths.TryAdd(AssemblyName.GetAssemblyName(reference).Name, reference);
                fallback.AddSearchDirectory(Path.GetDirectoryName(reference));
            }
            foreach (var directory in directories)
                fallback.AddSearchDirectory(directory);
        }

        public MetadataFile Resolve(IAssemblyReference reference)
        {
            if (!paths.TryGetValue(reference.Name, out var path))
                return fallback.Resolve(reference);
            lock (files)
            {
                if (!files.TryGetValue(path, out var file))
                    files[path] = file = new PEFile(path);
                return file;
            }
        }

        public MetadataFile ResolveModule(MetadataFile main, string name) => fallback.ResolveModule(main, name);
        public Task<MetadataFile> ResolveAsync(IAssemblyReference reference) => Task.FromResult(Resolve(reference));
        public Task<MetadataFile> ResolveModuleAsync(MetadataFile main, string name) =>
            Task.FromResult(ResolveModule(main, name));
        public void Dispose()
        {
            foreach (var file in files.Values)
                file.Dispose();
        }
    }

    sealed class PdbNames : IDebugInfoProvider, IDisposable
    {
        readonly MetadataReaderProvider provider;
        readonly MetadataReader reader;
        readonly bool excludeLifted;

        public PdbNames(string path, bool excludeLifted)
        {
            SourceFileName = path;
            this.excludeLifted = excludeLifted;
            provider = MetadataReaderProvider.FromPortablePdbStream(File.OpenRead(path));
            reader = provider.GetMetadataReader();
        }

        public string Description => "Roslyn portable PDB";
        public string SourceFileName { get; }
        public IList<ICSharpCode.Decompiler.DebugInfo.SequencePoint> GetSequencePoints(MethodDefinitionHandle method) =>
            Array.Empty<ICSharpCode.Decompiler.DebugInfo.SequencePoint>();

        public IList<Variable> GetVariables(MethodDefinitionHandle method) =>
            reader.GetLocalScopes(method).SelectMany(handle => reader.GetLocalScope(handle).GetLocalVariables())
                .Select(handle => reader.GetLocalVariable(handle))
                .Where(variable => (variable.Attributes & LocalVariableAttributes.DebuggerHidden) == 0)
                .Select(variable => new Variable(variable.Index, reader.GetString(variable.Name)))
                .Where(variable => !excludeLifted || !IsLiftedName(variable.Name)).ToArray();

        // The lifter reserves grea followed by a capitalized role (greaVar, greaFrameWord, etc.).
        // Filter debug-symbol names before ILSpy assigns variables so its normal naming and
        // collision handling apply, including when an IL register was split into several locals.
        static bool IsLiftedName(string name) =>
            name.Length > 4 && name.StartsWith("grea", StringComparison.Ordinal) && name[4] is >= 'A' and <= 'Z';

        public bool TryGetName(MethodDefinitionHandle method, int index, out string name)
        {
            name = GetVariables(method).FirstOrDefault(variable => variable.Index == index).Name;
            return name != null;
        }

        public bool TryGetExtraTypeInfo(MethodDefinitionHandle method, int index, out PdbExtraTypeInfo info)
        {
            info = default;
            return false;
        }

        public void Dispose() => provider.Dispose();
    }
}
