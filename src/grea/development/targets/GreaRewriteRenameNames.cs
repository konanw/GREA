using System;
using System.Collections.Generic;
using System.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;

static partial class GreaRewriteDelift
{
    sealed partial class PathSinks
    {
        static string NameRole(int role) => role switch {
            ObjectName or GameObjectNameWrite => "runtimeName",
            TypeName => "typeName",
            UnqualifiedName => "nameConstant",
            _ => null,
        };

        static int NameOperand(ExpressionSyntax expression, SemanticModel model)
        {
            while (expression is ParenthesizedExpressionSyntax parentheses)
                expression = parentheses.Expression;
            var name = expression switch {
                MemberAccessExpressionSyntax member => member.Name.Identifier.ValueText,
                MemberBindingExpressionSyntax member => member.Name.Identifier.ValueText,
                IdentifierNameSyntax identifier => identifier.Identifier.ValueText,
                _ => null,
            };
            if (name is not ("name" or "Name") || model.GetSymbolInfo(expression).Symbol is not IPropertySymbol property)
                return UnqualifiedName;
            return property.ContainingType.ToDisplayString() switch {
                "UnityEngine.Object" when name == "name" => ObjectName,
                "System.Type" or "System.Reflection.MemberInfo" when
                    name == "Name" && model.GetOperation(expression) is IPropertyReferenceOperation reference &&
                    reference.Instance?.Type?.ToDisplayString() == "System.Type" => TypeName,
                _ => UnqualifiedName,
            };
        }

        void CollectNames(SyntaxNode root, SemanticModel model, string path,
            Dictionary<ILocalSymbol, ValueSource[]> locals)
        {
            void Observe(ExpressionSyntax value, int role, string api)
            {
                if (role == UnqualifiedName && !LiteralBranches(value).Any())
                    return;
                var operation = model.GetOperation(value);
                if (operation == null)
                    return;
                if (role != UnqualifiedName && model.GetEnclosingSymbol(value.SpanStart) is IMethodSymbol caller)
                    foreach (var origin in Origins(operation, model, caller, new(SymbolEqualityComparer.Default)))
                        if (origin.Type.SpecialType == SpecialType.System_String)
                            Add(new(Identity(caller), origin.Ordinal), role);
                if (path == null)
                    return;
                foreach (var source in Sources(Unwrap(operation), model, locals))
                {
                    if (source.Literal is not { } literal)
                        continue;
                    nameSites.Add(new {
                        path, api, method = "", callOffset = value.SpanStart,
                        line = value.SyntaxTree.GetText().Lines.GetLinePosition(value.SpanStart).Line + 1,
                        argumentStart = value.SpanStart, argumentEnd = value.Span.End,
                        old = literal.Token.Value as string, start = literal.SpanStart, end = literal.Span.End,
                        token = literal.Token.Text, source.Constant, source.LocalOffset, source.LocalUses,
                        parameter = -1, direct = false, global = false, receiver = (string)null,
                        nameRoles = new[] { NameRole(role) }
                    });
                }
            }

            foreach (var node in root.DescendantNodes())
            {
                switch (node)
                {
                    case BinaryExpressionSyntax comparison when comparison.IsKind(SyntaxKind.EqualsExpression) ||
                                                                comparison.IsKind(SyntaxKind.NotEqualsExpression):
                        Observe(comparison.Right, NameOperand(comparison.Left, model), "name comparison");
                        Observe(comparison.Left, NameOperand(comparison.Right, model), "name comparison");
                        break;
                    case AssignmentExpressionSyntax assignment when assignment.IsKind(SyntaxKind.SimpleAssignmentExpression):
                        if (NameOperand(assignment.Left, model) == ObjectName)
                        {
                            int role = assignment.Left is MemberAccessExpressionSyntax target &&
                                model.GetOperation(target.Expression) is IOperation receiver &&
                                receiver.Type?.ToDisplayString() == "UnityEngine.GameObject" &&
                                model.GetEnclosingSymbol(target.SpanStart) is IMethodSymbol method &&
                                Anchor(receiver, model, method) >= 0
                                ? GameObjectNameWrite : ObjectName;
                            Observe(assignment.Right, role, "object name assignment");
                        }
                        break;
                    case InvocationExpressionSyntax invocation when invocation.Expression is MemberAccessExpressionSyntax access &&
                        access.Name.Identifier.ValueText is "Equals" or "StartsWith" or "EndsWith":
                        if (model.GetOperation(invocation) is not IInvocationOperation call ||
                            call.TargetMethod.ContainingType.SpecialType is not (SpecialType.System_String or SpecialType.System_Object))
                            break;
                        var arguments = invocation.ArgumentList.Arguments.Select(arg => arg.Expression).ToArray();
                        foreach (var value in arguments)
                        {
                            int role = NameOperand(access.Expression, model);
                            if (role == UnqualifiedName && call.TargetMethod.IsStatic)
                                role = arguments.Where(arg => arg != value).Select(arg => NameOperand(arg, model))
                                    .FirstOrDefault(kind => kind != UnqualifiedName, UnqualifiedName);
                            Observe(value, role, access.Name.Identifier.ValueText);
                        }
                        if (!call.TargetMethod.IsStatic && call.TargetMethod.Name == "Equals" && arguments.Length > 0)
                            Observe(access.Expression, NameOperand(arguments[0], model), "Equals");
                        break;
                    case CaseSwitchLabelSyntax label when label.Ancestors().OfType<SwitchStatementSyntax>().FirstOrDefault() is { } statement:
                        Observe(label.Value, NameOperand(statement.Expression, model), "switch case");
                        break;
                    case ConstantPatternSyntax pattern:
                        var subject = pattern.Ancestors().FirstOrDefault(parent =>
                            parent is SwitchStatementSyntax or SwitchExpressionSyntax or IsPatternExpressionSyntax);
                        int patternRole = subject switch {
                            SwitchStatementSyntax selection => NameOperand(selection.Expression, model),
                            SwitchExpressionSyntax selection => NameOperand(selection.GoverningExpression, model),
                            IsPatternExpressionSyntax test => NameOperand(test.Expression, model),
                            _ => UnqualifiedName,
                        };
                        Observe(pattern.Expression, patternRole, "constant pattern");
                        break;
                    case LiteralExpressionSyntax literal when literal.Parent is ExpressionElementSyntax or InitializerExpressionSyntax ||
                        literal.Parent is AssignmentExpressionSyntax { Left: ImplicitElementAccessSyntax }:
                        Observe(literal, UnqualifiedName, "name collection");
                        break;
                }
            }
        }
    }
}
