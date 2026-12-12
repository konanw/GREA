using System;
using System.Collections.Generic;
using System.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;

static partial class GreaRewriteDelift
{
    // Ordinals refer to the original (unreduced) overload, including any extension receiver.
    const int Self = -1;
    const int Unknown = -2;
    const int Global = -3;
    const int ObjectName = -4;
    const int TypeName = -5;
    const int UnqualifiedName = -6;
    const int GameObjectNameWrite = -7;
    sealed record ReceiverOrigin(int Slot, string Source = null, string RelativePath = "", string ResourceKey = null,
        string ComponentType = null);
    sealed record PathParameter(string Method, int Ordinal);
    sealed record PathCall(PathParameter Target, string Caller, int[] Forwarded, ReceiverOrigin Instance,
        string Receiver, Dictionary<int, (ReceiverOrigin Origin, string Text)> Anchors, PathSite[] Sites);
    sealed record PathSite(string Path, string Api, string Method, int CallOffset, int Line,
        int ArgumentStart, int ArgumentEnd, string Old, int? Start, int? End, string Token, string Constant, int? LocalOffset, int? LocalUses);

    sealed partial class PathSinks
    {
        readonly HashSet<string> names = new(StringComparer.Ordinal) { "Find", "FindChild" };

        static bool IsString(TypeSyntax type, HashSet<string> aliases) =>
            (type is NullableTypeSyntax nullable ? nullable.ElementType : type) switch {
                PredefinedTypeSyntax primitive => primitive.Keyword.IsKind(SyntaxKind.StringKeyword),
                IdentifierNameSyntax name => name.Identifier.ValueText == "String" || aliases.Contains(name.Identifier.ValueText),
                QualifiedNameSyntax name => name.Right.Identifier.ValueText == "String",
                _ => false,
            };
        readonly List<PathCall> calls = new();
        readonly List<(string Base, string Override)> overrides = new();
        readonly HashSet<(string Slot, string Implementation)> implementations = new();
        readonly Dictionary<PathParameter, HashSet<int>> sinks = new();
        readonly List<object> nameSites = new();
        readonly HashSet<string> nonUniqueComponentTypes = new(StringComparer.Ordinal);

        public void Index(SyntaxNode root)
        {
            var aliases = root.DescendantNodes().OfType<UsingDirectiveSyntax>()
                .Where(node => node.Alias != null && IsString(node.Name, new()))
                .Select(node => node.Alias.Name.Identifier.ValueText).ToHashSet(StringComparer.Ordinal);
            foreach (var parameter in root.DescendantNodes().OfType<ParameterSyntax>())
            {
                if (!IsString(parameter.Type, aliases))
                    continue;
                switch (parameter.Parent?.Parent)
                {
                    case MethodDeclarationSyntax method:
                        names.Add(method.Identifier.ValueText);
                        break;
                    case LocalFunctionStatementSyntax local:
                        names.Add(local.Identifier.ValueText);
                        break;
                }
            }
        }

        static string Identity(IMethodSymbol method)
        {
            method = method.OriginalDefinition;
            var id = method.GetDocumentationCommentId();
            if (method.MethodKind == MethodKind.LocalFunction)
                id = method.Locations.First().SourceTree.FilePath + ":" + method.Locations.First().SourceSpan.Start;
            return method.ContainingAssembly.Identity.Name + ":" + id;
        }

        static IOperation Unwrap(IOperation value)
        {
            while (value is IConversionOperation { OperatorMethod: null } or IParenthesizedOperation)
                value = value is IConversionOperation conversion ? conversion.Operand : ((IParenthesizedOperation)value).Operand;
            return value;
        }

        static IEnumerable<IParameterSymbol> Origins(IOperation value, SemanticModel model,
            IMethodSymbol caller, HashSet<ILocalSymbol> seen)
        {
            switch (Unwrap(value))
            {
                case IParameterReferenceOperation parameter when SymbolEqualityComparer.Default.Equals(
                    parameter.Parameter.ContainingSymbol, caller):
                    yield return parameter.Parameter;
                    break;
                case ILocalReferenceOperation local when seen.Add(local.Local):
                    if (local.Local.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is VariableDeclaratorSyntax
                        { Initializer.Value: var initializer } declaration && initializer.SyntaxTree == model.SyntaxTree &&
                        local.Syntax.Ancestors().FirstOrDefault(node => node is BaseMethodDeclarationSyntax
                            or LocalFunctionStatementSyntax or AccessorDeclarationSyntax or AnonymousFunctionExpressionSyntax)
                            is { } body &&
                        !Reassigned(local.Local, model, body, declaration.Span.End, local.Syntax.SpanStart))
                    {
                        foreach (var origin in Origins(model.GetOperation(initializer), model, caller, seen))
                            yield return origin;
                    }
                    break;
                case IConditionalOperation conditional:
                    foreach (var origin in Origins(conditional.WhenTrue, model, caller, seen)
                        .Concat(Origins(conditional.WhenFalse, model, caller, seen)))
                        yield return origin;
                    break;
                case ICoalesceOperation coalesce:
                    foreach (var origin in Origins(coalesce.Value, model, caller, seen)
                        .Concat(Origins(coalesce.WhenNull, model, caller, seen)))
                        yield return origin;
                    break;
            }
        }

        static bool Reassigned(ILocalSymbol symbol, SemanticModel model, SyntaxNode body, int start, int end)
        {
            foreach (var identifier in body.DescendantNodes(node => node.FullSpan.End >= start && node.FullSpan.Start <= end)
                .OfType<IdentifierNameSyntax>())
            {
                if (identifier.SpanStart < start || identifier.SpanStart >= end ||
                    identifier.Identifier.ValueText != symbol.Name)
                    continue;
                var parent = identifier.Parent;
                if ((identifier.Ancestors().OfType<AssignmentExpressionSyntax>().Any(assignment =>
                         assignment.Left.Span.Contains(identifier.Span)) ||
                     parent is ArgumentSyntax argument &&
                         (argument.RefKindKeyword.IsKind(SyntaxKind.RefKeyword) ||
                          argument.RefKindKeyword.IsKind(SyntaxKind.OutKeyword))) &&
                    SymbolEqualityComparer.Default.Equals(model.GetSymbolInfo(identifier).Symbol, symbol))
                    return true;
            }
            return false;
        }

        static int Anchor(IOperation value, SemanticModel model, IMethodSymbol caller)
        {
            value = Unwrap(value);
            if (value is IInstanceReferenceOperation { ReferenceKind: InstanceReferenceKind.ContainingTypeInstance } ||
                value is IMemberReferenceOperation { Instance: IInstanceReferenceOperation {
                    ReferenceKind: InstanceReferenceKind.ContainingTypeInstance } })
                return Self;
            var origins = Origins(value, model, caller, new(SymbolEqualityComparer.Default))
                .Select(parameter => parameter.Ordinal).Distinct().ToArray();
            return origins.Length == 1 ? origins[0] : Unknown;
        }

        static bool HasUnityBase(ITypeSymbol type, string name)
        {
            for (var current = type as INamedTypeSymbol; current != null; current = current.BaseType)
                if (current.ToDisplayString() == name)
                    return true;
            return false;
        }

        static string TypeIdentity(INamedTypeSymbol type) => type.ContainingAssembly.Identity.Name + ":" +
            type.OriginalDefinition.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat);

        static ReceiverOrigin TraceReceiver(IOperation value, SemanticModel model, IMethodSymbol caller,
            int remaining = 20)
        {
            if (remaining == 0)
                return new(Unknown);
            ReceiverOrigin Trace(IOperation operation) => TraceReceiver(operation, model, caller, remaining - 1);
            switch (Unwrap(value))
            {
                case IInstanceReferenceOperation { ReferenceKind: InstanceReferenceKind.ContainingTypeInstance } self
                    when HasUnityBase(self.Type, "UnityEngine.Component"):
                    var type = caller?.ContainingType;
                    if (type?.ContainingType == null && type?.DeclaringSyntaxReferences.Length == 1 &&
                        type.DeclaringSyntaxReferences[0].SyntaxTree.FilePath is { } file &&
                        System.IO.Path.GetFileNameWithoutExtension(file) == type.Name)
                        return new(Self, file, ComponentType: TypeIdentity(type));
                    return new(Unknown);
                case IParameterReferenceOperation parameter when SymbolEqualityComparer.Default.Equals(
                    parameter.Parameter.ContainingSymbol, caller):
                    return new(parameter.Parameter.Ordinal);
                case ILocalReferenceOperation local when local.Local.RefKind == RefKind.None &&
                    local.Local.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax()
                    is VariableDeclaratorSyntax { Initializer.Value: var initializer } declaration &&
                    initializer.SyntaxTree == model.SyntaxTree &&
                    local.Syntax.Ancestors().FirstOrDefault(node => node is BaseMethodDeclarationSyntax
                        or LocalFunctionStatementSyntax or AccessorDeclarationSyntax or AnonymousFunctionExpressionSyntax)
                        is { } body &&
                    declaration.Ancestors().Contains(body) &&
                    !Reassigned(local.Local, model, body, declaration.Span.End, body.Span.End):
                    return Trace(model.GetOperation(initializer));
                case IPropertyReferenceOperation property when property.Property.Name is "transform" or "gameObject" &&
                    property.Property.ContainingType.ToDisplayString() is "UnityEngine.Component" or "UnityEngine.GameObject":
                    return Trace(property.Instance);
                case IInvocationOperation call when call.TargetMethod.Name == "GetComponent" &&
                    call.TargetMethod.ContainingType.ToDisplayString() is "UnityEngine.Component" or "UnityEngine.GameObject":
                    return Trace(call.Instance);
                case IInvocationOperation call when Lookup(call.TargetMethod) == Self &&
                    call.Arguments.Length == 1 && Unwrap(call.Arguments[0].Value).Syntax is
                        LiteralExpressionSyntax { Token.Value: string path }:
                    var origin = Trace(call.Instance);
                    if (origin.Slot == Self || origin.ResourceKey != null)
                        return origin with { RelativePath = origin.RelativePath.Length == 0 ? path : origin.RelativePath + "/" + path };
                    break;
                case IInvocationOperation call when call.TargetMethod is { IsStatic: true } method:
                    var owner = method.ContainingType.ToDisplayString();
                    if (owner == "UnityEngine.Object" && method.Name == "Instantiate" && call.Arguments.Length > 0)
                    {
                        var source = Trace(call.Arguments.FirstOrDefault(arg => arg.Parameter?.Ordinal == 0)?.Value);
                        if (source.ResourceKey != null)
                            return source;
                    }
                    if (owner == "UnityEngine.Resources" && method.Name == "Load" &&
                        call.Arguments.Length > 0 &&
                        call.Arguments[0].Value.ConstantValue is { HasValue: true, Value: string key })
                        return new(Unknown, ResourceKey: key);
                    break;
            }
            return new(Unknown);
        }

        static int? Lookup(IMethodSymbol method)
        {
            var owner = method.ContainingType.ToDisplayString();
            if (owner == "UnityEngine.Transform" && method.Name is "Find" or "FindChild")
                return Self;
            if (owner == "UnityEngine.GameObject" && method.Name == "Find" && method.IsStatic)
                return Global;
            return null;
        }

        sealed record ValueSource(LiteralExpressionSyntax Literal, string Constant = null,
            int? LocalOffset = null, int? LocalUses = null);

        static IEnumerable<LiteralExpressionSyntax> LiteralBranches(ExpressionSyntax expression)
        {
            switch (expression)
            {
                case LiteralExpressionSyntax literal when literal.Token.Value is string:
                    yield return literal;
                    break;
                case ParenthesizedExpressionSyntax parentheses:
                    foreach (var branch in LiteralBranches(parentheses.Expression))
                        yield return branch;
                    break;
                case ConditionalExpressionSyntax choice:
                    foreach (var branch in LiteralBranches(choice.WhenTrue).Concat(LiteralBranches(choice.WhenFalse)))
                        yield return branch;
                    break;
                case BinaryExpressionSyntax coalesce when coalesce.IsKind(SyntaxKind.CoalesceExpression):
                    foreach (var branch in LiteralBranches(coalesce.Left).Concat(LiteralBranches(coalesce.Right)))
                        yield return branch;
                    break;
            }
        }

        static IEnumerable<ValueSource> Sources(IOperation value, SemanticModel model,
            Dictionary<ILocalSymbol, ValueSource[]> locals)
        {
            if (value?.Syntax is ExpressionSyntax expression)
                foreach (var branch in LiteralBranches(expression))
                    yield return new(branch);
            ISymbol symbol = value switch {
                ILocalReferenceOperation local => local.Local,
                IFieldReferenceOperation field when field.Field.IsConst => field.Field,
                _ => null,
            };
            if (symbol?.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is not
                VariableDeclaratorSyntax { Initializer.Value: { } initializer } declaration ||
                initializer.SyntaxTree != model.SyntaxTree)
                yield break;
            if (symbol is IFieldSymbol || symbol is ILocalSymbol { IsConst: true })
            {
                if (initializer is LiteralExpressionSyntax literal && literal.Token.Value is string)
                    yield return new(literal, symbol.Name);
                yield break;
            }
            var variable = (ILocalSymbol)symbol;
            if (!locals.TryGetValue(variable, out var sources))
            {
                sources = Array.Empty<ValueSource>();
                var branches = LiteralBranches(initializer).ToArray();
                var body = declaration.Ancestors().FirstOrDefault(node => node is BaseMethodDeclarationSyntax
                    or LocalFunctionStatementSyntax or AccessorDeclarationSyntax or AnonymousFunctionExpressionSyntax);
                if (branches.Length > 0 && body != null &&
                    !Reassigned(variable, model, body, declaration.Span.End, body.Span.End))
                {
                    int uses = body.DescendantNodes().OfType<IdentifierNameSyntax>()
                        .Count(identifier => identifier.Identifier.ValueText == variable.Name &&
                            SymbolEqualityComparer.Default.Equals(model.GetSymbolInfo(identifier).Symbol, variable));
                    sources = branches.Select(literal => new ValueSource(literal, LocalOffset: declaration.SpanStart,
                        LocalUses: uses)).ToArray();
                }
                locals[variable] = sources;
            }
            foreach (var source in sources)
                yield return source;
        }

        public void Collect(SemanticModel model, string path)
        {
            var root = model.SyntaxTree.GetRoot();
            foreach (var declaration in root.DescendantNodes().OfType<MethodDeclarationSyntax>()
                .Where(node => node.Modifiers.Any(SyntaxKind.OverrideKeyword) && names.Contains(node.Identifier.ValueText)))
            {
                if (model.GetDeclaredSymbol(declaration) is IMethodSymbol { OverriddenMethod: { } parent } method)
                    overrides.Add((Identity(parent), Identity(method)));
            }

            foreach (var declaration in root.DescendantNodes().OfType<TypeDeclarationSyntax>()
                .Where(node => node.BaseList != null))
            {
                if (model.GetDeclaredSymbol(declaration) is not INamedTypeSymbol { TypeKind: TypeKind.Class } type)
                    continue;
                if (HasUnityBase(type, "UnityEngine.Component"))
                    for (var parent = type.BaseType; parent != null &&
                         parent.ToDisplayString() != "UnityEngine.Component"; parent = parent.BaseType)
                        nonUniqueComponentTypes.Add(TypeIdentity(parent));
                foreach (var member in type.AllInterfaces.SelectMany(contract => contract.GetMembers()).OfType<IMethodSymbol>()
                    .Where(member => member.Parameters.Any(parameter => parameter.Type.SpecialType == SpecialType.System_String)))
                {
                    if (type.FindImplementationForInterfaceMember(member) is IMethodSymbol implementation)
                        implementations.Add((Identity(member), Identity(implementation)));
                }
            }

            var locals = new Dictionary<ILocalSymbol, ValueSource[]>(SymbolEqualityComparer.Default);
            CollectNames(root, model, path, locals);
            foreach (var syntax in root.DescendantNodes().OfType<InvocationExpressionSyntax>())
            {
                var name = syntax.Expression switch {
                    SimpleNameSyntax simple => simple,
                    MemberAccessExpressionSyntax member => member.Name,
                    MemberBindingExpressionSyntax binding => binding.Name,
                    _ => null,
                };
                if (name?.Identifier.ValueText == "AddComponent" && model.GetOperation(syntax) is IInvocationOperation add &&
                    add.TargetMethod.ContainingType.ToDisplayString() == "UnityEngine.GameObject")
                {
                    var type = add.TargetMethod.TypeArguments.FirstOrDefault() as INamedTypeSymbol ??
                        (Unwrap(add.Arguments.FirstOrDefault()?.Value) as ITypeOfOperation)?.TypeOperand as INamedTypeSymbol;
                    if (type != null)
                        nonUniqueComponentTypes.Add(TypeIdentity(type));
                }
                if (syntax.ArgumentList.Arguments.Count == 0 || name == null || !names.Contains(name.Identifier.ValueText) ||
                    model.GetOperation(syntax) is not IInvocationOperation invocation)
                    continue;
                var method = invocation.TargetMethod;
                var definition = method.ReducedFrom ?? method;
                if (!definition.Parameters.Any(p => p.Type.SpecialType == SpecialType.System_String))
                    continue;
                var caller = model.GetEnclosingSymbol(syntax.SpanStart) as IMethodSymbol;
                var callerId = caller == null ? null : Identity(caller);
                var methodId = Identity(definition);
                int offset = method.ReducedFrom == null ? 0 : 1;
                var instance = invocation.Instance;
                var anchors = new Dictionary<int, (ReceiverOrigin, string)>();
                if (offset != 0)
                    anchors[0] = (TraceReceiver(instance, model, caller), instance?.Syntax.ToString());
                foreach (var arg in invocation.Arguments)
                {
                    if (arg.Parameter != null && !arg.IsImplicit && arg.Parameter.Type.SpecialType != SpecialType.System_String)
                        anchors[arg.Parameter.Ordinal + offset] = (TraceReceiver(arg.Value, model, caller), arg.Value.Syntax.ToString());
                }
                foreach (var arg in invocation.Arguments)
                {
                    if (arg.Parameter?.Type.SpecialType != SpecialType.System_String || arg.IsImplicit)
                        continue;
                    var target = new PathParameter(methodId, arg.Parameter.Ordinal + offset);
                    if (Lookup(definition) is int seed)
                        Add(target, seed);
                    var value = Unwrap(arg.Value);
                    var sites = Array.Empty<PathSite>();
                    if (path != null)
                    {
                        var candidates = Sources(value, model, locals).ToArray();
                        if (candidates.Length == 0)
                            candidates = new[] { new ValueSource(null) };
                        sites = candidates.Select(source =>
                        {
                            var literal = source.Literal;
                            return new PathSite(path, name.Identifier.ValueText, methodId, name.SpanStart,
                                syntax.SyntaxTree.GetText().Lines.GetLinePosition(arg.Value.Syntax.SpanStart).Line + 1,
                                arg.Value.Syntax.SpanStart, arg.Value.Syntax.Span.End,
                                literal?.Token.Value as string, literal?.SpanStart, literal?.Span.End,
                                literal?.Token.Text, source.Constant, source.LocalOffset, source.LocalUses);
                        }).ToArray();
                    }
                    var forwarded = caller == null ? Array.Empty<int>() : Origins(value, model, caller,
                        new(SymbolEqualityComparer.Default)).Select(p => p.Ordinal).Distinct().ToArray();
                    if (sites.Length > 0 || forwarded.Length > 0)
                        calls.Add(new(target, callerId, forwarded, TraceReceiver(instance, model, caller),
                            instance?.Syntax.ToString(), anchors, sites));
                }
            }
        }

        bool Add(PathParameter parameter, int anchor)
        {
            if (!sinks.TryGetValue(parameter, out var anchors))
                sinks[parameter] = anchors = new();
            return anchors.Add(anchor);
        }

        static (ReceiverOrigin Origin, string Text) Resolve(PathCall call, int anchor) => anchor switch {
            Self => (call.Instance, call.Receiver),
            < 0 => (new(anchor), null),
            _ => call.Anchors.TryGetValue(anchor, out var result) ? result : (new(Unknown), null),
        };

        public object[] Finish()
        {
            var forwarding = calls.Where(call => call.Forwarded.Length > 0).ToLookup(call => call.Target);
            var slots = overrides.ToLookup(row => row.Override, row => row.Base);
            var contracts = implementations.ToLookup(row => row.Implementation, row => row.Slot);
            var providers = implementations.ToLookup(row => row.Slot, row => row.Implementation);
            var pending = new Queue<(PathParameter Parameter, int Anchor)>(
                sinks.SelectMany(pair => pair.Value.Select(anchor => (pair.Key, anchor))));
            while (pending.TryDequeue(out var entry))
            {
                foreach (var call in forwarding[entry.Parameter])
                {
                    var resolved = Resolve(call, entry.Anchor).Origin;
                    // A derived anchor cannot be represented by a formal receiver slot.
                    // Keep discovering the string sink, with an unresolved receiver.
                    var anchor = resolved.RelativePath.Length == 0 && resolved.ResourceKey == null
                        ? resolved.Slot : Unknown;
                    foreach (var ordinal in call.Forwarded)
                    {
                        var parameter = new PathParameter(call.Caller, ordinal);
                        if (Add(parameter, anchor))
                            pending.Enqueue((parameter, anchor));
                    }
                }
                if (entry.Anchor == GameObjectNameWrite)
                    foreach (var contract in contracts[entry.Parameter.Method])
                    {
                        var parameter = new PathParameter(contract, entry.Parameter.Ordinal);
                        if (providers[contract].All(method => sinks.TryGetValue(new(method, parameter.Ordinal), out var roles)
                            && roles.Contains(GameObjectNameWrite)) && Add(parameter, entry.Anchor))
                            pending.Enqueue((parameter, entry.Anchor));
                    }
                foreach (var parent in slots[entry.Parameter.Method])
                {
                    var parameter = new PathParameter(parent, entry.Parameter.Ordinal);
                    if (Add(parameter, entry.Anchor))
                        pending.Enqueue((parameter, entry.Anchor));
                }
            }
            return calls.Where(call => call.Sites.Length > 0 && sinks.ContainsKey(call.Target)).SelectMany(call =>
            {
                var anchors = sinks[call.Target].Select(anchor => Resolve(call, anchor)).Distinct().ToArray();
                var receiver = anchors.Length == 1 ? anchors[0].Text : null;
                var origin = anchors.Length == 1 ? anchors[0].Origin : new(Unknown);
                if (origin.ComponentType != null && nonUniqueComponentTypes.Contains(origin.ComponentType))
                    origin = new(Unknown);
                return call.Sites.Select(site => (object)new {
                    site.Path, site.Api, site.Method, site.CallOffset, site.Line, site.ArgumentStart, site.ArgumentEnd,
                    site.Old, site.Start, site.End, site.Token, site.Constant, site.LocalOffset, site.LocalUses,
                    parameter = call.Target.Ordinal, direct = origin.Slot == Self,
                    global = origin.Slot == Global, receiver,
                    receiverSource = origin.Source, receiverPath = origin.RelativePath, receiverResource = origin.ResourceKey,
                    nameRoles = anchors.Select(anchor => NameRole(anchor.Origin.Slot)).OfType<string>().Distinct().ToArray(),
                    writesGameObjectName = anchors.Any(anchor => anchor.Origin.Slot == GameObjectNameWrite)
                });
            }).Concat(nameSites).ToArray();
        }
    }
}
