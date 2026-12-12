using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection.Metadata;
using ICSharpCode.Decompiler.CSharp;
using ICSharpCode.Decompiler.Documentation;
using ICSharpCode.Decompiler.TypeSystem;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;
using Ast = ICSharpCode.Decompiler.CSharp.Syntax;

static partial class GreaRewriteRoundtrip
{
    sealed record DecodedBody(BlockSyntax Block, string[] Parameters, string[] TypeParameters, bool IsAsync, bool IsUnsafe,
        bool ConstructorInitializersMoved);

    static Dictionary<string, DecodedBody> DecodeBodies(CSharpDecompiler decompiler, TypeDefinitionHandle handle,
        CSharpParseOptions parse)
    {
        var tree = decompiler.DecompileTypes(new[] { handle });
        var result = new Dictionary<string, DecodedBody>(Ordinal);
        foreach (var node in tree.Descendants.OfType<Ast.EntityDeclaration>())
        {
            var body = node switch
            {
                Ast.MethodDeclaration method => method.Body,
                Ast.ConstructorDeclaration constructor => constructor.Body,
                Ast.OperatorDeclaration op => op.Body,
                Ast.DestructorDeclaration destructor => destructor.Body,
                Ast.Accessor accessor => accessor.Body,
                _ => null
            };
            if (body == null || body.IsNull || node.GetSymbol() is not IMethod symbol)
                continue;
            bool initializersMoved = node is Ast.ConstructorDeclaration && node.Parent is Ast.TypeDeclaration type
                && type.Members.OfType<Ast.EntityDeclaration>().Any(member =>
                    member.Modifiers.HasFlag(Ast.Modifiers.Static) == symbol.IsStatic && HasDecodedInitializer(member));
            // Parse the isolated body before it is inserted into the original lexical scope.
            if (SyntaxFactory.ParseStatement(body.ToString(), options: parse) is not BlockSyntax block || block.ContainsDiagnostics)
                continue;
            bool requiresUnsafe = node.Modifiers.HasFlag(Ast.Modifiers.Unsafe)
                || node.Ancestors.OfType<Ast.EntityDeclaration>().Any(parent => parent.Modifiers.HasFlag(Ast.Modifiers.Unsafe));
            result.TryAdd(IdStringProvider.GetIdString(symbol), new DecodedBody(block,
                symbol.Parameters.Select(parameter => parameter.Name).ToArray(),
                symbol.TypeParameters.Select(parameter => parameter.Name).ToArray(),
                node.Modifiers.HasFlag(Ast.Modifiers.Async), requiresUnsafe, initializersMoved));
        }
        return result;
    }

    static bool HasDecodedInitializer(Ast.EntityDeclaration member) => member switch
    {
        Ast.FieldDeclaration field => !field.Modifiers.HasFlag(Ast.Modifiers.Const)
            && field.Variables.Any(variable => !variable.Initializer.IsNull),
        Ast.PropertyDeclaration property => !property.Initializer.IsNull,
        _ => false
    };

    sealed class MemberProjection
    {
        sealed record Entry(SyntaxNode Node, IMethodSymbol Symbol, string[] Markers)
        {
            public string Result = "body_unavailable";
            public int CandidateStart;
        }
        public sealed record MemberRow(string Kind, string Signature, int Line, string Action, string Reason,
            string[] GapMarkers, string BeforeSha256, int SourceStart, int SourceLength, int? CandidateStart);

        readonly SourceText source;
        readonly string eol;
        readonly Entry[] entries;

        public MemberProjection(SemanticModel model, CompilationUnitSyntax root, string[] markers)
        {
            source = root.SyntaxTree.GetText();
            var firstLine = source.Lines[0];
            eol = firstLine.SpanIncludingLineBreak.Length - firstLine.Span.Length == 2 ? "\r\n" : "\n";
            entries = root.DescendantNodes().Where(IsCallable).Select(node => new Entry(node,
                Symbol(model, node), FindMarkers(node, markers))).ToArray();
        }

        public bool HasGap => entries.Any(entry => entry.Markers.Length != 0);

        static bool IsCallable(SyntaxNode node) =>
            node is BaseMethodDeclarationSyntax or AccessorDeclarationSyntax or LocalFunctionStatementSyntax
                or PropertyDeclarationSyntax { ExpressionBody: not null }
                or IndexerDeclarationSyntax { ExpressionBody: not null };

        static IMethodSymbol Symbol(SemanticModel model, SyntaxNode node) => model.GetDeclaredSymbol(node) switch
        {
            IMethodSymbol method => method,
            IPropertySymbol property => property.GetMethod,
            _ => null
        };

        string[] FindMarkers(SyntaxNode node, string[] markers)
        {
            if (markers.Length == 0)
                return Array.Empty<string>();
            var text = source.ToString(node.FullSpan);
            return markers.Where(marker => text.Contains(marker, StringComparison.Ordinal)).ToArray();
        }

        static (BlockSyntax Block, ArrowExpressionClauseSyntax Arrow, SyntaxToken Semicolon) Body(SyntaxNode node) =>
            node switch
            {
                BaseMethodDeclarationSyntax method => (method.Body, method.ExpressionBody, method.SemicolonToken),
                AccessorDeclarationSyntax accessor => (accessor.Body, accessor.ExpressionBody, accessor.SemicolonToken),
                PropertyDeclarationSyntax property => (null, property.ExpressionBody, property.SemicolonToken),
                IndexerDeclarationSyntax indexer => (null, indexer.ExpressionBody, indexer.SemicolonToken),
                _ => default
            };

        static bool HasSourceInitializers(IMethodSymbol method) => method.ContainingType.GetMembers().Any(member =>
            member.IsStatic == method.IsStatic && member is not IFieldSymbol { IsConst: true }
            && member.DeclaringSyntaxReferences.Any(reference =>
                reference.GetSyntax() is VariableDeclaratorSyntax { Initializer: not null }
                    or PropertyDeclarationSyntax { Initializer: not null }));

        public string Apply(IEnumerable<KeyValuePair<string, DecodedBody>> decoded)
        {
            var bodies = decoded.ToDictionary(pair => pair.Key, pair => pair.Value, Ordinal);
            var edits = new List<TextChange>();
            var containing = new Dictionary<SyntaxNode, Entry>();
            foreach (var entry in entries)
            {
                var node = entry.Node;
                var owner = node.Ancestors().FirstOrDefault(IsCallable);
                if (entry.Markers.Length > 0)
                    entry.Result = "gap_marker";
                else if (owner != null)
                    entry.Result = WasRewritten(containing[owner]) ? "decompiled_container" : "preserved_container";
                else
                    entry.Result = PlanBody(entry, bodies, edits);
                containing.Add(node, entry);
            }
            var candidate = source.WithChanges(edits);
            int offset = 0, index = 0;
            // Entries and edits follow source order; only earlier edits can shift a preserved span.
            foreach (var entry in entries.Where(entry => !WasRewritten(entry)))
            {
                var span = entry.Node.FullSpan;
                while (index < edits.Count && edits[index].Span.End <= span.Start)
                {
                    var edit = edits[index++];
                    offset += edit.NewText.Length - edit.Span.Length;
                }
                entry.CandidateStart = span.Start + offset;
                if (!Ordinal.Equals(source.ToString(span), candidate.ToString(new(entry.CandidateStart, span.Length))))
                    throw new InvalidOperationException("Member projection modified preserved source text.");
            }
            return candidate.ToString();
        }

        static bool WasRewritten(Entry entry) => entry.Result is "decompiled_body" or "decompiled_container";

        string PlanBody(Entry entry, Dictionary<string, DecodedBody> bodies, List<TextChange> edits)
        {
            var (block, arrow, semicolon) = Body(entry.Node);
            if (block == null && arrow == null)
                return "source_declaration";
            if (entry.Symbol?.GetDocumentationCommentId() is not string id || !bodies.TryGetValue(id, out var decoded))
                return "body_unavailable";
            if (entry.Symbol.IsAsync != decoded.IsAsync
                || !entry.Symbol.Parameters.Select(parameter => parameter.Name).SequenceEqual(decoded.Parameters, Ordinal)
                || !entry.Symbol.TypeParameters.Select(parameter => parameter.Name).SequenceEqual(decoded.TypeParameters, Ordinal))
                return "body_signature_mismatch";
            if (decoded.IsUnsafe && !entry.Node.AncestorsAndSelf().SelectMany(node => node.ChildTokens())
                .Any(token => token.IsKind(SyntaxKind.UnsafeKeyword)))
                return "unsafe_context_required";
            if (entry.Node is ConstructorDeclarationSyntax
                && (decoded.ConstructorInitializersMoved || HasSourceInitializers(entry.Symbol)))
                return "constructor_initializers";

            var span = block?.Span ?? TextSpan.FromBounds(arrow.SpanStart, semicolon.Span.End);
            var line = source.Lines.GetLineFromPosition(entry.Node.SpanStart);
            string indent = new(source.ToString(TextSpan.FromBounds(line.Start, entry.Node.SpanStart))
                .TakeWhile(c => c == ' ' || c == '\t').ToArray());
            // A property expressed with an arrow has no explicit getter to receive the block.
            bool addGetter = entry.Node is BasePropertyDeclarationSyntax;
            string bodyIndent = addGetter ? indent + "\t" : indent;
            var formatted = SourceText.From(decoded.Block.ToFullString()).WithChanges(decoded.Block.DescendantTrivia()
                .Where(trivia => trivia.IsKind(SyntaxKind.EndOfLineTrivia))
                .Select(trivia => new TextChange(trivia.Span, eol + bodyIndent))).ToString().Trim();
            string replacement = addGetter ? "{" + eol + bodyIndent + "get" + eol + bodyIndent + formatted + eol + indent + "}"
                : formatted;
            if (Ordinal.Equals(source.ToString(span), replacement))
                return "identical_body";
            edits.Add(new(span, replacement));
            return "decompiled_body";
        }

        public MemberRow[] Report(string fileSkip) => entries.Select(entry =>
        {
            var node = entry.Node;
            bool rewritten = fileSkip == null && WasRewritten(entry);
            var signature = entry.Symbol?.GetDocumentationCommentId() ?? entry.Symbol?.ToDisplayString() ?? node.Kind().ToString();
            var span = node.FullSpan;
            int? candidateStart = rewritten ? null : fileSkip == null ? entry.CandidateStart : span.Start;
            return new MemberRow(node.Kind().ToString(), signature,
                source.Lines.GetLineFromPosition(node.SpanStart).LineNumber + 1, rewritten ? "rewritten" : "preserved",
                entry.Markers.Length != 0 ? "gap_marker" : fileSkip ?? entry.Result, entry.Markers,
                rewritten ? null : Digest(Utf8.GetBytes(source.ToString(span))), span.Start, span.Length, candidateStart);
        }).ToArray();
    }
}
