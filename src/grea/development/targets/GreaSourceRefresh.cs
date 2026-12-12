using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;

internal static class GreaSourceRefresh
{
    private record Method(int Index, string Token, string Owner, string Name, string Status);
    private record Protection(string Member, int? MetadataMethodIndex, string Reason);
    private record Job(string Path, string Baseline, string Local, string Incoming,
                       Method[] OldMethods, Method[] NewMethods, Protection[] Protected);
    private record Entry(string Key, string Owner, string Name, MemberDeclarationSyntax Node)
    {
        public string Text => Node.ToFullString();
        public string Identity => Fingerprint(Node);
    }

    private static readonly CSharpParseOptions Options = new(LanguageVersion.Latest);
    private static readonly Regex GapIndex = new(@"GREA unrecovered (?:source method|base constructor) (\d+)\b");

    private sealed class Source
    {
        public CompilationUnitSyntax Root { get; }
        public Dictionary<string, TypeDeclarationSyntax> Types { get; }
        public Dictionary<string, Entry> Members { get; }
        public string Shell { get; }

        public Source(string text)
        {
            Root = CSharpSyntaxTree.ParseText(text, Options).GetCompilationUnitRoot();
            var error = Root.GetDiagnostics().FirstOrDefault(d => d.Severity == DiagnosticSeverity.Error);
            if (error != null) throw new InvalidOperationException(error.ToString());
            var types = Root.DescendantNodes().OfType<TypeDeclarationSyntax>().ToArray();
            Types = new();
            Members = new();
            foreach (var type in types)
            {
                var owner = Owner(type);
                if (!Types.TryAdd(owner, type))
                    throw new InvalidOperationException("Ambiguous type declaration: " + owner);
                foreach (var node in type.Members.Where(n => n is not TypeDeclarationSyntax))
                {
                    var (key, name) = Describe(node);
                    if (key != null && !Members.TryAdd(owner + "::" + key, new(owner + "::" + key, owner, name, node)))
                        throw new InvalidOperationException("Ambiguous member: " + owner + "::" + key);
                }
            }
            Shell = Fingerprint(Root.RemoveNodes(Members.Values.Select(m => m.Node), SyntaxRemoveOptions.KeepNoTrivia));
        }
    }

    private static string Name(SyntaxNode syntax) =>
        string.Concat(syntax.DescendantTokens().Select(token => token.ValueText));

    private static string Owner(TypeDeclarationSyntax type) => string.Join(".", type.AncestorsAndSelf()
        .Reverse().Select(node => node switch
        {
            BaseNamespaceDeclarationSyntax space => Name(space.Name),
            TypeDeclarationSyntax owner => owner.Identifier.ValueText + (owner.Arity > 0 ? "`" + owner.Arity : ""),
            _ => null
        }).Where(x => x != null));

    private static string Signature(BaseParameterListSyntax list) => "(" + string.Join(",", list.Parameters.Select(p =>
        string.Concat(p.Modifiers.Select(t => t.ValueText + " ")) + Name(p.Type).Replace("global::", ""))) + ")";

    private static (string key, string name) Describe(MemberDeclarationSyntax node) => node switch
    {
        MethodDeclarationSyntax m => ((m.ExplicitInterfaceSpecifier == null ? "" : Name(m.ExplicitInterfaceSpecifier.Name)) +
            "/" + m.Identifier.ValueText + "`" + m.Arity + Signature(m.ParameterList),
            (m.ExplicitInterfaceSpecifier == null ? "" : Name(m.ExplicitInterfaceSpecifier.Name) + ".") + m.Identifier.ValueText),
        ConstructorDeclarationSyntax c => Constructor(c),
        BaseFieldDeclarationSyntax f => ("field/" + string.Join(",", f.Declaration.Variables.Select(v => v.Identifier.ValueText)), null),
        PropertyDeclarationSyntax p => ("property/" + (p.ExplicitInterfaceSpecifier == null ? "" :
            Name(p.ExplicitInterfaceSpecifier.Name) + "/") + p.Identifier.ValueText, null),
        IndexerDeclarationSyntax i => ("indexer/" + (i.ExplicitInterfaceSpecifier == null ? "" :
            Name(i.ExplicitInterfaceSpecifier.Name) + "/") + Signature(i.ParameterList), null),
        EventDeclarationSyntax e => ("event/" + (e.ExplicitInterfaceSpecifier == null ? "" :
            Name(e.ExplicitInterfaceSpecifier.Name) + "/") + e.Identifier.ValueText, null),
        DestructorDeclarationSyntax => ("Finalize()", "Finalize"),
        OperatorDeclarationSyntax op => ("operator " + op.OperatorToken.Text + Signature(op.ParameterList), null),
        ConversionOperatorDeclarationSyntax c => (c.ImplicitOrExplicitKeyword.Text + " " +
            Name(c.Type) + Signature(c.ParameterList), null),
        DelegateDeclarationSyntax d => ("delegate/" + d.Identifier.ValueText + "`" + d.Arity, null),
        EnumDeclarationSyntax e => ("enum/" + e.Identifier.ValueText, null),
        _ => (null, null)
    };

    private static (string key, string name) Constructor(ConstructorDeclarationSyntax ctor)
    {
        string name = ctor.Modifiers.Any(SyntaxKind.StaticKeyword) ? ".cctor" : ".ctor";
        return (name + Signature(ctor.ParameterList), name);
    }

    private static string Fingerprint(SyntaxNode node)
    {
        static IEnumerable<string> Trivia(SyntaxTriviaList list) => list
            .Where(t => !t.IsKind(SyntaxKind.WhitespaceTrivia) && !t.IsKind(SyntaxKind.EndOfLineTrivia))
            .Select(t => t.ToFullString());
        return string.Join("\u001f", node.DescendantTokens().SelectMany(t =>
            Trivia(t.LeadingTrivia).Append(t.Text).Concat(Trivia(t.TrailingTrivia))));
    }

    private static bool Same(Entry a, Entry b) => a?.Identity == b?.Identity;

    private static IEnumerable<Entry> Named(Source source, Method method) => source.Members.Values
        .Where(m => m.Owner == method.Owner && m.Name == method.Name);

    private static Method Evidence(Entry entry, Entry baseline, Source incoming, Job job)
    {
        if (entry?.Name == null) return null;
        var candidates = job.NewMethods.Where(m => entry.Owner == m.Owner && entry.Name == m.Name).ToArray();
        var marks = GapIndex.Matches(baseline?.Node.ToString() ?? "").Select(m => int.Parse(m.Groups[1].Value)).Distinct().ToArray();
        if (marks.Length == 1)
        {
            var prior = job.OldMethods.SingleOrDefault(m => m.Index == marks[0] && m.Owner == entry.Owner && m.Name == entry.Name);
            if (prior != null)
                return candidates.SingleOrDefault(m => m.Index == prior.Index && m.Token == prior.Token);
        }
        return candidates.Length == 1 && Named(incoming, candidates[0]).Count() == 1 ? candidates[0] : null;
    }

    private static Entry Locate(Source source, Source baseline, Protection rule, Job job)
    {
        if (rule.Member != null) return source.Members.GetValueOrDefault(rule.Member);
        var metadata = job.OldMethods.SingleOrDefault(m => m.Index == rule.MetadataMethodIndex);
        if (metadata == null) return null;
        var marked = Named(baseline, metadata).Where(m => GapIndex.Matches(m.Node.ToString())
            .Any(mark => mark.Groups[1].Value == metadata.Index.ToString())).ToArray();
        if (marked.Length == 1) return source.Members.GetValueOrDefault(marked[0].Key);
        var members = Named(source, metadata).ToArray();
        return members.Length == 1 && Named(baseline, metadata).Count() == 1 &&
            job.OldMethods.Count(m => m.Owner == metadata.Owner && m.Name == metadata.Name) == 1 ? members[0] : null;
    }

    private static string[] Order(Source source, HashSet<string> common) => source.Members.Keys.Where(common.Contains).ToArray();

    private static object Merge(Job job)
    {
        var decisions = new List<object>();
        var conflicts = new List<object>();
        object Result(string text) => new { job.Path, text, decisions, conflicts };

        var baseline = new Source(job.Baseline);
        var local = new Source(job.Local);
        var incoming = new Source(job.Incoming);
        var rules = new Dictionary<string, Protection>();
        foreach (var protection in job.Protected)
        {
            var member = Locate(local, baseline, protection, job);
            if (member == null || !rules.TryAdd(member.Key, protection))
                conflicts.Add(new { reason = "unbound-protected-member", protection });
        }
        if (conflicts.Count != 0) return Result(null);
        if ((baseline.Root.ContainsDirectives || local.Root.ContainsDirectives || incoming.Root.ContainsDirectives) &&
            job.Baseline != job.Incoming)
            throw new InvalidOperationException("Preprocessor directives in both-changed source require review");

        bool localShell = local.Shell != baseline.Shell;
        bool incomingShell = incoming.Shell != baseline.Shell;
        if (localShell && incomingShell && local.Shell != incoming.Shell)
            throw new InvalidOperationException("Both sides changed the non-member declaration structure");

        var common = baseline.Members.Keys.Intersect(local.Members.Keys).Intersect(incoming.Members.Keys).ToHashSet();
        var oldOrder = Order(baseline, common);
        var localOrder = Order(local, common);
        var incomingOrder = Order(incoming, common);
        bool localReordered = !oldOrder.SequenceEqual(localOrder);
        bool incomingReordered = !oldOrder.SequenceEqual(incomingOrder);
        if ((localReordered && incomingReordered && !localOrder.SequenceEqual(incomingOrder)) ||
            (localShell && !incomingShell && incomingReordered && !localOrder.SequenceEqual(incomingOrder)) ||
            (incomingShell && !localShell && localReordered && !localOrder.SequenceEqual(incomingOrder)))
            throw new InvalidOperationException("Member order and declaration changes require review");

        var layout = (localShell && !incomingShell || localReordered && !incomingReordered) ? local : incoming;
        var other = layout == local ? incoming : local;
        var selections = new Dictionary<string, Entry>();
        foreach (var key in baseline.Members.Keys.Union(local.Members.Keys).Union(incoming.Members.Keys).OrderBy(k => k, StringComparer.Ordinal))
        {
            var old = baseline.Members.GetValueOrDefault(key);
            var current = local.Members.GetValueOrDefault(key);
            var next = incoming.Members.GetValueOrDefault(key);
            Entry chosen;
            string reason;
            Method proof = null;
            bool overlap = !Same(current, old) && !Same(next, old) && !Same(current, next);
            if (rules.TryGetValue(key, out var rule))
            {
                chosen = current;
                reason = "declared-local-member";
            }
            else if (Same(current, old))
            {
                chosen = next;
                reason = "incoming-change";
            }
            else if (Same(next, old) || Same(current, next))
            {
                chosen = current;
                reason = "local-or-shared-change";
            }
            else if (old == null || current == null || next == null)
            {
                conflicts.Add(new { member = key, reason = "incompatible-member-add-or-delete" });
                continue;
            }
            else
            {
                proof = Evidence(next, old, incoming, job);
                bool complete = proof != null && proof.Status.StartsWith("matched_", StringComparison.Ordinal);
                if (complete && (next.Node.ToString().Contains("GreaGap.Unrecovered") || GapIndex.IsMatch(next.Node.ToString())))
                {
                    conflicts.Add(new { member = key, reason = "matched-ledger-disagrees-with-source", proof });
                    continue;
                }
                chosen = complete ? next : current;
                reason = complete ? "matched-incoming" : "keep-local-overlap";
            }
            selections.Add(key, chosen);
            if (!Same(current, old) || !Same(next, old) || rule != null)
                decisions.Add(new { member = key, reason, overlap, proof, protection = rule,
                    choice = chosen == null ? "delete" : chosen == current ? "local" : "incoming" });
        }
        if (conflicts.Count != 0) return Result(null);
        if (job.Baseline == job.Incoming) return Result(job.Local);

        var edits = new List<TextChange>();
        foreach (var (key, entry) in layout.Members)
        {
            var chosen = selections[key];
            if (chosen != entry)
                edits.Add(new(entry.Node.FullSpan, chosen?.Text ?? ""));
        }

        foreach (var group in other.Members.Values.Where(m => !layout.Members.ContainsKey(m.Key) && selections[m.Key] != null)
                     .GroupBy(m => m.Owner))
        {
            if (!layout.Types.TryGetValue(group.Key, out var type))
                throw new InvalidOperationException("Selected member has no destination type: " + group.Key);
            var peers = other.Members.Values.Where(m => m.Owner == group.Key).ToArray();
            foreach (var position in group.GroupBy(m => peers.SkipWhile(peer => peer != m).Skip(1)
                         .Select(peer => layout.Members.GetValueOrDefault(peer.Key))
                         .FirstOrDefault(peer => peer != null && selections[peer.Key] != null)?.Node.FullSpan.Start
                         ?? type.CloseBraceToken.FullSpan.Start))
                edits.Add(new(new TextSpan(position.Key, 0), string.Concat(position.Select(m => selections[m.Key].Text))));
        }

        var mergedText = layout.Root.SyntaxTree.GetText().WithChanges(edits.OrderBy(e => e.Span.Start).ThenBy(e => e.Span.Length)).ToString();
        var merged = new Source(mergedText);
        if (merged.Shell != layout.Shell || merged.Members.Count != selections.Values.Count(m => m != null) ||
            selections.Any(pair => !Same(pair.Value, merged.Members.GetValueOrDefault(pair.Key))))
            throw new InvalidOperationException("Merged syntax does not preserve the selected members");
        var fields = merged.Members.Values.Where(m => m.Node is BaseFieldDeclarationSyntax)
            .SelectMany(m => ((BaseFieldDeclarationSyntax)m.Node).Declaration.Variables.Select(v => (m.Owner, v.Identifier.ValueText)));
        if (fields.GroupBy(f => f).Any(g => g.Count() > 1))
            throw new InvalidOperationException("Merged field declarations overlap");
        return Result(mergedText);
    }

    private static void Main()
    {
        var jobs = JsonSerializer.Deserialize<Job[]>(Console.In.ReadToEnd(), new JsonSerializerOptions { PropertyNameCaseInsensitive = true });
        Console.Write(JsonSerializer.Serialize(jobs.Select(job =>
        {
            try { return Merge(job); }
            catch (InvalidOperationException e)
            {
                return new { job.Path, text = (string)null, decisions = Array.Empty<object>(),
                    conflicts = new[] { new { reason = "unmerged-structure", detail = e.Message } } };
            }
        }).ToArray()));
    }
}
