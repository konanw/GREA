using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;

static class GreaRewriteNameLiteralScan
{
    sealed record Request(string[] Names, Dictionary<string, string> Sources);
    sealed record Hit(string Path, int Start, int End, string Value);
    const string CloneSuffix = "(Clone)";

    static void Main(string[] args)
    {
        var request = JsonSerializer.Deserialize<Request>(File.ReadAllText(args[0]));
        var names = request.Names.ToHashSet(StringComparer.Ordinal);
        var hits = new List<Hit>();
        foreach (var (path, source) in request.Sources)
            Collect(File.ReadAllText(source), path, 0, names, hits);
        File.WriteAllText(args[1], JsonSerializer.Serialize(hits));
    }

    static void Collect(string text, string path, int offset, HashSet<string> names, List<Hit> hits)
    {
        var root = CSharpSyntaxTree.ParseText(text).GetRoot();
        foreach (var token in root.DescendantTokens(descendIntoTrivia: true))
        {
            var kind = token.Kind();
            bool utf8 = kind is SyntaxKind.Utf8StringLiteralToken or SyntaxKind.Utf8SingleLineRawStringLiteralToken
                or SyntaxKind.Utf8MultiLineRawStringLiteralToken;
            if (!utf8 && kind is not (SyntaxKind.StringLiteralToken or SyntaxKind.SingleLineRawStringLiteralToken
                or SyntaxKind.MultiLineRawStringLiteralToken))
                continue;
            if (token.Value is not string value)
                continue;
            var name = value.EndsWith(CloneSuffix, StringComparison.Ordinal) ? value[..^CloneSuffix.Length] : value;
            if (names.Contains(name))
                hits.Add(new(path, offset + token.SpanStart,
                    offset + token.Span.End - (utf8 ? 2 : 0), value));
        }
        // Reparse inactive text so uncommon define combinations are audited too.
        foreach (var trivia in root.DescendantTrivia().Where(node => node.IsKind(SyntaxKind.DisabledTextTrivia)))
            Collect(trivia.ToFullString(), path, offset + trivia.SpanStart, names, hits);
    }
}
