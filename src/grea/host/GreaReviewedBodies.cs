using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;

internal static class GreaReviewedBodies
{
    public record Review(int Index, string Owner, string Name, string Declaration, string Body,
                         string Initializer, bool Compact, string[] Fields, string SourceSignature,
                         bool InitializerOnly);
    public record Source(string Text, Review[] Reviews);
    public record Job(string Mode, Source[] Sources);
    private record Member(SyntaxNode Node, TypeDeclarationSyntax Owner, string Name, BlockSyntax Body,
                          ConstructorInitializerSyntax Initializer, int HeadEnd);

    private static readonly CSharpParseOptions Options = new(LanguageVersion.Latest);

    private static int Main()
    {
        try
        {
            var job = JsonSerializer.Deserialize<Job>(Console.In.ReadToEnd(),
                new JsonSerializerOptions { PropertyNameCaseInsensitive = true });
            var results = job.Sources.Select(source => Process(job.Mode, source)).ToArray();
            Console.Write(JsonSerializer.Serialize(results));
            return 0;
        }
        catch (InvalidOperationException error)
        {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }

    private static object Process(string mode, Source source)
    {
        if (mode == "validate")
        {
            foreach (var review in source.Reviews) ValidateBody(review);
            return new {};
        }
        var tree = CSharpSyntaxTree.ParseText(source.Text, Options);
        CheckSyntax(tree.GetRoot(), "Candidate source");
        var members = tree.GetRoot().DescendantNodes().Select(AsMember).Where(m => m != null).ToArray();
        var changes = new List<TextChange>();
        var edits = new List<object>();
        foreach (var review in source.Reviews)
        {
            var member = Find(members, source.Text, review);
            if (mode == "inspect")
            {
                edits.Add(new { index = review.Index, text = member?.Node.ToString(),
                    declaration = member == null ? null : Header(source.Text, member) });
                continue;
            }
            if (member == null)
                throw new InvalidOperationException($"Missing or ambiguous member for method {review.Index}");
            ValidateBody(review);
            ReplaceMember(source.Text, changes, member, review, mode == "replay");
            int fields = ApplyFields(changes, member.Owner, review);
            edits.Add(new { index = review.Index, fields, declaration = Header(source.Text, member) });
        }
        if (mode == "inspect") return new { edits };
        var text = tree.GetText().WithChanges(changes).ToString();
        CheckSyntax(CSharpSyntaxTree.ParseText(text, Options).GetRoot(), "Patched source");
        return new { text, edits };
    }

    private static Member AsMember(SyntaxNode node)
    {
        if (node is MethodDeclarationSyntax method && method.Body != null)
        {
            var owner = (TypeDeclarationSyntax)method.Parent;
            var name = (method.ExplicitInterfaceSpecifier?.Name.ToString() is string iface ? iface + "." : "")
                       + method.Identifier.ValueText;
            return new(node, owner, name, method.Body, null, method.Body.SpanStart);
        }
        if (node is ConstructorDeclarationSyntax ctor && ctor.Body != null)
        {
            var name = ctor.Modifiers.Any(SyntaxKind.StaticKeyword) ? ".cctor" : ".ctor";
            return new(node, (TypeDeclarationSyntax)ctor.Parent, name, ctor.Body, ctor.Initializer,
                       ctor.ParameterList.Span.End);
        }
        if (node is AccessorDeclarationSyntax accessor && accessor.Body != null &&
            accessor.Parent?.Parent is BasePropertyDeclarationSyntax property &&
            property.Parent is TypeDeclarationSyntax type)
        {
            var name = property switch
            {
                PropertyDeclarationSyntax p => p.Identifier.ValueText,
                IndexerDeclarationSyntax _ => "Item",
                EventDeclarationSyntax e => e.Identifier.ValueText,
                _ => ""
            };
            return new(node, type, accessor.Keyword.ValueText + "_" + name, accessor.Body, null,
                       accessor.Body.SpanStart);
        }
        return null;
    }

    private static string OwnerName(TypeDeclarationSyntax owner)
    {
        var parts = owner.AncestorsAndSelf().Reverse().Select(node => node switch
        {
            BaseNamespaceDeclarationSyntax ns => string.Concat(ns.Name.DescendantTokens().Select(t => t.ValueText)),
            TypeDeclarationSyntax type => type.Identifier.ValueText +
                (type.Arity == 0 ? "" : "`" + type.Arity),
            _ => null
        });
        return string.Join(".", parts.Where(part => part != null));
    }

    private static string Header(string text, Member member)
    {
        if (member.Node is AccessorDeclarationSyntax accessor &&
            accessor.Parent?.Parent is BasePropertyDeclarationSyntax property)
            return text[property.SpanStart..property.AccessorList.OpenBraceToken.SpanStart].Trim() +
                " { " + text[accessor.SpanStart..member.HeadEnd].Trim();
        int start = member.Node.SpanStart;
        if (member.Node is MemberDeclarationSyntax declaration && declaration.AttributeLists.Count != 0)
            start = declaration.AttributeLists.Last().GetLastToken().GetNextToken().SpanStart;
        return text[start..member.HeadEnd].Trim();
    }

    private static IEnumerable<string> Tokens(string text) =>
        SyntaxFactory.ParseTokens(text).Select(token => token.Text);

    private static IEnumerable<string> Markers(Member member)
    {
        var body = member.Body.Statements;
        if (body.Count == 1 && body[0] is ThrowStatementSyntax statement &&
            statement.Expression is ObjectCreationExpressionSyntax creation &&
            creation.Type.ToString() == "System.NotSupportedException" &&
            creation.ArgumentList?.Arguments.Count == 1 &&
            creation.ArgumentList.Arguments[0].Expression is LiteralExpressionSyntax literal &&
            literal.Token.ValueText.StartsWith("GREA unrecovered source method ", StringComparison.Ordinal))
            yield return literal.Token.ValueText;
        if (member.Initializer == null) yield break;
        foreach (var token in member.Initializer.DescendantTokens())
            if (token.IsKind(SyntaxKind.StringLiteralToken) &&
                token.ValueText.StartsWith("GREA unrecovered base constructor ", StringComparison.Ordinal))
                yield return token.ValueText;
    }

    private static Member Find(Member[] members, string text, Review review)
    {
        var owned = members.Where(m => OwnerName(m.Owner) == review.Owner).ToArray();
        var sourceMarker = $"GREA unrecovered source method {review.Index}";
        var baseMarker = $"GREA unrecovered base constructor {review.Index}";
        var marked = owned.Where(m => Markers(m).Any(mark => mark == sourceMarker || mark == baseMarker)).ToArray();
        if (marked.Length > 1)
            throw new InvalidOperationException($"Duplicate generated marker for method {review.Index}");
        var named = owned.Where(m => m.Name.Replace("@", "") == review.Name.Replace("@", "") &&
            Markers(m).All(mark => mark == sourceMarker || mark == baseMarker)).ToArray();
        if (marked.Length == 1) named = named.Where(m => m == marked[0]).ToArray();
        if (review.Declaration != null)
            named = named.Where(m => Tokens(Header(text, m)).SequenceEqual(Tokens(review.Declaration))).ToArray();
        else if (review.SourceSignature != null && named.Length > 1)
            named = MatchOriginalParameters(named, review.SourceSignature);
        return named.Length == 1 ? named[0] : null;
    }

    // Dump namespaces and IL2CPP default-value spellings can differ from emitted C#.
    // This comparison is for reading current.cs and still requires exactly one candidate.
    private static Member[] MatchOriginalParameters(Member[] candidates, string signature)
    {
        int start = signature.IndexOf('(');
        int end = signature.LastIndexOf(')');
        if (start < 0 || end < start) return Array.Empty<Member>();
        int arity = 0;
        if (signature[..start].EndsWith(">"))
        {
            int generic = signature.LastIndexOf('<', start);
            if (generic < 0) return Array.Empty<Member>();
            arity = 1 + signature[generic..start].Count(c => c == ',');
        }
        var parameters = SyntaxFactory.ParseParameterList(signature[start..(end + 1)], options: Options);
        if (parameters.ContainsDiagnostics) return Array.Empty<Member>();
        return candidates.Where(member => member.Node is BaseMethodDeclarationSyntax method &&
            (method is MethodDeclarationSyntax m ? m.Arity : 0) == arity &&
            ParameterShape(method.ParameterList).SequenceEqual(ParameterShape(parameters))).ToArray();
    }

    private static IEnumerable<string> ParameterShape(ParameterListSyntax parameters)
    {
        foreach (var parameter in parameters.Parameters)
        {
            var type = parameter.Type?.ReplaceNodes(parameter.Type.DescendantNodesAndSelf().OfType<NameSyntax>(),
                (original, rewritten) => rewritten switch
                {
                    QualifiedNameSyntax q => q.Right,
                    AliasQualifiedNameSyntax q => q.Name,
                    _ => rewritten
                });
            yield return string.Join(" ", parameter.Modifiers.Select(t => t.ValueText)
                .Concat(type?.DescendantTokens().Select(t => t.ValueText) ?? Array.Empty<string>()));
        }
    }

    private static void CheckSyntax(SyntaxNode node, string label)
    {
        var error = node.GetDiagnostics().FirstOrDefault(d => d.Severity == DiagnosticSeverity.Error);
        if (error != null) throw new InvalidOperationException($"{label}: {error}");
    }

    private static void ValidateBody(Review review)
    {
        string wrapped = "{\n" + review.Body + "\n}";
        var block = SyntaxFactory.ParseStatement(wrapped, options: Options);
        CheckSyntax(block, $"Reviewed body {review.Index}");
        if (block is not BlockSyntax || block.Span.Length != wrapped.Length ||
            block.ContainsDirectives || block.DescendantTokens().Any(t =>
                (t.IsKind(SyntaxKind.IdentifierToken) && t.ValueText == "GreaGap") ||
                (t.IsKind(SyntaxKind.StringLiteralToken) && t.ValueText.StartsWith("GREA unrecovered "))))
            throw new InvalidOperationException($"Expected complete gap-free statements for method {review.Index}");
    }

    private static void ReplaceMember(string text, List<TextChange> changes, Member member, Review review,
                                      bool replay)
    {
        var span = member.Body.Span;
        string prefix = "";
        if (review.Initializer == null && Markers(member).Contains($"GREA unrecovered base constructor {review.Index}"))
            throw new InvalidOperationException($"Missing initializer review for method {review.Index}");
        if (review.Initializer != null || review.Compact)
        {
            if (member.Node is not ConstructorDeclarationSyntax ctor || member.Name != ".ctor")
                throw new InvalidOperationException($"Initializer and compact layout require an instance constructor ({review.Index})");
            string initializer = review.Initializer?.Trim() ?? member.Initializer?.ToString() ?? "";
            var parsed = SyntaxFactory.ParseMemberDeclaration("Owner()" + initializer + " {}", options: Options);
            if (parsed is not ConstructorDeclarationSyntax candidate || candidate.ContainsDiagnostics ||
                candidate.ContainsDirectives || candidate.Body?.Statements.Count != 0 ||
                (initializer.Length != 0 && candidate.Initializer == null))
                throw new InvalidOperationException($"Invalid constructor initializer for method {review.Index}");
            if (replay && member.Initializer != null &&
                !Markers(member).Contains($"GREA unrecovered base constructor {review.Index}") &&
                !member.Initializer.IsEquivalentTo(candidate.Initializer))
                throw new InvalidOperationException($"Conflicting constructor initializer for method {review.Index}");
            prefix = (initializer.Length != 0 ? " " + initializer : "") + " ";
            if (review.InitializerOnly)
            {
                AddChange(changes, new(TextSpan.FromBounds(ctor.ParameterList.Span.End, span.Start), prefix));
                return;
            }
            span = TextSpan.FromBounds(ctor.ParameterList.Span.End, span.End);
        }
        int line = text.LastIndexOf('\n', member.Node.SpanStart) + 1;
        var indent = new string(text[line..member.Node.SpanStart].TakeWhile(c => c == ' ' || c == '\t').ToArray());
        string eol = text.Contains("\r\n") ? "\r\n" : "\n";
        string body = review.Body.TrimEnd().Replace("\r\n", "\n").Replace("\n", eol);
        string block = review.Compact && !body.Contains('\n') && !body.TrimStart().StartsWith("//")
            ? "{ " + body.Trim() + " }"
            : "{" + eol + body + eol + indent + "}";
        AddChange(changes, new(span, prefix + block));
    }

    private static int ApplyFields(List<TextChange> changes, TypeDeclarationSyntax owner, Review review)
    {
        if (review.Fields.Length != 0 && review.Name != ".ctor" && review.Name != ".cctor")
            throw new InvalidOperationException($"Field initializers require a constructor ({review.Index})");
        foreach (string field in review.Fields)
        {
            var parsed = SyntaxFactory.ParseMemberDeclaration(field, options: Options) as FieldDeclarationSyntax;
            if (parsed == null || parsed.ContainsDiagnostics || parsed.ContainsDirectives ||
                parsed.Declaration.Variables.Count != 1 || parsed.Declaration.Variables[0].Initializer == null)
                throw new InvalidOperationException($"Invalid reviewed field declaration in method {review.Index}");
            var desired = parsed.Declaration.Variables[0];
            var fields = owner.Members.OfType<FieldDeclarationSyntax>()
                .SelectMany(f => f.Declaration.Variables.Select(v => (field: f, variable: v)))
                .Where(pair => pair.variable.Identifier.ValueText == desired.Identifier.ValueText).ToArray();
            if (fields.Length != 1)
                throw new InvalidOperationException($"Missing or ambiguous field {desired.Identifier.ValueText} in method {review.Index}");
            var (existingField, variable) = fields[0];
            if (existingField.Modifiers.Any(SyntaxKind.StaticKeyword) != (review.Name == ".cctor"))
                throw new InvalidOperationException($"Field staticness disagrees with method {review.Index}");
            if (variable.Initializer != null)
            {
                if (!variable.Initializer.IsEquivalentTo(desired.Initializer))
                    throw new InvalidOperationException($"Conflicting initializer for field {variable.Identifier.ValueText}");
                continue;
            }
            AddChange(changes, new(new TextSpan(variable.Span.End, 0), " = " + desired.Initializer.Value));
        }
        return review.Fields.Length;
    }

    private static void AddChange(List<TextChange> changes, TextChange change)
    {
        foreach (var previous in changes)
        {
            if (previous.Span == change.Span && change.Span.Length == 0 && previous.NewText == change.NewText)
                return;
            if (previous.Span == change.Span || previous.Span.OverlapsWith(change.Span))
                throw new InvalidOperationException("Reviewed edits overlap");
        }
        changes.Add(change);
    }
}
