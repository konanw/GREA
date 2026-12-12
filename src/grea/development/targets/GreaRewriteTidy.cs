using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;
using Microsoft.CodeAnalysis.Text;

static partial class GreaRewriteDelift
{
    static partial void PlanTidy(CSharpCompilation compilation, (SourceSpec Spec, SyntaxTree Tree)[] inputs,
        string[] rules, JsonElement complexityLimits, TidyEvidence evidence,
        Dictionary<SyntaxTree, (SyntaxTree Tree, FileRow Row)> edits)
    {
        var limits = complexityLimits.Deserialize<GreaExpressionComplexity.Limits>(Json);
        var enabled = rules.ToHashSet(StringComparer.Ordinal);
        var reflected = new HashSet<string>(StringComparer.Ordinal);
        if (enabled.Contains("closures"))
            foreach (var file in inputs)
                foreach (var token in file.Tree.GetRoot().DescendantTokens())
                    if (token.Value is string value && GeneratedName.IsMatch(value) && token.Text != value
                        && !token.IsKind(SyntaxKind.IdentifierToken))
                        reflected.Add(value);

        foreach (var (source, tree) in inputs)
        {
            if (source.Logical != null)
            {
                var plan = new TidyPlan(compilation.GetSemanticModel(tree), tree, enabled, reflected);
                edits.Add(tree, plan.Build(evidence, limits));
            }
        }
    }

    sealed partial class TidyPlan
    {
        readonly SemanticModel model;
        readonly SyntaxTree tree;
        readonly SyntaxNode root;
        readonly SourceText text;
        readonly HashSet<string> enabled;
        readonly HashSet<string> reflected;
        readonly Dictionary<string, int> counts = new(StringComparer.Ordinal);
        readonly Dictionary<string, int> skipped = new(StringComparer.Ordinal);
        readonly List<(string Rule, TextChange Change)> edits = new();
        readonly List<NameRow> names = new();
        readonly Dictionary<SyntaxNode, ILookup<string, IdentifierNameSyntax>> identifiers = new();
        readonly HashSet<ISymbol> pinned = new(SymbolEqualityComparer.Default);
        readonly HashSet<int> removedStorage = new();

        public TidyPlan(SemanticModel model, SyntaxTree tree, HashSet<string> enabled, HashSet<string> reflected)
        {
            this.model = model;
            this.tree = tree;
            this.enabled = enabled;
            this.reflected = reflected;
            text = tree.GetText();
            root = tree.GetRoot();
        }

        public (SyntaxTree, FileRow) Build(TidyEvidence evidence, GreaExpressionComplexity.Limits limits)
        {
            if (root.ContainsDirectives)
                Increment(skipped, "preprocessor_directive");
            else if (enabled.Count > 0)
            {
                if (enabled.Contains("closures"))
                    Closures();
                if (enabled.Contains("float-bits"))
                    FloatBits();
                if (enabled.Contains("copy") || enabled.Contains("boxing"))
                    Copies();
                if (enabled.Contains("initializers"))
                    Initializers();
                if (enabled.Contains("casts"))
                    Casts();
            }

            if (edits.Count > 0 && HasCallerSensitiveSite(root, model))
            {
                foreach (var (rule, count) in counts)
                    Increment(skipped, rule + ":caller_source_information", count);
                edits.Clear();
                counts.Clear();
                names.Clear();
            }

            var ordered = edits.OrderBy(edit => edit.Change.Span.Start).ToArray();
            string before = ContentHash(text);
            var methods = new List<MethodRow>();
            if (ordered.Length == 0)
                return (tree, new FileRow(tree.FilePath, false, before, before, counts, skipped, methods));

            var candidate = text.WithChanges(ordered.Select(edit => edit.Change));
            var candidateTree = tree.WithChangedText(candidate);
            var complexity = GreaExpressionComplexity.Find(candidateTree.GetRoot(), limits);
            if (complexity.Length > 0)
            {
                Increment(skipped, "expression_complexity");
                foreach (var (rule, count) in counts)
                    Increment(skipped, rule + ":expression_complexity", count);
                counts.Clear();
                return (tree, new FileRow(tree.FilePath, false, before, before, counts, skipped, methods, complexity));
            }

            evidence.Names.AddRange(names);
            int index = 0;
            foreach (var method in root.DescendantNodes().OfType<BaseMethodDeclarationSyntax>())
            {
                while (index < ordered.Length && ordered[index].Change.Span.End <= method.SpanStart)
                    index++;
                var inside = ordered.Skip(index).TakeWhile(edit => edit.Change.Span.Start < method.Span.End)
                    .Where(edit => method.Span.Contains(edit.Change.Span)).ToArray();
                if (inside.Length == 0)
                    continue;
                string name = method.Ancestors().OfType<TypeDeclarationSyntax>().FirstOrDefault()?.Identifier.ValueText
                    + "." + MethodName(method);
                int line = text.Lines.GetLineFromPosition(method.SpanStart).LineNumber + 1;
                var rules = inside.GroupBy(edit => edit.Rule).ToDictionary(group => group.Key, group => group.Count());
                var original = text.GetSubText(method.Span);
                var replacement = original.WithChanges(inside.Select(edit => new TextChange(
                    new TextSpan(edit.Change.Span.Start - method.SpanStart, edit.Change.Span.Length), edit.Change.NewText)));
                methods.Add(new MethodRow(name, line, original.Lines.Count - replacement.Lines.Count, rules));
                if (replacement.Length > 0)
                    evidence.Sample(model.Compilation.AssemblyName, tree.FilePath, name, line, original, replacement,
                        rules.Keys.ToArray());
            }
            return (candidateTree,
                new FileRow(tree.FilePath, true, before, ContentHash(candidate), counts, skipped, methods));
        }

        void Skip(string rule, string reason) => Increment(skipped, rule + ":" + reason);

        bool Add(string rule, params TextChange[] changes)
        {
            if (changes.Any(change => !Plain(change.Span)))
            {
                Skip(rule, "comment_in_edit");
                return false;
            }
            if (changes.Any(change => Overlaps(change.Span)))
            {
                Skip(rule, "overlapping_edit");
                return false;
            }
            foreach (var change in changes)
                edits.Add((rule, change));
            Increment(counts, rule);
            return true;
        }

        bool Covered(TextSpan span) => edits.Any(edit => edit.Change.Span.Contains(span));

        bool Overlaps(TextSpan span) => edits.Any(edit => edit.Change.Span.OverlapsWith(span));

        bool Plain(TextSpan span) => root.DescendantTrivia(span).All(trivia =>
            !trivia.Span.OverlapsWith(span) || trivia.IsKind(SyntaxKind.WhitespaceTrivia)
            || trivia.IsKind(SyntaxKind.EndOfLineTrivia));

        static TextChange Replace(SyntaxNode node, string replacement) => new(node.Span, replacement);

        TextChange Remove(SyntaxNode node)
        {
            // Remove indentation and the newline only when this node occupies complete lines.
            var first = text.Lines.GetLineFromPosition(node.SpanStart);
            var last = text.Lines.GetLineFromPosition(node.Span.End);
            var leading = TextSpan.FromBounds(first.Start, node.SpanStart);
            var trailing = TextSpan.FromBounds(node.Span.End, last.End);
            if (string.IsNullOrWhiteSpace(text.ToString(leading)) && string.IsNullOrWhiteSpace(text.ToString(trailing)))
                return new TextChange(TextSpan.FromBounds(first.Start, last.EndIncludingLineBreak), "");
            int end = node.Span.End;
            while (end < last.End && (text[end] == ' ' || text[end] == '\t'))
                end++;
            return new TextChange(TextSpan.FromBounds(node.SpanStart, end), "");
        }

        bool BindsTo(int position, ISymbol symbol)
        {
            var visible = model.LookupSymbols(position, name: symbol.Name);
            return visible.Length == 1 && Same(visible[0], symbol);
        }

        static bool Same(ISymbol left, ISymbol right) => SymbolEqualityComparer.Default.Equals(left, right);
        static bool SameType(ITypeSymbol left, ITypeSymbol right) => left != null && right != null
            && SymbolEqualityComparer.IncludeNullability.Equals(left, right)
            && left.ToDisplayString() == right.ToDisplayString();
        static SyntaxNode ExecutionScope(SyntaxNode node) => node.Ancestors().FirstOrDefault(parent =>
            parent is BaseMethodDeclarationSyntax or AccessorDeclarationSyntax or LocalFunctionStatementSyntax
                or AnonymousFunctionExpressionSyntax or MemberDeclarationSyntax);
        static bool Quoted(SyntaxNode node) => node.Ancestors().Any(parent =>
            parent is AnonymousFunctionExpressionSyntax or QueryExpressionSyntax);

        IEnumerable<IdentifierNameSyntax> Reads(SyntaxNode scope, ISymbol symbol)
        {
            if (!identifiers.TryGetValue(scope, out var index))
                identifiers[scope] = index = scope.DescendantNodes().OfType<IdentifierNameSyntax>()
                    .ToLookup(node => node.Identifier.ValueText, StringComparer.Ordinal);
            return index[symbol.Name].Where(node => Same(model.GetSymbolInfo(node).Symbol, symbol));
        }

        // If this expression can denote storage or compiler-generated source text, substituting a
        // same-typed value is insufficient. Walk through the containing expression to its consumer.
        bool ValueUse(ExpressionSyntax node)
        {
            if (Quoted(node))
                return false;
            SyntaxNode inner = node;
            for (var parent = node.Parent; parent != null; inner = parent, parent = parent.Parent)
            {
                switch (parent)
                {
                    case RefExpressionSyntax or MakeRefExpressionSyntax or FixedStatementSyntax:
                        return false;
                    case PrefixUnaryExpressionSyntax prefix when prefix.IsKind(SyntaxKind.AddressOfExpression)
                        || prefix.IsKind(SyntaxKind.PreIncrementExpression) || prefix.IsKind(SyntaxKind.PreDecrementExpression):
                    case PostfixUnaryExpressionSyntax postfix when postfix.IsKind(SyntaxKind.PostIncrementExpression)
                        || postfix.IsKind(SyntaxKind.PostDecrementExpression):
                        return false;
                    case AssignmentExpressionSyntax assignment when assignment.Left == inner:
                        return false;
                    case ArgumentSyntax argument:
                        if (argument.RefKindKeyword.RawKind != 0)
                            return false;
                        if (model.GetOperation(argument) is IArgumentOperation operation)
                            return operation.Parameter?.RefKind == RefKind.None && !InsideNameof(argument);
                        if (argument.Parent?.Parent is ElementAccessExpressionSyntax element
                            && model.GetOperation(element) is IArrayElementReferenceOperation)
                            return true;
                        return false;
                    case InterpolatedStringExpressionSyntax:
                        return false;
                    case InvocationExpressionSyntax invocation when InsideNameof(invocation):
                        return false;
                    case MemberAccessExpressionSyntax member when member.Expression == inner
                        && model.GetTypeInfo(member.Expression).Type?.IsValueType == true:
                        if (member.Parent is InvocationExpressionSyntax call
                            && model.GetSymbolInfo(call).Symbol is IMethodSymbol target
                            && (target.ReducedFrom?.Parameters[0].RefKind ?? RefKind.None) != RefKind.None)
                            return false;
                        break;
                    case StatementSyntax or ArrowExpressionClauseSyntax or EqualsValueClauseSyntax:
                        return true;
                }
            }
            return true;
        }

        bool InsideNameof(SyntaxNode node) => node.AncestorsAndSelf().OfType<InvocationExpressionSyntax>()
            .Any(call => call.Expression is IdentifierNameSyntax name && name.Identifier.ValueText == "nameof"
                && model.GetOperation(call) is INameOfOperation);
    }
}
