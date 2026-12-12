using System;
using System.Collections.Generic;
using System.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

static class GreaExpressionComplexity
{
    internal sealed record Limits(int MaxExpressionDepth, int MaxBinaryChain, int MaxStatementDepth);
    internal sealed record Finding(string Kind, string Member, int MemberLine,
        int ExpressionDepth, int BinaryChain, int StatementDepth,
        int? ExpressionDepthLine, int? BinaryChainLine, int? StatementDepthLine);

    sealed class Peaks
    {
        public (int Depth, int Position) Expression, Binary, Statement;
    }

    readonly record struct Work(SyntaxNode Node, SyntaxNode Owner, int Expression, int Binary, int Statement);

    internal static Finding[] Find(SyntaxNode root, Limits limits)
    {
        var pending = new Stack<Work>();
        var violations = new Dictionary<SyntaxNode, Peaks>();
        pending.Push(new(root, root, 0, 0, 0));
        while (pending.TryPop(out var work))
        {
            var (node, owner, expression, binary, statement) = work;
            if (IsOwner(node))
            {
                owner = node;
                expression = binary = statement = 0;
            }
            if (node is StatementSyntax)
            {
                expression = 0;
                if (node is not BlockSyntax)
                    statement++;
            }
            if (node is ExpressionSyntax)
                expression++;
            // Parentheses group a chain without breaking it. Other syntax separates binary operands.
            binary = node switch
            {
                BinaryExpressionSyntax => binary + 1,
                ParenthesizedExpressionSyntax => binary,
                _ => 0
            };
            if (expression > limits.MaxExpressionDepth || binary > limits.MaxBinaryChain
                || statement > limits.MaxStatementDepth)
            {
                if (!violations.TryGetValue(owner, out var peaks))
                    violations.Add(owner, peaks = new());
                Record(ref peaks.Expression, expression, limits.MaxExpressionDepth, node.SpanStart);
                Record(ref peaks.Binary, binary, limits.MaxBinaryChain, node.SpanStart);
                if (node is StatementSyntax and not BlockSyntax)
                    Record(ref peaks.Statement, statement, limits.MaxStatementDepth, node.SpanStart);
            }
            foreach (var child in node.ChildNodes())
                pending.Push(new(child, owner, expression, binary, statement));
        }

        if (violations.Count == 0)
            return Array.Empty<Finding>();
        var lines = root.SyntaxTree.GetText().Lines;
        int Line(int position) => lines.GetLineFromPosition(position).LineNumber + 1;
        int? PeakLine((int Depth, int Position) peak) => peak.Depth == 0 ? null : Line(peak.Position);
        return violations.OrderBy(pair => pair.Key.SpanStart).Select(pair =>
        {
            var (owner, peaks) = pair;
            return new Finding(owner.Kind().ToString(), MemberName(owner), Line(owner.SpanStart),
                peaks.Expression.Depth, peaks.Binary.Depth, peaks.Statement.Depth,
                PeakLine(peaks.Expression), PeakLine(peaks.Binary), PeakLine(peaks.Statement));
        }).ToArray();
    }

    static void Record(ref (int Depth, int Position) peak, int depth, int limit, int position)
    {
        if (depth > limit && (depth > peak.Depth || depth == peak.Depth && position < peak.Position))
            peak = (depth, position);
    }

    static bool IsOwner(SyntaxNode node) => node is BaseMethodDeclarationSyntax or BasePropertyDeclarationSyntax
        or AccessorDeclarationSyntax or LocalFunctionStatementSyntax or GlobalStatementSyntax
        or EnumMemberDeclarationSyntax or VariableDeclaratorSyntax { Parent.Parent: BaseFieldDeclarationSyntax };

    static string MemberName(SyntaxNode node) => node switch
    {
        MethodDeclarationSyntax method => method.Identifier.ValueText,
        ConstructorDeclarationSyntax constructor => constructor.Identifier.ValueText,
        DestructorDeclarationSyntax destructor => destructor.Identifier.ValueText,
        LocalFunctionStatementSyntax local => local.Identifier.ValueText,
        PropertyDeclarationSyntax property => property.Identifier.ValueText,
        EventDeclarationSyntax evt => evt.Identifier.ValueText,
        IndexerDeclarationSyntax => "this",
        AccessorDeclarationSyntax accessor => MemberName(accessor.Parent.Parent) + "." + accessor.Keyword.ValueText,
        OperatorDeclarationSyntax op => "operator " + op.OperatorToken.Text,
        ConversionOperatorDeclarationSyntax conversion => "operator " + conversion.Type,
        EnumMemberDeclarationSyntax member => member.Identifier.ValueText,
        VariableDeclaratorSyntax variable => variable.Identifier.ValueText,
        _ => node.Kind().ToString()
    };
}
