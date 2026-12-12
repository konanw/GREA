using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;
using Microsoft.CodeAnalysis.Text;

static partial class GreaRewriteDelift
{
    sealed record PruneProfile(string Name, AssemblySpec[] Assemblies, string[] FrameworkReferences);
    sealed record PruneType(string Assembly, string Name, bool Members = false);
    sealed record PruneRequest(PruneProfile[] Profiles, string Work, string[] ScriptFiles, PruneType[] Types,
        string[] Members, string[] Files, string[] Assemblies, string[] Callbacks, PruneReflection[] Reflection);
    sealed record PruneSpan(string Path, int Start, int End, int Line, int LastLine, bool TopLevel);
    sealed record PruneReflection(string Origin, string Kind, string[] Names, string DerivedFrom, string Reason);
    sealed record PruneLookup(string Origin, string Kind, string Name, string Receiver);

    static partial void RunPrune(string[] args, ref bool handled)
    {
        if (args.Length != 3 || args[2] != "prune")
            return;
        handled = true;
        var request = JsonSerializer.Deserialize<PruneRequest>(File.ReadAllText(args[0]), Json);
        var graph = new PruneGraph(request);
        var compilation = request.Profiles.Select(graph.Analyze).ToArray();
        using var output = File.Create(args[1]);
        JsonSerializer.Serialize(output, new { compilation, plan = graph.Plan() }, Json);
    }

    sealed class PruneNode
    {
        public string Id, Name, Metadata, Assembly, Owner, Kind, Namespace;
        public HashSet<string> Edges = new(StringComparer.Ordinal);
        public HashSet<string> Reasons = new(StringComparer.Ordinal);
        public HashSet<PruneSpan> Spans = new();
        public HashSet<string> Bases = new(StringComparer.Ordinal);
        public HashSet<string> Attributes = new(StringComparer.Ordinal);
        public HashSet<string> BaseNames = new(StringComparer.Ordinal);
    }

    sealed class PruneGraph
    {
        readonly PruneRequest request;
        readonly Dictionary<string, PruneNode> nodes = new(StringComparer.Ordinal);
        readonly HashSet<string> assemblies, scriptFiles, keepFiles, keepAssemblies, callbacks;
        readonly HashSet<PruneLookup> lookups = new();
        readonly Dictionary<string, HashSet<PruneNode>> referencedScripts = new(StringComparer.Ordinal);
        readonly HashSet<string> filesWithOtherContent = new(StringComparer.Ordinal);
        readonly HashSet<string> namespaceUses = new(StringComparer.Ordinal);

        static readonly HashSet<string> UnityMessages = new(StringComparer.Ordinal) {
            "Awake", "Start", "Update", "LateUpdate", "FixedUpdate", "Reset", "Main", "Finalize",
            "OnGUI", "OnDrawGizmos", "OnDrawGizmosSelected", "OnValidate", "OnAnimatorIK", "OnAnimatorMove"
        };
        static readonly HashSet<string> ImplicitMethods = new(StringComparer.Ordinal) {
            "GetEnumerator", "GetAsyncEnumerator", "MoveNext", "MoveNextAsync", "Dispose", "DisposeAsync",
            "GetAwaiter", "GetResult", "Deconstruct", "OnCompleted", "UnsafeOnCompleted", "Add"
        };
        static readonly HashSet<string> EntryAttributes = new(StringComparer.Ordinal) {
            "UnityEngine.RuntimeInitializeOnLoadMethodAttribute", "UnityEditor.InitializeOnLoadAttribute",
            "UnityEditor.InitializeOnLoadMethodAttribute", "UnityEditor.InitializeOnEnterPlayModeAttribute",
            "UnityEditor.MenuItem", "UnityEditor.PostProcessBuildAttribute", "UnityEditor.Callbacks.PostProcessBuildAttribute",
            "UnityEditor.Callbacks.DidReloadScripts", "UnityEditor.Callbacks.PostProcessSceneAttribute",
            "UnityEditor.Callbacks.OnOpenAssetAttribute", "UnityEditor.CustomEditor", "UnityEditor.CustomPropertyDrawer",
            "UnityEngine.ExecuteAlways", "UnityEngine.ExecuteInEditMode", "System.Runtime.CompilerServices.ModuleInitializerAttribute",
            "AOT.MonoPInvokeCallbackAttribute", "System.Runtime.InteropServices.UnmanagedCallersOnlyAttribute",
            "System.Runtime.Serialization.OnSerializingAttribute", "System.Runtime.Serialization.OnSerializedAttribute",
            "System.Runtime.Serialization.OnDeserializingAttribute", "System.Runtime.Serialization.OnDeserializedAttribute"
        };

        public PruneGraph(PruneRequest request)
        {
            this.request = request;
            assemblies = request.Profiles.SelectMany(p => p.Assemblies).Select(a => a.Name).ToHashSet(StringComparer.Ordinal);
            scriptFiles = request.ScriptFiles.ToHashSet(StringComparer.Ordinal);
            keepFiles = request.Files.ToHashSet(StringComparer.Ordinal);
            keepAssemblies = request.Assemblies.ToHashSet(StringComparer.Ordinal);
            callbacks = request.Callbacks.ToHashSet(StringComparer.Ordinal);
        }

        string Key(ISymbol symbol)
        {
            if (symbol is IAliasSymbol alias)
                symbol = alias.Target;
            if (symbol is IMethodSymbol method)
                symbol = method.ReducedFrom ?? (ISymbol)method.AssociatedSymbol ?? method;
            symbol = symbol?.OriginalDefinition;
            if (symbol is ITypeParameterSymbol || symbol?.ContainingAssembly is not { } owner || !assemblies.Contains(owner.Name))
                return null;
            if (symbol.IsImplicitlyDeclared || symbol is IMethodSymbol { MethodKind: not MethodKind.Ordinary and
                not MethodKind.ExplicitInterfaceImplementation and not MethodKind.DeclareMethod })
                symbol = symbol.ContainingType;
            if (symbol?.GetDocumentationCommentId() is { } id)
                return owner.Name + "|" + id;
            return null;
        }

        static bool Has(ISymbol symbol, string name) => symbol.GetAttributes()
            .Any(attribute => attribute.AttributeClass?.ToDisplayString() == name);

        static bool EngineType(INamedTypeSymbol type, string name)
        {
            for (; type != null; type = type.BaseType)
                if (type.ToDisplayString() == name)
                    return true;
            return false;
        }

        static bool HasPreserve(ISymbol symbol) => symbol?.GetAttributes().Any(a => a.AttributeClass?.Name == "PreserveAttribute") == true;

        static bool Serializable(INamedTypeSymbol type) => Has(type, "System.SerializableAttribute");

        static bool SerializerAttribute(ISymbol symbol) => symbol.GetAttributes().Any(attribute =>
        {
            var name = attribute.AttributeClass?.ToDisplayString();
            return name is "UnityEngine.SerializeField" or "UnityEngine.SerializeReference"
                or "System.Runtime.Serialization.DataMemberAttribute"
                || name?.StartsWith("Newtonsoft.Json.Json", StringComparison.Ordinal) == true
                || name?.StartsWith("System.Text.Json.Serialization.Json", StringComparison.Ordinal) == true
                || name?.StartsWith("ProtoBuf.Proto", StringComparison.Ordinal) == true;
        });

        static IEnumerable<ISymbol> Declarations(MemberDeclarationSyntax syntax, SemanticModel model)
        {
            if (syntax is FieldDeclarationSyntax fields)
                return fields.Declaration.Variables.Select(v => model.GetDeclaredSymbol(v));
            if (syntax is BaseTypeDeclarationSyntax or DelegateDeclarationSyntax or MethodDeclarationSyntax or PropertyDeclarationSyntax)
                return new[] { model.GetDeclaredSymbol(syntax) };
            return Array.Empty<ISymbol>();
        }

        public object Analyze(PruneProfile profile)
        {
            var work = Path.Combine(request.Work, profile.Name);
            Directory.CreateDirectory(work);
            var metadata = profile.FrameworkReferences.Concat(profile.Assemblies.SelectMany(a => a.References))
                .Distinct(StringComparer.Ordinal).ToDictionary(path => path, path => MetadataReference.CreateFromFile(path));
            var emitted = new Dictionary<string, EmitResult>(StringComparer.Ordinal);
            var answers = new List<object>();
            foreach (var spec in profile.Assemblies)
            {
                Console.Error.WriteLine($"Prune {profile.Name}: {spec.Name} ({spec.Files.Length} sources)");
                var (parse, options) = CompilerOptions(spec);
                var trees = spec.Files.Select(file => (File: file, Tree: Load(file, parse))).ToArray();
                var refs = profile.FrameworkReferences.Concat(spec.References).Distinct().Select(path => metadata[path]);
                var compilation = CSharpCompilation.Create(spec.Name, trees.Select(row => row.Tree),
                    refs.Concat(spec.Projects.Select(name => emitted[name].Reference).OfType<MetadataReference>()), options);
                var result = Emit(compilation, work, answers.Count, "prune", spec.Projects, emitted);
                emitted.Add(spec.Name, result);
                answers.Add(new { spec.Name, result.Success, result.Errors });
                if (result.Success)
                    foreach (var (file, tree) in trees)
                        Scan(compilation.GetSemanticModel(tree), file, spec.Name);
            }
            return new { profile.Name, Passed = emitted.Values.All(result => result.Success), Assemblies = answers };
        }

        void Scan(SemanticModel model, SourceSpec file, string assembly)
        {
            var tree = model.SyntaxTree;
            var root = (CompilationUnitSyntax)tree.GetRoot();
            var fileId = "file|" + file.Path;
            var editable = file.Logical?.StartsWith("Assets/", StringComparison.Ordinal) == true;
            if (!nodes.TryGetValue(fileId, out var fileNode))
                nodes[fileId] = fileNode = new PruneNode { Id = fileId, Kind = "file" };
            fileNode.Reasons.Add("compilation_unit");
            var text = tree.GetText();
            var bom = text.Encoding.GetPreamble().Length;
            // Convert Roslyn character spans to file bytes once per file, while keeping CRLF and BOM.
            var source = text.ToString();
            int offset = 0, byteOffset = bom;
            var stack = new Stack<(SyntaxNode Syntax, PruneNode[] Owners)>();
            stack.Push((root, new[] { fileNode }));
            var mayDeleteFile = !root.ContainsDirectives && !root.Usings.Any(u => u.GlobalKeyword.RawKind != 0)
                && root.AttributeLists.Count == 0 && root.DescendantNodes().All(n => n is not GlobalStatementSyntax);
            if (!mayDeleteFile && editable)
                filesWithOtherContent.Add(file.Logical);
            while (stack.TryPop(out var row))
            {
                var (syntax, owners) = row;
                if (syntax is MemberDeclarationSyntax declaration)
                {
                    var symbols = Declarations(declaration, model).Where(s => s != null).ToArray();
                    if (symbols.Length != 0)
                    {
                        var (start, end) = EditSpan(declaration, text);
                        byteOffset += Utf8.GetByteCount(source.AsSpan(offset, start - offset));
                        offset = start;
                        var span = new PruneSpan(file.Logical, byteOffset,
                            byteOffset + Utf8.GetByteCount(source.AsSpan(start, end - start)),
                            text.Lines.GetLineFromPosition(start).LineNumber + 1,
                            text.Lines.GetLineFromPosition(end - 1).LineNumber + 1,
                            declaration.Parent is CompilationUnitSyntax or BaseNamespaceDeclarationSyntax);
                        owners = symbols.Select(s => Register(s, span, declaration, assembly, editable)).ToArray();
                        foreach (var owner in owners)
                            foreach (var peer in owners)
                                if (peer != owner)
                                    owner.Edges.Add(peer.Id);
                    }
                    else if (declaration is ConstructorDeclarationSyntax or EventDeclarationSyntax or IndexerDeclarationSyntax
                        && model.GetDeclaredSymbol(declaration) is { } other && HasPreserve(other))
                    {
                        foreach (var owner in owners)
                            owner.Reasons.Add("preserve_attribute");
                    }
                }
                foreach (var child in syntax.ChildNodes().Reverse())
                    stack.Push((child, owners));
                switch (syntax)
                {
                    case UsingDirectiveSyntax directive when directive.Name != null:
                        var target = model.GetSymbolInfo(directive.Name).Symbol;
                        if (target is INamespaceSymbol ns)
                        {
                            namespaceUses.Add(ns.ToDisplayString());
                        }
                        break;
                    case ExpressionSyntax or AttributeSyntax or ConstructorInitializerSyntax:
                        if (syntax is IdentifierNameSyntax && syntax.Parent is NameColonSyntax)
                            break;
                        var info = model.GetSymbolInfo(syntax);
                        Edge(owners, info.Symbol);
                        foreach (var candidate in info.CandidateSymbols)
                            Edge(owners, candidate);
                        if (syntax is ExpressionSyntax expression)
                        {
                            var type = model.GetTypeInfo(expression);
                            if (type.ConvertedType != null && !SymbolEqualityComparer.Default.Equals(type.Type, type.ConvertedType))
                                Edge(owners, model.GetConversion(expression).MethodSymbol);
                        }
                        if (syntax is AwaitExpressionSyntax awaitExpression)
                        {
                            var awaitInfo = model.GetAwaitExpressionInfo(awaitExpression);
                            Edge(owners, awaitInfo.GetAwaiterMethod);
                            Edge(owners, awaitInfo.GetResultMethod);
                            Edge(owners, awaitInfo.IsCompletedProperty);
                        }
                        if (syntax is InvocationExpressionSyntax invocation)
                            Reflection(model, invocation, info.Symbol as IMethodSymbol, owners);
                        if (syntax is MemberAccessExpressionSyntax access &&
                            model.GetTypeInfo(access.Expression).Type?.TypeKind == TypeKind.Dynamic)
                            AddLookup(owners, "member", access.Name.Identifier.ValueText);
                        break;
                    case SubpatternSyntax subpattern when model.GetOperation(subpattern) is IPropertySubpatternOperation property:
                        foreach (var operation in property.Member.DescendantsAndSelf())
                        {
                            if (operation is IPropertyReferenceOperation referencedProperty)
                                Edge(owners, referencedProperty.Property);
                            else if (operation is IFieldReferenceOperation referencedField)
                                Edge(owners, referencedField.Field);
                        }
                        break;
                    case ListPatternSyntax list when model.GetOperation(list) is IListPatternOperation listPattern:
                        Edge(owners, listPattern.LengthSymbol);
                        Edge(owners, listPattern.IndexerSymbol);
                        break;
                    case SlicePatternSyntax slice when model.GetOperation(slice) is ISlicePatternOperation slicePattern:
                        Edge(owners, slicePattern.SliceSymbol);
                        break;
                    case CommonForEachStatementSyntax loop:
                        var each = model.GetForEachStatementInfo(loop);
                        Edge(owners, each.GetEnumeratorMethod);
                        Edge(owners, each.MoveNextMethod);
                        Edge(owners, each.CurrentProperty);
                        Edge(owners, each.DisposeMethod);
                        break;
                }
            }
        }

        static (int, int) EditSpan(MemberDeclarationSyntax syntax, SourceText text)
        {
            var start = syntax.GetLeadingTrivia().FirstOrDefault(t => t.IsKind(SyntaxKind.SingleLineDocumentationCommentTrivia)
                || t.IsKind(SyntaxKind.MultiLineDocumentationCommentTrivia));
            int first = start.RawKind == 0 ? syntax.SpanStart : start.SpanStart;
            var firstLine = text.Lines.GetLineFromPosition(first);
            var lastLine = text.Lines.GetLineFromPosition(syntax.Span.End - 1);
            if (string.IsNullOrWhiteSpace(text.ToString(TextSpan.FromBounds(firstLine.Start, first)))
                && string.IsNullOrWhiteSpace(text.ToString(TextSpan.FromBounds(syntax.Span.End, lastLine.End))))
                return (firstLine.Start, lastLine.EndIncludingLineBreak);
            return (first, syntax.Span.End);
        }

        PruneNode Register(ISymbol symbol, PruneSpan span, MemberDeclarationSyntax declaration, string assembly,
            bool editable)
        {
            var id = Key(symbol) ?? throw new InvalidDataException($"Cannot identify {symbol} at {span.Path}:{span.Line}");
            if (!nodes.TryGetValue(id, out var node))
            {
                var type = symbol as INamedTypeSymbol;
                nodes[id] = node = new PruneNode { Id = id, Name = symbol.Name, Assembly = assembly,
                    Owner = Key(symbol.ContainingType), Kind = type != null ? "type" : symbol.Kind.ToString().ToLowerInvariant(),
                    Metadata = type == null ? null : PruneMetadataName(type), Namespace = symbol.ContainingNamespace?.ToDisplayString() };
            }
            if (editable)
                node.Spans.Add(span);
            else
                node.Reasons.Add("outside_edit_scope");
            if (node.Owner != null)
                node.Edges.Add(node.Owner);
            if (!editable || keepFiles.Contains(span.Path) || keepAssemblies.Contains(assembly))
                node.Reasons.Add("retained_file_or_assembly");
            if (declaration.ContainsDirectives || declaration.GetLeadingTrivia().Any(t => t.IsDirective) || declaration
                .GetTrailingTrivia().Any(t => t.IsDirective))
                node.Reasons.Add("conditional_or_directive");
            if (HasPreserve(symbol) || HasPreserve(symbol.ContainingAssembly))
                node.Reasons.Add("preserve_attribute");
            if (symbol.GetAttributes().Any(a => EntryAttributes.Contains(a.AttributeClass?.ToDisplayString() ?? "")))
                node.Reasons.Add("runtime_or_editor_attribute");
            if (symbol is INamedTypeSymbol named)
            {
                if (span.Path != null && scriptFiles.Contains(span.Path) && span.TopLevel)
                {
                    if (!referencedScripts.TryGetValue(span.Path, out var possible))
                        referencedScripts[span.Path] = possible = new();
                    possible.Add(node);
                }
                foreach (var attribute in named.GetAttributes())
                    if (attribute.AttributeClass != null)
                        node.Attributes.Add(PruneMetadataName(attribute.AttributeClass.OriginalDefinition));
                if (Serializable(named) || SerializerAttribute(named))
                    node.Reasons.Add("serializable_type");
                for (var baseType = named.BaseType; baseType != null; baseType = baseType.BaseType)
                {
                    node.BaseNames.Add(PruneMetadataName(baseType.OriginalDefinition));
                    if (Key(baseType) is { } baseId)
                        node.Bases.Add(baseId);
                }
                foreach (var iface in named.AllInterfaces)
                {
                    node.BaseNames.Add(PruneMetadataName(iface.OriginalDefinition));
                    if (Key(iface) is { } interfaceId)
                        node.Bases.Add(interfaceId);
                }
                foreach (var iface in named.AllInterfaces)
                    foreach (var member in iface.GetMembers())
                        if (named.FindImplementationForInterfaceMember(member) is { } impl && Key(impl) is { } implemented)
                            node.Edges.Add(implemented);
                foreach (var member in named.GetMembers())
                {
                    if (member is IFieldSymbol { AssociatedSymbol: IPropertySymbol property } && SerializerAttribute(member)
                        && Key(property) is { } backingProperty)
                        node.Edges.Add(backingProperty);
                    if (RequiredMember(member, named) && Key(member) is { } required)
                        node.Edges.Add(required);
                }
            }
            else if (callbacks.Contains(symbol.Name))
                node.Reasons.Add("unity_serialized_callback");
            return node;
        }

        static string PruneMetadataName(INamedTypeSymbol type)
        {
            if (type.ContainingType != null)
                return PruneMetadataName(type.ContainingType) + "+" + type.MetadataName;
            return type.ContainingNamespace.IsGlobalNamespace ? type.MetadataName
                : type.ContainingNamespace.ToDisplayString() + "." + type.MetadataName;
        }

        bool RequiredMember(ISymbol symbol, INamedTypeSymbol type)
        {
            if (SerializerAttribute(symbol) || symbol.IsOverride || symbol.IsAbstract || symbol.IsVirtual
                || callbacks.Contains(symbol.Name))
                return true;
            if (symbol is IFieldSymbol field)
            {
                // Initializers may execute even when nobody reads the field. Keep their order and effects.
                if (!field.IsConst && field.DeclaringSyntaxReferences.Any(r => r.GetSyntax() is VariableDeclaratorSyntax { Initializer: not null }))
                    return true;
                if (!field.IsStatic && !field.IsConst && !Has(field, "System.NonSerializedAttribute")
                    && (Serializable(type) || field.DeclaredAccessibility == Accessibility.Public && EngineType(type, "UnityEngine.Object")))
                    return true;
                if (type.TypeKind == TypeKind.Struct && !field.IsStatic && !field.IsConst)
                    return true;
            }
            if (symbol is IPropertySymbol property)
            {
                if (property.DeclaringSyntaxReferences.Any(r => r.GetSyntax() is PropertyDeclarationSyntax { Initializer: not null }))
                    return true;
                if (Serializable(type) && property.DeclaredAccessibility == Accessibility.Public)
                    return true;
            }
            if (symbol is IMethodSymbol && (ImplicitMethods.Contains(symbol.Name) ||
                (UnityMessages.Contains(symbol.Name) || symbol.Name.StartsWith("On", StringComparison.Ordinal)) &&
                (EngineType(type, "UnityEngine.Object") || EngineType(type, "UnityEditor.AssetPostprocessor")
                || EngineType(type, "UnityEditor.AssetModificationProcessor") || type.AllInterfaces.Any(i => i.ContainingNamespace.ToDisplayString()
                    .StartsWith("UnityEngine.EventSystems", StringComparison.Ordinal)))))
                return true;
            return symbol is IPropertySymbol { Name: "IsCompleted" or "Current" };
        }

        void Edge(PruneNode[] from, ISymbol symbol)
        {
            if (symbol is INamedTypeSymbol named)
                foreach (var argument in named.TypeArguments)
                    if (argument.TypeKind != TypeKind.TypeParameter)
                        Edge(from, argument);
            if (symbol is IArrayTypeSymbol array)
                Edge(from, array.ElementType);
            if (Key(symbol) is not { } target)
                return;
            foreach (var item in from)
                if (item.Id != target)
                    item.Edges.Add(target);
        }

        void AddLookup(PruneNode[] from, string kind, string value, string receiver = null)
        {
            foreach (var owner in from)
                lookups.Add(new PruneLookup(owner.Id, kind, value, receiver));
        }

        string Receiver(SemanticModel model, ExpressionSyntax expression)
        {
            if (expression is TypeOfExpressionSyntax typeOf)
                return Key(model.GetTypeInfo(typeOf.Type).Type);
            if (expression is InvocationExpressionSyntax { Expression: MemberAccessExpressionSyntax access } invocation
                && access.Name.Identifier.ValueText == "GetType" && invocation.ArgumentList.Arguments.Count == 0)
                return Key(model.GetTypeInfo(access.Expression).Type);
            return null;
        }

        void Reflection(SemanticModel model, InvocationExpressionSyntax call, IMethodSymbol method, PruneNode[] owners)
        {
            if (method == null || call.ArgumentList.Arguments.Count == 0 && call.Expression is not MemberAccessExpressionSyntax)
                return;
            var name = method.Name;
            var owner = method.ContainingType.ToDisplayString();
            var arguments = call.ArgumentList.Arguments;
            string Value(int index) => index < arguments.Count && model.GetConstantValue(arguments[index].Expression) is
                { HasValue: true, Value: string value } ? value.Trim() : null;
            var expression = (call.Expression as MemberAccessExpressionSyntax)?.Expression;
            if (name == "GetType" && owner is "System.Type" or "System.Reflection.Assembly" or "System.Reflection.Module"
                || name == "CreateInstance" && owner is "System.Activator" or "System.Reflection.Assembly" && method.Parameters
                    .FirstOrDefault()?.Type.SpecialType == SpecialType.System_String)
            {
                AddLookup(owners, "type", Value(owner == "System.Activator" && arguments.Count > 1 ? 1 : 0));
                return;
            }
            if (owner is "System.Reflection.Assembly" or "System.Reflection.Module" && name is "GetTypes" or "GetExportedTypes")
            {
                AddLookup(owners, "type", null);
                return;
            }
            if (owner == "UnityEditor.TypeCache" && name is "GetTypesDerivedFrom" or "GetTypesWithAttribute")
            {
                var target = method.TypeArguments.FirstOrDefault() ?? (arguments.FirstOrDefault()?.Expression
                    is TypeOfExpressionSyntax typeOf ? model.GetTypeInfo(typeOf.Type).Type : null);
                if (target is INamedTypeSymbol named)
                    AddLookup(owners, name == "GetTypesDerivedFrom" ? "derived" : "attribute",
                        PruneMetadataName(named.OriginalDefinition));
                else
                    AddLookup(owners, "type", null);
                return;
            }
            if (owner == "System.Delegate" && name == "CreateDelegate")
            {
                for (int index = 0; index < method.Parameters.Length; ++index)
                    if (method.Parameters[index].Type.SpecialType == SpecialType.System_String)
                        AddLookup(owners, "method", Value(index));
            }
            if (owner is "System.Type" or "System.Reflection.TypeInfo")
            {
                string kind = name switch {
                    "GetMethod" or "GetMethods" or "GetDeclaredMethod" or "GetDeclaredMethods" => "method",
                    "GetField" or "GetFields" or "GetDeclaredField" => "field",
                    "GetProperty" or "GetProperties" or "GetDeclaredProperty" => "property",
                    "GetMember" or "GetMembers" or "InvokeMember" => "member",
                    "GetNestedType" or "GetNestedTypes" => "nested",
                    _ => null
                };
                if (kind != null)
                    AddLookup(owners, kind, Value(0), expression == null ? null : Receiver(model, expression));
                return;
            }
            if (owner is "UnityEngine.MonoBehaviour" or "UnityEngine.Component" or "UnityEngine.GameObject"
                && method.Parameters.FirstOrDefault()?.Type.SpecialType == SpecialType.System_String)
            {
                if (name is "AddComponent" or "GetComponent" or "StartCoroutine" or "StopCoroutine" or "SendMessage"
                    or "SendMessageUpwards" or "BroadcastMessage" or "Invoke" or "InvokeRepeating" or "CancelInvoke" or "IsInvoking")
                    AddLookup(owners, name is "AddComponent" or "GetComponent" ? "type" : "method", Value(0));
            }
            if (owner.StartsWith("Newtonsoft.Json.", StringComparison.Ordinal) || owner == "System.Text.Json.JsonSerializer"
                || owner == "UnityEngine.JsonUtility")
            {
                foreach (var type in method.TypeArguments)
                    if (Key(type) is { } id)
                        AddLookup(owners, "serialized", null, id);
                foreach (var argument in arguments)
                {
                    var expressionType = argument.Expression is TypeOfExpressionSyntax typeOf ? model.GetTypeInfo(typeOf.Type).Type
                        : name is "ToJson" or "Serialize" or "SerializeObject" ? model.GetTypeInfo(argument.Expression).Type : null;
                    if (Key(expressionType) is { } id)
                        AddLookup(owners, "serialized", null, id);
                }
            }
        }

        public object Plan()
        {
            var types = nodes.Values.Where(n => n.Kind == "type").ToArray();
            var byName = nodes.Values.Where(n => n.Name != null).ToLookup(n => n.Name, StringComparer.OrdinalIgnoreCase);
            var byOwner = nodes.Values.Where(n => n.Owner != null).ToLookup(n => n.Owner, StringComparer.Ordinal);
            var pending = new Queue<string>();
            var reached = new HashSet<string>(StringComparer.Ordinal);
            void Root(PruneNode node, string reason)
            {
                node.Reasons.Add(reason);
                pending.Enqueue(node.Id);
            }
            foreach (var (path, candidates) in referencedScripts)
            {
                var matches = candidates.Where(n => n.Name == Path.GetFileNameWithoutExtension(path)).ToArray();
                foreach (var type in matches.Length == 0 ? candidates.AsEnumerable() : matches)
                    Root(type, "unity_script_guid");
            }
            var unusedKeep = new List<string>();
            foreach (var keep in request.Types)
            {
                var matched = types.Where(n => (keep.Assembly == null || n.Assembly == keep.Assembly) &&
                    (MatchesPruneType(n.Name, keep.Name) || MatchesPruneType(n.Metadata, keep.Name)
                        || MatchesPruneType(n.Metadata.Replace('+', '.'), keep.Name))).ToArray();
                if (matched.Length == 0)
                    unusedKeep.Add((keep.Assembly ?? "*") + "|" + keep.Name);
                foreach (var type in matched)
                {
                    Root(type, "named_type_root");
                    if (keep.Members)
                        foreach (var member in byOwner[type.Id])
                            Root(member, "named_type_members");
                }
            }
            foreach (var id in request.Members)
                if (nodes.TryGetValue(id, out var node))
                    Root(node, "keep_member");
                else
                    unusedKeep.Add(id);
            foreach (var node in nodes.Values.Where(n => n.Reasons.Count > 0))
                pending.Enqueue(node.Id);
            var restrictions = request.Reflection.ToDictionary(r => (r.Origin, r.Kind));
            var usedRestrictions = new HashSet<PruneReflection>();
            var reviewedTargets = new Dictionary<PruneReflection, string[]>();
            foreach (var rule in restrictions.Values)
            {
                if (!lookups.Any(l => l.Origin == rule.Origin && l.Kind == rule.Kind && l.Name == null))
                {
                    unusedKeep.Add(rule.Origin + "|" + rule.Kind);
                    continue;
                }
                if (rule.DerivedFrom != null)
                {
                    var bases = types.Where(t => t.Metadata == rule.DerivedFrom).Select(t => t.Id).ToHashSet();
                    if (bases.Count == 0)
                        unusedKeep.Add(rule.Origin + "|" + rule.Kind);
                    reviewedTargets[rule] = types.Where(t => t.Bases.Overlaps(bases)).Select(t => t.Id).ToArray();
                }
                else if (rule.Kind == "type")
                    reviewedTargets[rule] = types.Where(t => rule.Names.Any(name => t.Metadata == name || t.Name == name)).Select(t => t.Id).ToArray();
                else
                    reviewedTargets[rule] = rule.Names.SelectMany(name => byName[name])
                        .Where(n => n.Kind == rule.Kind || rule.Kind == "member" && n.Kind != "type" || rule.Kind == "nested" && n.Kind == "type").Select(n => n.Id).Distinct().ToArray();
            }
            var byOrigin = lookups.ToLookup(l => l.Origin);
            var reachableLookups = new HashSet<PruneLookup>();
            var deferred = new HashSet<PruneLookup>();
            var reachedTypes = new HashSet<string>(StringComparer.Ordinal);
            void ApplyLookup(PruneLookup lookup, IEnumerable<PruneNode> candidates)
            {
                foreach (var target in candidates)
                {
                    if (lookup.Kind == "type" || lookup.Receiver != null)
                        pending.Enqueue(target.Id);
                    else if (target.Owner != null && reached.Contains(target.Owner))
                        pending.Enqueue(target.Id);
                }
            }
            void Drain()
            {
                while (pending.TryDequeue(out var id))
                {
                    if (!nodes.TryGetValue(id, out var node) || !reached.Add(id))
                        continue;
                    if (node.Kind == "type")
                    {
                        reachedTypes.Add(id);
                        foreach (var lookup in deferred)
                            ApplyLookup(lookup, Candidates(lookup, byOwner[id], nodes));
                    }
                    foreach (var edge in node.Edges)
                        pending.Enqueue(edge);
                    foreach (var lookup in byOrigin[id])
                    {
                        reachableLookups.Add(lookup);
                        if (lookup.Name == null && restrictions.TryGetValue((lookup.Origin, lookup.Kind), out var restriction)
                            && reviewedTargets.TryGetValue(restriction, out var targets))
                        {
                            usedRestrictions.Add(restriction);
                            foreach (var target in targets)
                                pending.Enqueue(target);
                            continue;
                        }
                        if (lookup.Kind is "type" or "derived" or "attribute")
                        {
                            foreach (var target in Candidates(lookup, types, nodes))
                                pending.Enqueue(target.Id);
                            continue;
                        }
                        if (lookup.Receiver == null && lookup.Name == null)
                        {
                            deferred.Add(lookup);
                            ApplyLookup(lookup, Candidates(lookup, reachedTypes.SelectMany(t => byOwner[t]), nodes));
                            continue;
                        }
                        var candidates = lookup.Name == null && lookup.Receiver != null
                            ? types.Where(t => t.Id == lookup.Receiver || t.Bases.Contains(lookup.Receiver) ||
                                nodes.GetValueOrDefault(lookup.Receiver)?.Bases.Contains(t.Id) == true).SelectMany(t => byOwner[t.Id])
                            : lookup.Name != null ? byName[lookup.Name] : Enumerable.Empty<PruneNode>();
                        if (lookup.Receiver == null)
                            deferred.Add(lookup);
                        ApplyLookup(lookup, Candidates(lookup, candidates, nodes));
                    }
                }
            }
            Drain();
            // C# also requires reachable namespace names in using directives, even when the import is unused.
            // Keep one carrier when no surviving editable declaration contributes the namespace.
            var namespaceCarriers = new List<string>();
            foreach (var group in types.Where(n => n.Namespace != null && namespaceUses.Contains(n.Namespace))
                .GroupBy(n => n.Namespace).OrderBy(g => g.Key, StringComparer.Ordinal))
            {
                if (group.Any(n => reached.Contains(n.Id)))
                    continue;
                var carrier = group.OrderBy(n => n.Edges.Count).ThenBy(n => n.Id, StringComparer.Ordinal).First();
                namespaceCarriers.Add(carrier.Id);
                pending.Enqueue(carrier.Id);
            }
            Drain();
            var removed = nodes.Values.Where(n => n.Spans.Count > 0 && !reached.Contains(n.Id)).OrderBy(n => n.Id, StringComparer.Ordinal)
                .Select(n => new { n.Id, n.Kind, n.Assembly, n.Owner, Reason = "unreachable_in_both_profiles",
                    Spans = n.Spans.OrderBy(s => s.Path, StringComparer.Ordinal).ThenBy(s => s.Start).ToArray() }).ToArray();
            var topLevel = nodes.Values.SelectMany(n => n.Spans.Where(s => s.TopLevel).Select(s => (Node: n, Span: s)))
                .GroupBy(row => row.Span.Path).Where(g => !filesWithOtherContent.Contains(g.Key) && g.All(row => !reached.Contains(row.Node.Id)))
                .Select(g => g.Key).Order(StringComparer.Ordinal).ToArray();
            return new { removed, files = topLevel, namespaceCarriers,
                unusedKeep = unusedKeep.Order(StringComparer.Ordinal), types = types.Length, reachable = reached.Count,
                roots = nodes.Values.SelectMany(n => n.Reasons.Where(r => r != "compilation_unit").Select(reason => (n, reason)))
                    .GroupBy(row => row.reason).ToDictionary(g => g.Key, g => g.Count()),
                reviewedReflection = usedRestrictions.OrderBy(r => r.Origin, StringComparer.Ordinal).ThenBy(r => r.Kind, StringComparer.Ordinal)
                    .Select(r => new { r.Origin, r.Kind, r.Reason, Targets = reviewedTargets[r].Length }).ToArray(),
                unresolvedReflection = reachableLookups.Where(l => l.Name == null && !restrictions.ContainsKey((l.Origin, l.Kind)))
                    .OrderBy(l => l.Origin, StringComparer.Ordinal).ThenBy(l => l.Kind, StringComparer.Ordinal).ThenBy(l => l.Receiver, StringComparer.Ordinal),
                reflection = reachableLookups.GroupBy(l => (l.Kind, Named: l.Name != null, Scoped: l.Receiver != null))
                    .Select(g => new { g.Key.Kind, g.Key.Named, g.Key.Scoped, Count = g.Count() }).ToArray() };
        }

        static bool MatchesPruneType(string name, string pattern) => pattern.Contains('*')
            ? System.Text.RegularExpressions.Regex.IsMatch(name, "^" + System.Text.RegularExpressions.Regex.Escape(pattern).Replace("\\*", ".*") + "$")
            : name == pattern;

        static IEnumerable<PruneNode> Candidates(PruneLookup lookup, IEnumerable<PruneNode> candidates,
            Dictionary<string, PruneNode> nodes)
        {
            if (lookup.Kind == "derived")
                return candidates.Where(n => n.BaseNames.Contains(lookup.Name));
            if (lookup.Kind == "attribute")
                return candidates.Where(n => n.Attributes.Contains(lookup.Name));
            if (lookup.Kind == "type")
            {
                if (lookup.Name == null)
                    return candidates;
                var names = lookup.Name.Replace('/', '+').Split(new[] { '[', ']', ',', '&', '*' }, StringSplitOptions.TrimEntries)
                    .ToHashSet(StringComparer.OrdinalIgnoreCase);
                return candidates.Where(n => names.Contains(n.Name) || names.Contains(n.Metadata) || names.Contains(n.Metadata.Replace('+', '.')));
            }
            return candidates.Where(n => n.Owner != null && (lookup.Kind == "member" && n.Kind != "type"
                || lookup.Kind == "serialized" && n.Kind is "property" or "field"
                || lookup.Kind == "nested" && n.Kind == "type" || lookup.Kind == n.Kind)
                && (lookup.Name == null || string.Equals(lookup.Name, n.Name, StringComparison.OrdinalIgnoreCase))
                && (lookup.Receiver == null || n.Owner == lookup.Receiver || nodes.TryGetValue(n.Owner, out var owner) && owner.Bases.Contains(lookup.Receiver)
                    || nodes.TryGetValue(lookup.Receiver, out var receiver) && receiver.Bases.Contains(n.Owner)));
        }
    }
}
