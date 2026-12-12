using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;
using Microsoft.CodeAnalysis.Text;

static partial class GreaRewriteDelift
{
    sealed partial class TidyPlan
    {
        static ExpressionSyntax Unwrap(ExpressionSyntax node)
        {
            while (node is ParenthesizedExpressionSyntax group)
                node = group.Expression;
            return node;
        }

        static IOperation UnwrapOperation(IOperation operation)
        {
            while (operation is IParenthesizedOperation group)
                operation = group.Operand;
            return operation;
        }

        static bool SimpleValueType(ITypeSymbol type) => type != null && type.TypeKind != TypeKind.Dynamic
            && (type.IsReferenceType || type.TypeKind == TypeKind.Enum
                || type.SpecialType >= SpecialType.System_Boolean && type.SpecialType <= SpecialType.System_Double);

        static ITypeSymbol SlotType(ISymbol symbol) => symbol switch
        {
            ILocalSymbol local when local.RefKind == RefKind.None => local.Type,
            IParameterSymbol parameter when parameter.RefKind == RefKind.None => parameter.Type,
            _ => null
        };

        bool Stable(SyntaxNode scope, ISymbol symbol, IdentifierNameSyntax provenRead = null) =>
            scope != null && SlotType(symbol) != null && Reads(scope, symbol).All(read =>
                read == provenRead || ExecutionScope(read) == scope && ValueUse(read));

        bool IsBits(IInvocationOperation call, string name) => call != null
            && call.TargetMethod.Name == name && call.TargetMethod.IsStatic && call.Arguments.Length == 1
            && call.TargetMethod.ContainingType.ToDisplayString() == "System.BitConverter"
            && Same(call.TargetMethod.ContainingAssembly, model.Compilation.GetSpecialType(SpecialType.System_Object).ContainingAssembly)
            && !call.TargetMethod.ContainingType.Locations.Any(location => location.IsInSource);

        void FloatBits()
        {
            const string rule = "float-bits";
            RestorePackedLocals();
            foreach (var call in root.DescendantNodes().OfType<InvocationExpressionSyntax>())
            {
                if (call.Expression.GetLastToken().ValueText != "Int32BitsToSingle" || Covered(call.Span))
                    continue;
                if (model.GetOperation(call) is not IInvocationOperation operation || !IsBits(operation, "Int32BitsToSingle")
                    || !ValueUse(call) || call.Parent is ExpressionStatementSyntax)
                {
                    Skip(rule, "unsafe_or_unbound_call");
                    continue;
                }
                var input = UnwrapOperation(operation.Arguments[0].Value);
                if (input.ConstantValue is { HasValue: true, Value: int bits })
                {
                    int magnitude = bits & int.MaxValue;
                    if (bits == int.MinValue || magnitude >= 0x7f800000 || magnitude is > 0 and < 0x00800000)
                    {
                        Skip(rule, "special_float");
                        continue;
                    }
                    string value = BitConverter.Int32BitsToSingle(bits).ToString("R", CultureInfo.InvariantCulture);
                    if (float.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out float result)
                        && BitConverter.SingleToInt32Bits(result) == bits)
                        Add(rule, Replace(call, "(" + value + "F)"));
                    else
                        Skip(rule, "round_trip_mismatch");
                    continue;
                }

                if (FloatOperand(input) is ExpressionSyntax operand)
                {
                    Add(rule, Replace(call, "(" + operand + ")"));
                    continue;
                }
                if (Unpack(input, out var pack, out bool high) && PackedOperands(pack) is { } components
                    && PureFloat(components.Low) && PureFloat(components.High))
                {
                    Add(rule, Replace(call, "(" + (high ? components.High : components.Low) + ")"));
                    continue;
                }
                Skip(rule, "unproven_bit_pattern");
            }
        }

        void RestorePackedLocals()
        {
            const string rule = "float-bits";
            foreach (var statement in root.DescendantNodes().OfType<LocalDeclarationStatementSyntax>())
            {
                if (statement.Declaration.Variables.Count != 1
                    || statement.Declaration.Variables[0] is not { Initializer.Value: BinaryExpressionSyntax binary } variable
                    || !binary.IsKind(SyntaxKind.BitwiseOrExpression)
                    || PackedOperands(model.GetOperation(binary)) is not { } components)
                    continue;

                var scope = ExecutionScope(statement);
                var local = model.GetDeclaredSymbol(variable) as ILocalSymbol;
                if (statement.Parent is not BlockSyntax block || scope == null || Quoted(statement)
                    || local?.Type.SpecialType != SpecialType.System_UInt64
                    || !PureFloat(components.Low, scope) || !PureFloat(components.High, scope))
                {
                    Skip(rule, "unstable_packed_components");
                    continue;
                }
                var uses = Reads(scope, local).ToArray();
                var changes = uses.Select(use => UnpackUse(use, local, components)).ToArray();
                if (uses.Length == 0 || changes.Any(change => !change.HasValue)
                    || !LinearRegion(block, statement, uses))
                {
                    Skip(rule, "packed_value_escapes");
                    continue;
                }
                if (Add(rule, changes.Select(change => change.Value).Distinct().Prepend(Remove(statement)).ToArray()))
                {
                    removedStorage.Add(statement.SpanStart);
                    foreach (var component in new[] { components.Low, components.High })
                        if (Unwrap(component) is IdentifierNameSyntax read)
                            pinned.Add(model.GetSymbolInfo(read).Symbol);
                }
            }
        }

        ExpressionSyntax FloatOperand(IOperation operation) =>
            UnwrapOperation(operation) is IInvocationOperation call && IsBits(call, "SingleToInt32Bits")
            && UnwrapOperation(call.Arguments[0].Value) is { Type.SpecialType: SpecialType.System_Single } argument
            && argument is not IConversionOperation { IsImplicit: true }
                ? (ExpressionSyntax)argument.Syntax : null;

        static IOperation Narrow(IOperation operation, SpecialType type) =>
            UnwrapOperation(operation) is IConversionOperation conversion && conversion.Type?.SpecialType == type
            && !conversion.IsChecked && conversion.OperatorMethod == null && conversion.Conversion.IsNumeric
                ? UnwrapOperation(conversion.Operand) : null;

        static IOperation Shift(IOperation operation, BinaryOperatorKind kind) =>
            UnwrapOperation(operation) is IBinaryOperation binary && binary.OperatorKind == kind
            && binary.Type?.SpecialType == SpecialType.System_UInt64 && binary.OperatorMethod == null
            && binary.RightOperand.ConstantValue is { HasValue: true, Value: 32 }
                ? UnwrapOperation(binary.LeftOperand) : null;

        static bool Unpack(IOperation operation, out IOperation pack, out bool high)
        {
            pack = Narrow(operation, SpecialType.System_Int32);
            var shifted = Shift(pack, BinaryOperatorKind.RightShift);
            high = shifted != null;
            pack = shifted ?? pack;
            return pack?.Type?.SpecialType == SpecialType.System_UInt64;
        }

        (ExpressionSyntax Low, ExpressionSyntax High)? PackedOperands(IOperation operation)
        {
            if (UnwrapOperation(operation) is not IBinaryOperation binary || binary.OperatorKind != BinaryOperatorKind.Or
                || binary.Type?.SpecialType != SpecialType.System_UInt64 || binary.OperatorMethod != null)
                return null;
            var low = FloatOperand(Narrow(Narrow(binary.LeftOperand, SpecialType.System_UInt64), SpecialType.System_UInt32));
            var high = FloatOperand(Narrow(Narrow(Shift(binary.RightOperand, BinaryOperatorKind.LeftShift),
                SpecialType.System_UInt64), SpecialType.System_UInt32));
            return low != null && high != null ? (low, high) : null;
        }

        bool PureFloat(ExpressionSyntax expression, SyntaxNode scope = null)
        {
            var operation = UnwrapOperation(model.GetOperation(expression));
            if (operation?.ConstantValue.HasValue == true)
                return true;
            return operation is ILocalReferenceOperation or IParameterReferenceOperation
                && Unwrap(expression) is IdentifierNameSyntax name
                && SlotType(model.GetSymbolInfo(name).Symbol) != null
                && (scope == null || Stable(scope, model.GetSymbolInfo(name).Symbol));
        }

        TextChange? UnpackUse(IdentifierNameSyntax use, ILocalSymbol local, (ExpressionSyntax Low, ExpressionSyntax High) parts)
        {
            foreach (var ancestor in use.Ancestors().TakeWhile(node => node is ExpressionSyntax or ArgumentSyntax or ArgumentListSyntax))
            {
                if (ancestor is InvocationExpressionSyntax call && model.GetOperation(call) is IInvocationOperation operation
                    && IsBits(operation, "Int32BitsToSingle") && Unpack(operation.Arguments[0].Value, out var pack, out bool high)
                    && pack is ILocalReferenceOperation reference && Same(reference.Local, local) && ValueUse(call))
                {
                    if (call.Parent is ExpressionStatementSyntax statement)
                        return Remove(statement);
                    var operand = high ? parts.High : parts.Low;
                    if (operand is IdentifierNameSyntax name && !BindsTo(call.SpanStart, model.GetSymbolInfo(name).Symbol))
                        return null;
                    return Replace(call, "(" + operand + ")");
                }
            }
            return null;
        }

        static bool LinearRegion(BlockSyntax block, StatementSyntax definition, IdentifierNameSyntax[] uses)
        {
            if (uses.Any(use => !block.Span.Contains(use.Span) || use.SpanStart <= definition.Span.End))
                return false;
            int last = uses.Max(use => use.Span.End);
            return !block.DescendantNodes().Any(node =>
                (node is GotoStatementSyntax || node is LabeledStatementSyntax)
                && node.SpanStart >= definition.Span.End && node.SpanStart <= last);
        }

        bool IsBoxed(ILocalSymbol local)
        {
            var visited = new HashSet<ISymbol>(SymbolEqualityComparer.Default);
            while (local != null && visited.Add(local) && local.Type.SpecialType == SpecialType.System_Object
                && local.DeclaringSyntaxReferences.SingleOrDefault()?.GetSyntax() is VariableDeclaratorSyntax variable
                && variable.Initializer?.Value is ExpressionSyntax expression)
            {
                var conversion = model.GetConversion(expression);
                if (conversion.IsBoxing || UnwrapOperation(model.GetOperation(expression)) is IConversionOperation cast
                    && cast.Type?.SpecialType == SpecialType.System_Object && cast.Operand.Type?.IsValueType == true
                    && model.Compilation is CSharpCompilation compilation && compilation.ClassifyConversion(cast.Operand.Type, cast.Type).IsBoxing)
                    return true;
                local = model.GetSymbolInfo(Unwrap(expression)).Symbol as ILocalSymbol;
            }
            return false;
        }

        void Copies()
        {
            foreach (var statement in root.DescendantNodes().OfType<LocalDeclarationStatementSyntax>().Reverse())
            {
                if (statement.Declaration.Variables.Count != 1 || Covered(statement.Span)
                    || statement.Parent is not BlockSyntax block)
                    continue;
                var variable = statement.Declaration.Variables[0];
                if (model.GetDeclaredSymbol(variable) is not ILocalSymbol local)
                    continue;
                StatementSyntax definition = statement;
                var expression = variable.Initializer?.Value;
                IdentifierNameSyntax firstWrite = null;
                if (expression == null)
                {
                    int next = block.Statements.IndexOf(statement) + 1;
                    if (next >= block.Statements.Count || block.Statements[next] is not ExpressionStatementSyntax initialize
                        || initialize.Expression is not AssignmentExpressionSyntax assignment
                        || !assignment.IsKind(SyntaxKind.SimpleAssignmentExpression)
                        || assignment.Left is not IdentifierNameSyntax left || !Same(model.GetSymbolInfo(left).Symbol, local))
                        continue;
                    firstWrite = left;
                    definition = initialize;
                    expression = assignment.Right;
                }
                var source = Unwrap(expression);
                if (source is not IdentifierNameSyntax && source is not LiteralExpressionSyntax
                    && source is not PrefixUnaryExpressionSyntax)
                    continue;

                var scope = ExecutionScope(statement);
                var origin = source is IdentifierNameSyntax id ? model.GetSymbolInfo(id).Symbol : null;
                var constant = model.GetConstantValue(source);
                if (SlotType(origin) == null && !constant.HasValue)
                    continue;
                string rule = origin is ILocalSymbol box && local.Type.SpecialType == SpecialType.System_Object
                    && IsBoxed(box) ? "boxing" : "copy";
                if (!enabled.Contains(rule))
                    continue;
                if (scope == null || UnsafeStorage(statement, local) || !SimpleValueType(local.Type)
                    || !SameType(local.Type, model.GetTypeInfo(source).Type)
                    || (!constant.HasValue && !Stable(scope, origin)))
                {
                    Skip(rule, "unstable_storage_or_conversion");
                    continue;
                }

                var uses = Reads(scope, local).Where(use => use != firstWrite).ToArray();
                if (uses.Length == 0 || !LinearRegion(block, definition, uses)
                    || uses.Any(use => ExecutionScope(use) != scope || !ValueUse(use)
                        || constant.HasValue && !FixedConstantConsumer(use)
                        || origin != null && !BindsTo(use.SpanStart, origin)))
                {
                    Skip(rule, "observable_alias_or_context");
                    continue;
                }
                var changes = uses.Select(use => Replace(use, constant.HasValue ? "(" + source + ")" : source.ToString()))
                    .Prepend(Remove(statement));
                if (firstWrite != null)
                    changes = changes.Prepend(Remove(definition));
                if (Add(rule, changes.ToArray()))
                {
                    removedStorage.Add(statement.SpanStart);
                    if (origin != null)
                        pinned.Add(origin);
                }
            }
        }

        bool UnsafeStorage(LocalDeclarationStatementSyntax statement, ILocalSymbol local) =>
            local.RefKind != RefKind.None || local.IsConst || Quoted(statement) || pinned.Contains(local)
            || statement.UsingKeyword.RawKind != 0 || statement.Modifiers.Count != 0;

        bool FixedConstantConsumer(IdentifierNameSyntax use)
        {
            var parent = use.Parent;
            SyntaxNode value = use;
            while (parent is ParenthesizedExpressionSyntax)
            {
                value = parent;
                parent = parent.Parent;
            }
            return parent is ReturnStatementSyntax or YieldStatementSyntax
                || parent is AssignmentExpressionSyntax assignment && assignment.IsKind(SyntaxKind.SimpleAssignmentExpression)
                    && assignment.Right == value
                    && model.GetOperation(assignment) is ISimpleAssignmentOperation bound
                    && bound.Target.Type?.TypeKind is not (null or TypeKind.Dynamic)
                || parent is EqualsValueClauseSyntax clause && clause.Parent is VariableDeclaratorSyntax variable
                    && variable.Parent is VariableDeclarationSyntax declaration && !declaration.Type.IsVar;
        }

        void Initializers()
        {
            const string rule = "initializers";
            foreach (var statement in root.DescendantNodes().OfType<ExpressionStatementSyntax>())
            {
                if (statement.Expression is not AssignmentExpressionSyntax assignment
                    || !assignment.IsKind(SyntaxKind.SimpleAssignmentExpression)
                    || assignment.Left is not IdentifierNameSyntax name
                    || model.GetSymbolInfo(name).Symbol is not ILocalSymbol local
                    || model.GetConstantValue(assignment.Right) is not { HasValue: true, Value: int value }
                    || local.Type.SpecialType != SpecialType.System_Int32)
                    continue;
                var variable = local.DeclaringSyntaxReferences.SingleOrDefault()?.GetSyntax() as VariableDeclaratorSyntax;
                if (variable?.Initializer == null
                    || model.GetConstantValue(variable.Initializer.Value) is not { HasValue: true, Value: int initial })
                    continue;
                var scope = ExecutionScope(statement);
                if (value != initial || scope == null || statement.Parent is not BlockSyntax block
                    || variable.Parent?.Parent is not LocalDeclarationStatementSyntax definition || definition.Parent != block
                    || UnsafeStorage(definition, local) || removedStorage.Contains(definition.SpanStart)
                    || !LinearRegion(block, definition, new[] { name })
                    || Reads(scope, local).Any(use => use != name && (ExecutionScope(use) != scope
                        || !ValueUse(use) && !SameInitialization(use, block, initial))))
                {
                    Skip(rule, "value_may_have_changed");
                    continue;
                }
                Add(rule, Remove(statement));
            }
        }

        bool SameInitialization(IdentifierNameSyntax use, BlockSyntax block, int initial) =>
            use.Parent is AssignmentExpressionSyntax assignment && assignment.IsKind(SyntaxKind.SimpleAssignmentExpression)
            && assignment.Left == use && assignment.Parent is ExpressionStatementSyntax statement && statement.Parent == block
            && model.GetConstantValue(assignment.Right) is { HasValue: true, Value: int value } && value == initial;

        void Casts()
        {
            const string rule = "casts";
            foreach (var cast in root.DescendantNodes().OfType<CastExpressionSyntax>())
            {
                if (Covered(cast.Span))
                    continue;
                var operand = Unwrap(cast.Expression);
                if (model.GetOperation(cast) is not IConversionOperation conversion || !conversion.Conversion.IsIdentity
                    || !SameType(conversion.Type, conversion.Operand.Type) || !SimpleValueType(conversion.Type)
                    || operand is not (IdentifierNameSyntax or InvocationExpressionSyntax or MemberAccessExpressionSyntax)
                    || !ValueUse(cast) || !ValueUse(operand) || cast.Parent is ExpressionStatementSyntax
                    || conversion.Operand is IInvocationOperation { TargetMethod.IsGenericMethod: true }
                    || conversion.Operand.ConstantValue.HasValue)
                {
                    Skip(rule, "nonidentity_or_context_sensitive");
                    continue;
                }
                // Keep grouping and token boundaries even for a bare identifier.
                Add(rule, Replace(cast, "(" + operand + ")"));
            }
        }
    }
}
