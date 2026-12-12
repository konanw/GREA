using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static partial class GreaRewriteDelift
{
    sealed record LayerCodecRule(string Interface, string TypePattern);
    sealed record LayerRewriteOptions(string[] Sources, LayerCodecRule[] Codecs, string[] Numeric, string[] FrameworkReferences);
    sealed record LayerTextEdit(int Start, int End, string Text, int Order = 0);
    sealed record LayerCodecMethod(int Start, int End, string Name, LayerTextEdit[] Edits);
    sealed record LayerCall(string Key, string Path, string Sha256, LayerTextEdit[] Edits);
    sealed record LayerHold(string Key, string Path, string Reason);
    sealed record LayerCodec(string Key, string Assembly, string Path, string Sha256, string Codec,
        int ClassStart, int ClassEnd, int BaseStart, int BaseEnd, string Header, LayerCodecMethod[] Methods);
    sealed record LayerNumeric(string Key, string Name, string Assembly, string Path, string Sha256, int Lines,
        string Bindings, LayerTextEdit[] Edits, string Reason);

    sealed class LayerTransforms
    {
        const string Receiver = "__greaCodecValue";
        readonly HashSet<string> sources;
        readonly Dictionary<string, Regex[]> contracts;
        readonly HashSet<string> numeric;
        readonly HashSet<string> frameworkPaths;
        readonly HashSet<string> methodNames = new(StringComparer.Ordinal);
        readonly Dictionary<string, LayerCodec> codecs = new(StringComparer.Ordinal);
        readonly List<LayerNumeric> numerics = new();
        readonly HashSet<LayerHold> holds = new();
        readonly HashSet<(string Key, string Assembly)> numericUses = new();
        readonly List<LayerCall> calls = new();

        public LayerTransforms(LayerRewriteOptions options)
        {
            sources = options.Sources.ToHashSet(StringComparer.Ordinal);
            numeric = options.Numeric.ToHashSet(StringComparer.Ordinal);
            frameworkPaths = options.FrameworkReferences.ToHashSet(StringComparer.Ordinal);
            contracts = options.Codecs.GroupBy(rule => rule.Interface).ToDictionary(group => group.Key,
                group => group.Select(rule => new Regex(@"\A(?:" + rule.TypePattern + @")\z",
                    RegexOptions.CultureInvariant, TimeSpan.FromSeconds(2))).ToArray(), StringComparer.Ordinal);
        }

        static string Key(INamedTypeSymbol type) => type.ContainingAssembly.Name + "::" + MetadataName(type.OriginalDefinition);
        static string Qualified(INamedTypeSymbol type) => type.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat);
        static LayerTextEdit Edit(SyntaxNode node, string text) => new(node.SpanStart, node.Span.End, text);
        static LayerTextEdit Insert(int start, string text, int order = 0) => new(start, start, text, order);

        public object Evidence() => new
        {
            codecs = codecs.Values.OrderBy(row => row.Key, StringComparer.Ordinal),
            holds = holds.OrderBy(row => row.Key, StringComparer.Ordinal).ThenBy(row => row.Path, StringComparer.Ordinal)
                .ThenBy(row => row.Reason, StringComparer.Ordinal),
            numeric = numerics.OrderBy(row => row.Key, StringComparer.Ordinal),
            numericUses = numericUses.OrderBy(row => row.Key, StringComparer.Ordinal)
                .ThenBy(row => row.Assembly, StringComparer.Ordinal).Select(row => new { row.Key, row.Assembly }),
            calls
        };

        public void Observe(CSharpCompilation compilation, (SourceSpec Spec, SyntaxTree Tree)[] inputs)
        {
            if (sources.Contains(compilation.AssemblyName))
            {
                var framework = compilation.References.Where(reference => frameworkPaths.Contains(reference.Display))
                    .Select(reference => compilation.GetAssemblyOrModuleSymbol(reference)).OfType<IAssemblySymbol>()
                    .Select(assembly => assembly.Identity).ToHashSet();
                framework.Add(compilation.GetSpecialType(SpecialType.System_Object).ContainingAssembly.Identity);
                foreach (var (file, tree) in inputs)
                {
                    var root = (CompilationUnitSyntax)tree.GetRoot();
                    var model = compilation.GetSemanticModel(tree);
                    foreach (var declaration in TopLevel(root).OfType<ClassDeclarationSyntax>())
                    {
                        var symbol = (INamedTypeSymbol)model.GetDeclaredSymbol(declaration);
                        var name = MetadataName(symbol);
                        if (numeric.Contains(name))
                            numerics.Add(ReadNumeric(file, root, model, declaration, symbol, framework));
                        if (!symbol.Interfaces.Any(type => contracts.TryGetValue(Key(type), out var patterns)
                            && patterns.Any(pattern => pattern.IsMatch(name))))
                            continue;
                        var codec = ReadCodec(file, root, model, declaration, symbol);
                        if (codec != null)
                        {
                            codecs.Add(codec.Key, codec);
                            methodNames.UnionWith(codec.Methods.Select(method => method.Name));
                        }
                    }
                }
            }

            if (codecs.Count == 0 && numeric.Count == 0)
                return;
            var numericNames = numeric.Select(name => name.Split('.').Last()).ToHashSet(StringComparer.Ordinal);
            foreach (var (file, tree) in inputs)
            {
                var model = compilation.GetSemanticModel(tree);
                ObserveUses(file, model, (CompilationUnitSyntax)tree.GetRoot(), numericNames);
            }
        }

        static IEnumerable<MemberDeclarationSyntax> TopLevel(SyntaxNode root) =>
            root.ChildNodes().OfType<MemberDeclarationSyntax>().SelectMany(member => member is BaseNamespaceDeclarationSyntax ns
                ? TopLevel(ns) : new[] { member });

        static bool SingleClass(CompilationUnitSyntax root, ClassDeclarationSyntax declaration, INamedTypeSymbol symbol) =>
            !root.ContainsDirectives && root.AttributeLists.Count == 0 && root.Externs.Count == 0
            && root.Usings.All(usingNode => usingNode.GlobalKeyword.RawKind == 0)
            && TopLevel(root).Take(2).SequenceEqual(new[] { declaration })
            && symbol.Arity == 0 && symbol.DeclaringSyntaxReferences.Length == 1 && !symbol.IsFileLocal;

        LayerCodec ReadCodec(SourceSpec file, CompilationUnitSyntax root, SemanticModel model,
            ClassDeclarationSyntax declaration, INamedTypeSymbol symbol)
        {
            var key = Key(symbol);
            var path = file.Logical ?? file.Path;
            LayerCodec Hold(string reason)
            {
                holds.Add(new(key, path, reason));
                return null;
            }
            if (file.Logical == null || !file.Logical.StartsWith("Assets/", StringComparison.Ordinal)
                || !SingleClass(root, declaration, symbol) || symbol.IsAbstract || declaration.BaseList?.Types.Count != 1
                || symbol.Interfaces.Length != 1 || symbol.Interfaces[0].AllInterfaces.Length != 0
                || symbol.BaseType.SpecialType != SpecialType.System_Object)
                return Hold("unsupported_data_declaration");
            var contract = symbol.Interfaces[0].GetMembers();
            if (contract.Length == 0 || contract.Any(member => member is not IMethodSymbol { MethodKind: MethodKind.Ordinary, IsStatic: false }))
                return Hold("unsupported_codec_interface");
            var implementations = contract.Select(symbol.FindImplementationForInterfaceMember).OfType<IMethodSymbol>()
                .ToHashSet(SymbolEqualityComparer.Default);
            if (implementations.Count != contract.Length)
                return Hold("unsupported_codec_implementation");

            var codecName = symbol.Name + "Codec";
            var codecMetadata = (symbol.ContainingNamespace.IsGlobalNamespace ? "" : symbol.ContainingNamespace.ToDisplayString() + ".") + codecName;
            if (model.Compilation.GetTypeByMetadataName(codecMetadata) != null
                || declaration.DescendantTokens().Any(token => token.ValueText == Receiver))
                return Hold("codec_name_collision");
            var qualifiedCodec = Qualified(symbol) + "Codec";
            var methods = new List<LayerCodecMethod>();
            foreach (var member in declaration.Members)
            {
                if (member is FieldDeclarationSyntax or ConstructorDeclarationSyntax)
                    continue;
                if (member is not MethodDeclarationSyntax method || model.GetDeclaredSymbol(method) is not IMethodSymbol methodSymbol
                    || !implementations.Contains(methodSymbol) || method.ExplicitInterfaceSpecifier != null
                    || method.AttributeLists.Count != 0 || methodSymbol.IsGenericMethod || methodSymbol.IsVirtual
                    || methodSymbol.IsAsync || methodSymbol.IsExtern || methodSymbol.DeclaredAccessibility != Accessibility.Public
                    || method.Modifiers.Any(token => !token.IsKind(SyntaxKind.PublicKeyword) && !token.IsKind(SyntaxKind.UnsafeKeyword))
                    || method.DescendantNodes().Any(node => node is BaseExpressionSyntax or LocalFunctionStatementSyntax
                        or AnonymousFunctionExpressionSyntax or YieldStatementSyntax))
                    return Hold("unsupported_codec_member");
                var edits = new List<LayerTextEdit>
                {
                    Insert(method.Modifiers.First().Span.End, " static"),
                    Insert(method.ParameterList.OpenParenToken.Span.End,
                        Qualified(symbol) + " " + Receiver + (method.ParameterList.Parameters.Count == 0 ? "" : ", "))
                };
                var guard = "if (" + Receiver + " is null) throw new global::System.NullReferenceException(); ";
                if (method.Body != null)
                    edits.Add(Insert(method.Body.OpenBraceToken.Span.End, " " + guard));
                else if (method.ExpressionBody != null && !methodSymbol.ReturnsByRef && !methodSymbol.ReturnsByRefReadonly)
                {
                    var arrow = method.ExpressionBody.ArrowToken.Span;
                    bool throws = method.ExpressionBody.Expression is ThrowExpressionSyntax;
                    edits.Add(new(arrow.Start, arrow.End, "{ " + guard + (methodSymbol.ReturnsVoid || throws ? "" : "return ")));
                    edits.Add(Insert(method.SemicolonToken.Span.End, " }"));
                }
                else
                    return Hold("unsupported_codec_body");

                foreach (var node in method.DescendantNodes())
                {
                    if (node is InvocationExpressionSyntax invocation
                        && model.GetSymbolInfo(invocation).Symbol is IMethodSymbol invoked
                        && invoked.Parameters.Any(HasCallerInformation))
                        return Hold("codec_caller_information");
                    if (node is ThisExpressionSyntax)
                        edits.Add(Edit(node, Receiver));
                    if (node is not SimpleNameSyntax name || model.GetSymbolInfo(name).Symbol is not ISymbol bound
                        || !SymbolEqualityComparer.Default.Equals(bound.ContainingType, symbol))
                        continue;
                    if (bound is IFieldSymbol)
                    {
                        if (bound.DeclaredAccessibility is not (Accessibility.Public or Accessibility.Internal))
                            return Hold("inaccessible_data_field");
                        if (name.Parent is not MemberAccessExpressionSyntax access || access.Name != name)
                            edits.Add(Insert(name.SpanStart, bound.IsStatic ? Qualified(symbol) + "." : Receiver + "."));
                    }
                    if (bound is IMethodSymbol target && !implementations.Contains(target))
                        return Hold("unsupported_data_method");
                }
                methods.Add(new(method.SpanStart, method.Span.End, methodSymbol.Name, edits.ToArray()));
            }
            return new(key, symbol.ContainingAssembly.Name, path, LayerSha(root.SyntaxTree.GetText()), qualifiedCodec,
                declaration.SpanStart, declaration.Span.End, declaration.BaseList.SpanStart, declaration.BaseList.Span.End,
                (symbol.DeclaredAccessibility == Accessibility.Public ? "public" : "internal") + " static class " + codecName,
                methods.ToArray());
        }

        static bool HasCallerInformation(IParameterSymbol parameter) => parameter.GetAttributes().Any(attribute =>
            attribute.AttributeClass?.ToDisplayString() is "System.Runtime.CompilerServices.CallerArgumentExpressionAttribute"
                or "System.Runtime.CompilerServices.CallerFilePathAttribute"
                or "System.Runtime.CompilerServices.CallerLineNumberAttribute"
                or "System.Runtime.CompilerServices.CallerMemberNameAttribute");

        static IEnumerable<INamedTypeSymbol> TypeParts(ITypeSymbol type)
        {
            if (type is INamedTypeSymbol named)
            {
                yield return named;
                foreach (var argument in named.TypeArguments.SelectMany(TypeParts))
                    yield return argument;
            }
            if (type is IArrayTypeSymbol array)
                foreach (var element in TypeParts(array.ElementType))
                    yield return element;
        }

        LayerNumeric ReadNumeric(SourceSpec file, CompilationUnitSyntax root, SemanticModel model,
            ClassDeclarationSyntax declaration, INamedTypeSymbol symbol, HashSet<AssemblyIdentity> framework)
        {
            var edits = new List<LayerTextEdit>();
            var bindings = new SortedSet<string>(StringComparer.Ordinal);
            string reason = null;
            if (file.Logical == null || !file.Logical.StartsWith("Assets/", StringComparison.Ordinal)
                || !SingleClass(root, declaration, symbol) || !symbol.IsStatic || declaration.AttributeLists.Count != 0
                || symbol.DeclaredAccessibility is not (Accessibility.Internal or Accessibility.Public)
                || declaration.Members.Any(member => member is not MethodDeclarationSyntax
                    && (member is not FieldDeclarationSyntax field || !field.Modifiers.Any(SyntaxKind.ConstKeyword))))
                reason = "unsupported_numeric_declaration";
            foreach (var node in declaration.DescendantNodes().OfType<SimpleNameSyntax>())
            {
                var bound = model.GetSymbolInfo(node).Symbol;
                var assembly = bound?.ContainingAssembly;
                if (assembly == null || SymbolEqualityComparer.Default.Equals(bound, symbol)
                    || SymbolEqualityComparer.Default.Equals(bound.ContainingType, symbol))
                    continue;
                if (!framework.Contains(assembly.Identity))
                    reason ??= "non_framework_numeric_dependency";
                bindings.Add(assembly.Identity + "::" + bound.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat));
            }

            void Export(SyntaxTokenList modifiers)
            {
                var token = modifiers.FirstOrDefault(t => t.IsKind(SyntaxKind.InternalKeyword));
                if (token.RawKind != 0)
                    edits.Add(new(token.SpanStart, token.Span.End, "public"));
            }

            Export(declaration.Modifiers);
            if (!declaration.Modifiers.Any(SyntaxKind.InternalKeyword) && !declaration.Modifiers.Any(SyntaxKind.PublicKeyword))
                edits.Add(Insert(declaration.Modifiers[0].SpanStart, "public "));
            foreach (var member in declaration.Members)
            {
                if (member is MethodDeclarationSyntax method)
                    Export(method.Modifiers);
                if (member is FieldDeclarationSyntax field)
                    Export(field.Modifiers);
            }
            var lines = root.SyntaxTree.GetLineSpan(declaration.Span);
            return new(Key(symbol), MetadataName(symbol), symbol.ContainingAssembly.Name, file.Logical ?? file.Path,
                LayerSha(root.SyntaxTree.GetText()), lines.EndLinePosition.Line - lines.StartLinePosition.Line + 1,
                string.Join("\n", bindings), edits.ToArray(), reason);
        }

        void ObserveUses(SourceSpec file, SemanticModel model, CompilationUnitSyntax root, HashSet<string> numericNames)
        {
            var path = file.Logical ?? file.Path;
            var assembly = model.Compilation.AssemblyName;
            string hash = null;
            void Hold(INamedTypeSymbol type, string reason)
            {
                if (type != null && codecs.ContainsKey(Key(type)))
                    holds.Add(new(Key(type), path, reason));
            }

            void CheckArguments(IEnumerable<ITypeParameterSymbol> parameters, IEnumerable<ITypeSymbol> arguments)
            {
                foreach (var (parameter, argument) in parameters.Zip(arguments))
                    if (parameter.ConstraintTypes.OfType<INamedTypeSymbol>().Any(type => contracts.ContainsKey(Key(type))))
                        Hold(argument as INamedTypeSymbol, "constrained_generic_use");
            }

            foreach (var node in root.DescendantNodes())
            {
                if (codecs.Count != 0 && node is InvocationExpressionSyntax invocationSite
                    && (invocationSite.Expression is IdentifierNameSyntax
                        or MemberAccessExpressionSyntax { Name: IdentifierNameSyntax }
                        or MemberBindingExpressionSyntax { Name: IdentifierNameSyntax })
                    && model.GetSymbolInfo(invocationSite).Symbol is IMethodSymbol { IsGenericMethod: true } inferred)
                    CheckArguments(inferred.TypeParameters, inferred.TypeArguments);
                if (codecs.Count != 0 && node is ClassDeclarationSyntax declaration && declaration.BaseList != null
                    && model.GetDeclaredSymbol(declaration) is INamedTypeSymbol derived)
                    Hold(derived.BaseType, "derived_type");
                if (codecs.Count != 0 && node is GenericNameSyntax generic && generic.TypeArgumentList.Arguments
                    .Any(argument => argument is NameSyntax))
                {
                    var bound = model.GetSymbolInfo(generic).Symbol;
                    if (bound is INamedTypeSymbol type)
                        CheckArguments(type.TypeParameters, type.TypeArguments);
                    if (bound is IMethodSymbol method)
                        CheckArguments(method.TypeParameters, method.TypeArguments);
                }
                if (codecs.Count != 0 && node is ExpressionSyntax expression && (expression.Parent is ArgumentSyntax or EqualsValueClauseSyntax
                    or ReturnStatementSyntax or ArrowExpressionClauseSyntax or AssignmentExpressionSyntax
                    or CastExpressionSyntax or ConditionalExpressionSyntax or BinaryExpressionSyntax { RawKind: (int)SyntaxKind.AsExpression }))
                {
                    var info = model.GetTypeInfo(expression);
                    if (!SymbolEqualityComparer.Default.Equals(info.Type, info.ConvertedType))
                    {
                        var from = TypeParts(info.Type).ToArray();
                        var to = TypeParts(info.ConvertedType).ToArray();
                        if (to.Any(type => contracts.ContainsKey(Key(type))))
                            foreach (var value in from)
                                Hold(value, "codec_interface_conversion");
                        if (from.Any(type => contracts.ContainsKey(Key(type))))
                            foreach (var value in to)
                                Hold(value, "codec_interface_conversion");
                    }
                }
                if (codecs.Count != 0)
                {
                    var (value, destination) = node switch
                    {
                        CastExpressionSyntax cast => (cast.Expression, (TypeSyntax)cast.Type),
                        BinaryExpressionSyntax binary when binary.IsKind(SyntaxKind.AsExpression)
                            || binary.IsKind(SyntaxKind.IsExpression) => (binary.Left, binary.Right as TypeSyntax),
                        IsPatternExpressionSyntax pattern when pattern.Pattern is DeclarationPatternSyntax declarationPattern
                            => (pattern.Expression, declarationPattern.Type),
                        _ => (null, null)
                    };
                    if (destination != null)
                    {
                        var from = model.GetTypeInfo(value).Type as INamedTypeSymbol;
                        var to = model.GetTypeInfo(destination).Type as INamedTypeSymbol;
                        if (to != null && contracts.ContainsKey(Key(to)))
                            Hold(from, "codec_interface_type_test");
                        if (from != null && contracts.ContainsKey(Key(from)))
                            Hold(to, "codec_interface_type_test");
                    }
                }
                if (node is not SimpleNameSyntax name)
                    continue;
                var spelling = name.Identifier.ValueText;
                if (numericNames.Contains(spelling) && model.GetSymbolInfo(name).Symbol is INamedTypeSymbol helper
                    && numeric.Contains(MetadataName(helper)))
                {
                    if (helper.DeclaringSyntaxReferences.All(reference => reference.SyntaxTree != root.SyntaxTree))
                        numericUses.Add((Key(helper), assembly));
                }
                if (!methodNames.Contains(spelling))
                    continue;
                var binding = model.GetSymbolInfo(name);
                if (binding.Symbol is not IMethodSymbol called)
                {
                    foreach (var candidate in binding.CandidateSymbols.OfType<IMethodSymbol>())
                        Hold(candidate.ContainingType, "unsupported_codec_call_site");
                    continue;
                }
                if (!codecs.TryGetValue(Key(called.ContainingType), out var codec)
                    || !codec.Methods.Any(method => method.Name == called.Name))
                    continue;
                var access = name.Parent as MemberAccessExpressionSyntax;
                var target = access?.Name == name ? (ExpressionSyntax)access : name;
                if (target.Parent is not InvocationExpressionSyntax invocation || invocation.Expression != target
                    || root.ContainsDirectives || file.Logical == null || !file.Logical.StartsWith("Assets/", StringComparison.Ordinal))
                {
                    Hold(called.ContainingType, "unsupported_codec_call_site");
                    continue;
                }
                var list = invocation.ArgumentList;
                bool hasArguments = list.Arguments.Count != 0;
                string methodName = codec.Codec + "." + name.Identifier.Text;
                LayerTextEdit[] edits;
                if (access?.Name == name)
                {
                    // Keep the receiver in the original argument evaluation order. The codec checks null after arguments evaluate.
                    int start = access.Expression.SpanStart;
                    var middle = Microsoft.CodeAnalysis.Text.TextSpan.FromBounds(
                        access.OperatorToken.SpanStart, list.OpenParenToken.Span.End);
                    var trivia = string.Concat(invocation.DescendantTrivia(middle).Where(value => middle.Contains(value.Span))
                        .Select(value => value.ToFullString()));
                    edits = new[] { Insert(start, methodName + "(", -invocation.Span.Length),
                        new LayerTextEdit(middle.Start, middle.End, (hasArguments ? ", " : "") + trivia) };
                }
                else
                {
                    // The receiver remains 'this' in a constructor left on the data type.
                    var receiver = codec.Methods.Any(method => path == codec.Path && method.Start <= name.SpanStart
                        && name.Span.End <= method.End) ? Receiver : "this";
                    edits = new[] { Edit(name, methodName),
                        Insert(list.OpenParenToken.Span.End, receiver + (hasArguments ? ", " : "")) };
                }
                calls.Add(new(codec.Key, path, hash ??= LayerSha(root.SyntaxTree.GetText()), edits));
            }
        }
    }
}
