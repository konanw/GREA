using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;
using Microsoft.CodeAnalysis.Text;

static partial class GreaRewriteDelift
{
    static readonly Regex GeneratedName = new(@"^(?:GreaSource(?:Type|Method)|recoveredField)[0-9]+$",
        RegexOptions.CultureInvariant);

    sealed partial class TidyPlan
    {
        const string ClosureRule = "closures";

        void Closures()
        {
            var declarations = root.DescendantNodes().Select(node => node switch
                {
                    TypeDeclarationSyntax type when type.Identifier.ValueText.StartsWith("GreaSourceType", StringComparison.Ordinal)
                        => (Node: node, Token: type.Identifier, Kind: "type"),
                    MethodDeclarationSyntax method => (Node: node, Token: method.Identifier, Kind: "method"),
                    VariableDeclaratorSyntax { Parent.Parent: FieldDeclarationSyntax } field
                        => (Node: node, Token: field.Identifier, Kind: "field"),
                    _ => default
                }).Where(entry => entry.Node != null && GeneratedName.IsMatch(entry.Token.ValueText)).ToArray();
            if (declarations.Length == 0)
                return;

            var taken = root.DescendantTokens().Where(token => token.IsKind(SyntaxKind.IdentifierToken))
                .Select(token => token.ValueText).ToHashSet(StringComparer.Ordinal);
            foreach (var (node, token, kind) in declarations)
            {
                if (Covered(node.Span))
                {
                    // A containing cache class may have been restored in one edit.
                    continue;
                }
                var symbol = model.GetDeclaredSymbol(node);
                if (symbol == null || reflected.Contains(token.ValueText))
                {
                    Skip(ClosureRule, "source_name_observable");
                    continue;
                }
                var top = node.Ancestors().OfType<TypeDeclarationSyntax>().LastOrDefault();
                if (top == null || model.GetDeclaredSymbol(top) is not INamedTypeSymbol topSymbol
                    || topSymbol.DeclaringSyntaxReferences.Length != 1)
                {
                    Skip(ClosureRule, "owner_not_file_local");
                    continue;
                }
                var references = GeneratedReferences(top, symbol, out bool unbound);
                if (unbound || references.Any(reference => InsideNameof(reference) || Quoted(reference)
                    || reference.Ancestors().Any(a => a is TypeOfExpressionSyntax)))
                {
                    Skip(ClosureRule, "source_name_observable");
                    continue;
                }
                if (node is ClassDeclarationSyntax cache && symbol is INamedTypeSymbol type
                    && RestoreCache(cache, type, top, references))
                    continue;
                if (!CanRename(symbol, kind))
                {
                    Skip(ClosureRule, "visible_or_serialized_symbol");
                    continue;
                }
                if (node is MethodDeclarationSyntax method && symbol is IMethodSymbol methodSymbol
                    && RestoreMethod(method, methodSymbol, references))
                    continue;

                var owner = OwnerName(references) ?? symbol.ContainingType.Name;
                if (GeneratedName.IsMatch(owner))
                    owner = topSymbol.Name;
                string stem = kind switch
                {
                    "type" => owner + "Closure",
                    "method" => owner + "_",
                    _ => FieldStem(((IFieldSymbol)symbol).Type)
                };
                string replacement = stem;
                for (int ordinal = 1; kind == "method" && ordinal == 1 || taken.Contains(replacement)
                    || InHierarchy(symbol.ContainingType, replacement) || SyntaxFacts.GetKeywordKind(replacement) != SyntaxKind.None;
                    ordinal++)
                    replacement = stem + ordinal;
                var changes = references.Select(reference => new TextChange(reference.Identifier.Span, replacement))
                    .Prepend(new TextChange(token.Span, replacement));
                if (symbol is INamedTypeSymbol)
                    changes = changes.Concat(node.ChildNodes().OfType<ConstructorDeclarationSyntax>()
                        .Select(c => new TextChange(c.Identifier.Span, replacement)));
                if (Add(ClosureRule, changes.ToArray()))
                {
                    taken.Add(replacement);
                    Map(symbol, kind, replacement);
                }
            }
        }

        static bool InHierarchy(INamedTypeSymbol type, string name)
        {
            for (var ancestor = type; ancestor != null; ancestor = ancestor.BaseType)
                if (ancestor.GetMembers(name).Length > 0)
                    return true;
            return false;
        }

        IdentifierNameSyntax[] GeneratedReferences(SyntaxNode top, ISymbol symbol, out bool unbound)
        {
            if (!identifiers.TryGetValue(top, out var index))
                identifiers[top] = index = top.DescendantNodes().OfType<IdentifierNameSyntax>()
                    .ToLookup(node => node.Identifier.ValueText, StringComparer.Ordinal);

            unbound = false;
            var references = new List<IdentifierNameSyntax>();
            foreach (var node in index[symbol.Name])
            {
                var info = model.GetSymbolInfo(node);
                var bound = info.Symbol;
                if (bound is IMethodSymbol { MethodKind: MethodKind.Constructor } constructor)
                    bound = constructor.ContainingType;
                if (Same(bound?.OriginalDefinition, symbol.OriginalDefinition))
                    references.Add(node);
                else if (bound == null)
                    unbound = true;
            }
            return references.ToArray();
        }

        static bool DescendsFromUnityBehaviour(INamedTypeSymbol type)
        {
            for (var current = type; current != null; current = current.BaseType)
                if (current.ToDisplayString() == "UnityEngine.MonoBehaviour")
                    return true;
            return false;
        }

        static bool CanRename(ISymbol symbol, string kind)
        {
            if (symbol.GetAttributes().Length > 0 || symbol.DeclaringSyntaxReferences.Length != 1)
                return false;
            if (kind == "type" && symbol is INamedTypeSymbol type)
                return type.DeclaredAccessibility == Accessibility.Private && type.Arity == 0
                    && !DescendsFromUnityBehaviour(type)
                    && !type.GetMembers().OfType<IMethodSymbol>().Any(method => method.MethodKind == MethodKind.Destructor);
            if (kind == "field")
                return symbol.DeclaredAccessibility == Accessibility.Private
                    && !symbol.ContainingType.GetAttributes().Any(a => a.AttributeClass?.ToDisplayString() == "System.SerializableAttribute");
            if (symbol is not IMethodSymbol candidate || candidate.Arity != 0 || candidate.IsVirtual
                || candidate.ContainingType.GetMembers(candidate.Name).Length != 1 || candidate.IsExtern || candidate.IsOverride || candidate.IsPartialDefinition
                || candidate.ExplicitInterfaceImplementations.Length != 0)
                return false;
            // Ordinary internal members of a private closure are only reachable under its outer type.
            // An interface contract can still expose a method with the same name.
            bool visible = candidate.DeclaredAccessibility != Accessibility.Private
                && (candidate.ContainingType.DeclaredAccessibility != Accessibility.Private
                    || candidate.DeclaredAccessibility != Accessibility.Internal);
            return !visible;
        }

        static string OwnerName(IdentifierNameSyntax[] references) => references
            .Select(reference => reference.Ancestors().OfType<MethodDeclarationSyntax>().FirstOrDefault()?.Identifier.ValueText)
            .FirstOrDefault(name => name != null && !GeneratedName.IsMatch(name));

        static string FieldStem(ITypeSymbol type)
        {
            if (type is IArrayTypeSymbol)
                return "items";
            if (type.SpecialType == SpecialType.System_String)
                return "text";
            if (type.TypeKind == TypeKind.Delegate)
                return "callback";
            if (GeneratedName.IsMatch(type.Name) || string.IsNullOrEmpty(type.Name) || !SyntaxFacts.IsValidIdentifier(type.Name))
                return "value";
            return char.ToLowerInvariant(type.Name[0]) + type.Name.Substring(1);
        }

        void Map(ISymbol symbol, string kind, string replacement) => names.Add(new NameRow(
            model.Compilation.AssemblyName, tree.FilePath, kind, symbol.ToDisplayString(), replacement));

        bool RestoreMethod(MethodDeclarationSyntax declaration, IMethodSymbol method, IdentifierNameSyntax[] references)
        {
            if (references.Length != 1 || method.DeclaredAccessibility != Accessibility.Private || method.IsStatic)
                return false;
            var reference = references[0];
            SyntaxNode group = reference;
            bool allowThis = true;
            if (reference.Parent is MemberAccessExpressionSyntax member && member.Name == reference)
            {
                allowThis = member.Expression is ThisExpressionSyntax;
                if (!allowThis && !ProvenReceiver(member))
                    return false;
                group = member;
            }
            if (group.Parent is not ArgumentSyntax argument || argument.Parent?.Parent is not ObjectCreationExpressionSyntax creation
                || model.GetOperation(creation) is not IDelegateCreationOperation delegateCreation
                || !ExactDelegateSignature(delegateCreation.Type, method) || !IdentityUnobserved(creation) || Quoted(creation)
                || !Same(model.GetEnclosingSymbol(reference.SpanStart)?.ContainingType, method.ContainingType)
                || Lambda(declaration, method, reference.SpanStart, allowThis) is not string lambda)
                return false;
            if (!Add(ClosureRule, Remove(declaration), new TextChange(group.Span, lambda)))
                return false;
            Map(method, "method-to-lambda", "(lambda)");
            return true;
        }

        bool ProvenReceiver(MemberAccessExpressionSyntax access)
        {
            // A closed instance delegate eagerly reads and null-checks its receiver. A stable local
            // initialized with new is already nonnull; a portable body can then ignore that receiver.
            if (access.Expression is not IdentifierNameSyntax receiver
                || model.GetSymbolInfo(receiver).Symbol is not ILocalSymbol local
                || local.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is not VariableDeclaratorSyntax variable
                || variable.Parent?.Parent is not LocalDeclarationStatementSyntax declaration
                || declaration.Parent is not BlockSyntax block
                || variable.Initializer?.Value is not ExpressionSyntax value
                || UnwrapOperation(model.GetOperation(value)) is not IObjectCreationOperation { Type.IsReferenceType: true })
                return false;
            return LinearRegion(block, declaration, new[] { receiver }) && Stable(ExecutionScope(access), local, provenRead: receiver);
        }

        bool IdentityUnobserved(ExpressionSyntax expression)
        {
            SyntaxNode value = expression;
            while (value.Parent is ParenthesizedExpressionSyntax)
                value = value.Parent;
            if (DirectDelegateInvoke(value))
                return true;
            if (value.Parent is not EqualsValueClauseSyntax { Parent: VariableDeclaratorSyntax variable }
                || variable.Parent?.Parent is not LocalDeclarationStatementSyntax
                || model.GetDeclaredSymbol(variable) is not ILocalSymbol local
                || ExecutionScope(variable) is not SyntaxNode scope)
                return false;
            var uses = Reads(scope, local).ToArray();
            return uses.Length > 0 && uses.All(use => ExecutionScope(use) == scope && DirectDelegateInvoke(use));
        }

        bool DirectDelegateInvoke(SyntaxNode expression)
        {
            SyntaxNode target = expression.Parent is MemberAccessExpressionSyntax member
                && member.Expression == expression && member.Name.Identifier.ValueText == "Invoke" ? member : expression;
            return target.Parent is InvocationExpressionSyntax call && call.Expression == target
                && model.GetOperation(call) is IInvocationOperation { TargetMethod.MethodKind: MethodKind.DelegateInvoke };
        }

        string Lambda(MethodDeclarationSyntax declaration, IMethodSymbol method, int destination, bool allowThis)
        {
            if (root.FindToken(destination).Parent.AncestorsAndSelf().Any(n => n is CheckedExpressionSyntax or CheckedStatementSyntax)
                || method.IsAsync || method.ReturnsByRef || method.ReturnsByRefReadonly || method.ContainingType.IsValueType
                || method.Parameters.Any(p => p.RefKind != RefKind.None || p.IsOptional || p.IsParams || p.GetAttributes().Length > 0
                    || model.LookupSymbols(destination, name: p.Name).Any(s => s is ILocalSymbol or IParameterSymbol)))
                return null;
            var node = declaration.ExpressionBody?.Expression;
            if (node == null && declaration.Body != null)
            {
                if (declaration.Body.Statements.Count == 0)
                    return "(" + string.Join(", ", declaration.ParameterList.Parameters.Select(p => p.Identifier.Text)) + ") => { }";
                if (declaration.Body.Statements.Count != 1)
                    return null;
                node = declaration.Body.Statements[0] switch
                {
                    ReturnStatementSyntax ret => ret.Expression,
                    ExpressionStatementSyntax statement => statement.Expression,
                    _ => null
                };
            }
            if (node == null || !PortableLambda(model.GetOperation(node), method, allowThis))
                return null;
            return "(" + string.Join(", ", declaration.ParameterList.Parameters.Select(p => p.Identifier.Text))
                + ") => " + node;
        }

        static bool ExactDelegateSignature(ITypeSymbol type, IMethodSymbol method) =>
            type is INamedTypeSymbol { DelegateInvokeMethod: IMethodSymbol invoke }
            && SameType(invoke.ReturnType, method.ReturnType) && invoke.Parameters.Length == method.Parameters.Length
            && invoke.Parameters.Zip(method.Parameters).All(pair => pair.First.RefKind == pair.Second.RefKind
                && SameType(pair.First.Type, pair.Second.Type));

        static bool PortableLambda(IOperation operation, IMethodSymbol method, bool allowThis)
        {
            bool SafeCall(IMethodSymbol target) => target != null && !target.IsStatic
                && !target.Parameters.Any(p => p.RefKind != RefKind.None || p.GetAttributes().Any(a =>
                    a.AttributeClass?.ContainingNamespace.ToDisplayString() == "System.Runtime.CompilerServices"
                    && a.AttributeClass.Name.StartsWith("Caller", StringComparison.Ordinal)));
            if (operation == null)
                return false;
            bool portable = operation switch
            {
                IParameterReferenceOperation reference => Same(reference.Parameter.ContainingSymbol, method),
                IInstanceReferenceOperation reference => allowThis && reference.Syntax is ThisExpressionSyntax,
                ILiteralOperation or IParenthesizedOperation or IConditionalOperation or IArgumentOperation => true,
                IConversionOperation conversion => conversion.OperatorMethod == null && !conversion.IsImplicit,
                IBinaryOperation binary => binary.OperatorMethod == null && binary.Type?.TypeKind != TypeKind.Dynamic,
                IUnaryOperation unary => unary.OperatorMethod == null && unary.Type?.TypeKind != TypeKind.Dynamic,
                IInvocationOperation call => SafeCall(call.TargetMethod),
                IFieldReferenceOperation field => !field.Field.IsStatic,
                IPropertyReferenceOperation property => SafeCall(property.Property.GetMethod),
                _ => false,
            };
            return portable && operation.ChildOperations.All(child => PortableLambda(child, method, allowThis));
        }

        bool CacheSingleton(INamedTypeSymbol type, VariableDeclaratorSyntax singleton,
            ConstructorDeclarationSyntax constructor, out bool initializedInConstructor)
        {
            initializedInConstructor = constructor != null;
            ExpressionSyntax value = singleton.Initializer?.Value;
            if (constructor != null)
            {
                if (value != null || !constructor.Modifiers.Any(SyntaxKind.StaticKeyword)
                    || constructor.AttributeLists.Count != 0 || constructor.Body?.Statements.Count != 1
                    || constructor.Body.Statements[0] is not ExpressionStatementSyntax { Expression: AssignmentExpressionSyntax assign }
                    || !assign.IsKind(SyntaxKind.SimpleAssignmentExpression)
                    || !Same(model.GetDeclaredSymbol(singleton), model.GetSymbolInfo(assign.Left).Symbol))
                    return false;
                value = assign.Right;
            }
            return value is ObjectCreationExpressionSyntax creation && creation.Initializer == null
                && creation.ArgumentList?.Arguments.Count == 0
                && model.GetOperation(creation) is IObjectCreationOperation operation
                && Same(operation.Type, type) && operation.Constructor?.IsImplicitlyDeclared == true;
        }

        bool RestoreCache(ClassDeclarationSyntax cache, INamedTypeSymbol type, SyntaxNode top, IdentifierNameSyntax[] references)
        {
            if (type.DeclaredAccessibility != Accessibility.Private || !type.IsSealed || type.Arity != 0
                || cache.BaseList != null || type.GetAttributes().Any(a => a.AttributeClass?.ToDisplayString() != "System.SerializableAttribute")
                || cache.Members.Count is < 3 or > 4)
                return false;

            var fields = cache.Members.OfType<FieldDeclarationSyntax>().ToArray();
            var methods = cache.Members.OfType<MethodDeclarationSyntax>().ToArray();
            var constructors = cache.Members.OfType<ConstructorDeclarationSyntax>().ToArray();
            if (fields.Length != 2 || methods.Length != 1 || constructors.Length != cache.Members.Count - 3
                || fields.Any(f => f.Declaration.Variables.Count != 1))
                return false;
            var method = methods[0];
            var variables = fields.Select(f => f.Declaration.Variables[0]).ToArray();
            var singleton = variables.FirstOrDefault(v => model.GetDeclaredSymbol(v) is IFieldSymbol singletonField
                && singletonField.IsStatic && singletonField.IsReadOnly && Same(singletonField.Type, type));
            var slot = variables.FirstOrDefault(v => model.GetDeclaredSymbol(v) is IFieldSymbol slotField
                && slotField.IsStatic && !slotField.IsReadOnly && !slotField.IsVolatile && slotField.Type.TypeKind == TypeKind.Delegate);
            if (singleton == null || slot == null || slot.Initializer != null
                || !CacheSingleton(type, singleton, constructors.FirstOrDefault(), out bool initializedInConstructor)
                || fields.Any(field => field.AttributeLists.Count != 0)
                || model.GetDeclaredSymbol(method) is not IMethodSymbol target || target.IsStatic
                || target.GetAttributes().Length != 0 || !GeneratedName.IsMatch(target.Name))
                return false;
            if (variables.Select(v => v.Identifier.ValueText).Append(target.Name).Any(reflected.Contains))
                return false;

            var singletonRefs = GeneratedReferences(top, model.GetDeclaredSymbol(singleton), out bool singletonUnknown);
            var slotRefs = GeneratedReferences(top, model.GetDeclaredSymbol(slot), out bool slotUnknown);
            var methodRefs = GeneratedReferences(top, target, out bool methodUnknown);
            if (singletonUnknown || slotUnknown || methodUnknown || singletonRefs.Length != (initializedInConstructor ? 2 : 1) || slotRefs.Length != 2
                || methodRefs.Length != 1 || references.Length != 5
                || methodRefs[0].Parent is not MemberAccessExpressionSyntax group
                || group.Expression is not MemberAccessExpressionSyntax receiver || !singletonRefs.Contains(receiver.Name))
                return false;

            SyntaxNode delegateValue = group;
            if (group.Parent is ArgumentSyntax argument && argument.Parent?.Parent is ObjectCreationExpressionSyntax creation
                && model.GetOperation(creation) is IDelegateCreationOperation)
                delegateValue = creation;
            if (delegateValue.Parent is not AssignmentExpressionSyntax assignment || assignment.Right != delegateValue
                || !assignment.IsKind(SyntaxKind.SimpleAssignmentExpression)
                || assignment.Left is not MemberAccessExpressionSyntax assigned || !slotRefs.Contains(assigned.Name)
                || assignment.Parent is not ParenthesizedExpressionSyntax wrapper
                || wrapper.Parent is not BinaryExpressionSyntax coalesce || !coalesce.IsKind(SyntaxKind.CoalesceExpression)
                || coalesce.Right != wrapper || coalesce.Left is not MemberAccessExpressionSyntax read
                || !slotRefs.Contains(read.Name) || !IdentityUnobserved(coalesce)
                || Lambda(method, target, coalesce.SpanStart, allowThis: false) is not string lambda
                || model.GetDeclaredSymbol(slot) is not IFieldSymbol fieldSymbol
                || !ExactDelegateSignature(fieldSymbol.Type, target))
                return false;

            var delegateType = fieldSymbol.Type.ToDisplayString(SymbolDisplayFormat.FullyQualifiedFormat);
            if (!Add(ClosureRule, Remove(cache), Replace(coalesce, "(new " + delegateType + "(" + lambda + "))")))
                return false;
            Map(type, "cache-to-lambda", "(lambda)");
            Map(target, "method-to-lambda", "(lambda)");
            Map(model.GetDeclaredSymbol(singleton), "cache-storage-removed", "(removed)");
            Map(fieldSymbol, "cache-storage-removed", "(removed)");
            return true;
        }
    }
}
