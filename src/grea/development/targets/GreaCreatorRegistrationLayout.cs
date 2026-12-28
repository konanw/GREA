#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

if (args.Length != 5)
    throw new ArgumentException("Usage is <module files directory> <type name> <consumer type name> <relative family map JSON> <empty candidate directory>.");

var source = Path.GetFullPath(args[0]);
var oldType = args[1];
var newType = args[2];
var rules = JsonSerializer.Deserialize<Family[]>(File.ReadAllText(args[3])) ?? [];
var output = Path.GetFullPath(args[4]);
if (!SyntaxFacts.IsValidIdentifier(oldType) || !SyntaxFacts.IsValidIdentifier(newType) || Directory.Exists(output) ||
    rules.Any(rule => rule.Prefix.Length == 0 || rule.Directory.Split('/').Any(part => !SyntaxFacts.IsValidIdentifier(part))))
    throw new ArgumentException("Expected valid type names, a fresh candidate, and safe relative family directories.");

var originalClass = oldType + ".cs";
var mainPath = Path.Combine(source, originalClass);
var main = Parse(mainPath);
var initializers = new Dictionary<string, Initializer>(StringComparer.Ordinal);
string? header = null;
foreach (var file in Directory.EnumerateFiles(source, oldType + ".Initializers_*.cs").Order(StringComparer.Ordinal))
{
    var root = Parse(file);
    var type = root.DescendantNodes().OfType<ClassDeclarationSyntax>().FirstOrDefault()
        ?? throw new InvalidDataException("No registration class in " + file);
    if (type.Identifier.ValueText != oldType || !type.Modifiers.Any(SyntaxKind.PartialKeyword))
        throw new InvalidDataException("Unexpected initializer class in " + file);
    var prefix = root.ToFullString()[..type.OpenBraceToken.Span.End];
    if (header != null && prefix != header)
        throw new InvalidDataException("Initializer wrappers differ in " + file);
    header = prefix;
    foreach (var member in type.Members)
    {
        if (member is not MethodDeclarationSyntax declaration ||
            !Regex.IsMatch(declaration.Identifier.ValueText, @"^Initialize_\d+_\d+$"))
            throw new InvalidDataException("Unexpected initializer member in " + file);
        var name = declaration.Identifier.ValueText;
        var events = declaration.DescendantNodes().OfType<InvocationExpressionSyntax>()
            .Where(invocation => invocation.Expression is MemberAccessExpressionSyntax access &&
                access.Name.Identifier.ValueText is "push" or "pop" &&
                Unwrap(access.Expression) is MemberAccessExpressionSyntax registry && registry.Name.Identifier.ValueText == "_RF")
            .Select(invocation => ReadRegistration(invocation, file)).ToArray();
        initializers.Add(name, new Initializer(Path.GetFileName(file), declaration.ToFullString(), events));
    }
}
var entry = main.DescendantNodes().OfType<MethodDeclarationSyntax>().Single(method => method.Identifier.ValueText == "Invoke");
var order = entry.DescendantNodes().OfType<InvocationExpressionSyntax>()
    .Select(call => (call.Expression as IdentifierNameSyntax)?.Identifier.ValueText)
    .Where(name => name != null && Regex.IsMatch(name, @"^Initialize_\d+_\d+$")).Cast<string>().ToArray();
if (order.Length == 0 || order.Length != initializers.Count || order.Distinct().Count() != order.Length ||
    order.Any(name => !initializers.ContainsKey(name)))
    throw new InvalidDataException("Initializer definitions must be in one-to-one correspondence with the Invoke order.");

var renames = new Dictionary<string, string>(StringComparer.Ordinal) { [oldType] = newType };
var byFamily = new Dictionary<string, List<MethodPlacement>>(StringComparer.Ordinal);
var owners = new Stack<Registration>();
var manifest = new List<MethodPlacement>(order.Length);
foreach (var name in order)
{
    var initializer = initializers[name];
    var seen = owners.Take(1).ToDictionary(owner => owner.Id, StringComparer.Ordinal);
    foreach (var registration in initializer.Events)
    {
        if (registration == null)
        {
            if (owners.Count > 0) owners.Pop();
        }
        else
        {
            owners.Push(registration);
            seen[registration.Id] = registration;
        }
    }
    var owner = seen.Count == 1 ? seen.Values.Single() : null;
    var ownerName = owner is null ? "Shared" : Identifier(owner.Name);
    var family = owner is null ? "Shared" :
        rules.Where(rule => owner.Name.StartsWith(rule.Prefix, StringComparison.Ordinal))
            .OrderByDescending(rule => rule.Prefix.Length).FirstOrDefault()?.Directory ?? "Registered";
    var partition = family + "/" + ownerName;
    var rewrittenName = "Initialize" + ownerName + name["Initialize".Length..];
    renames.Add(name, rewrittenName);
    if (!byFamily.TryGetValue(partition, out var methods))
        byFamily.Add(partition, methods = []);
    var placement = new MethodPlacement(name, rewrittenName, initializer.File, owner?.Name, owner?.Id,
        partition, Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(initializer.Source))).ToLowerInvariant());
    methods.Add(placement);
    manifest.Add(placement);
}
var duplicate = byFamily.Keys.GroupBy(name => name, StringComparer.OrdinalIgnoreCase).FirstOrDefault(group => group.Count() > 1);
if (duplicate != null)
    throw new InvalidDataException("Case-insensitive owner directory collision " + string.Join(", ", duplicate));

Directory.CreateDirectory(output);
File.WriteAllText(Path.Combine(output, newType + ".cs"), Rename(main, renames).ToFullString());
foreach (var (partition, placements) in byFamily.OrderBy(pair => pair.Key, StringComparer.Ordinal))
{
    var wrapper = header!.Replace("partial class " + oldType, "partial class " + newType, StringComparison.Ordinal);
    // One brace for the class, and one for each namespace with a body around it; there may be none.
    var braces = CSharpSyntaxTree.ParseText(wrapper).GetRoot().DescendantTokens().Where(token => !token.IsMissing).ToArray();
    var open = braces.Count(token => token.IsKind(SyntaxKind.OpenBraceToken)) - braces.Count(token => token.IsKind(SyntaxKind.CloseBraceToken));
    var groups = new List<List<string>> { new List<string>() };
    int current = 0;
    foreach (var placement in placements)
    {
        var method = initializers[placement.Original].Source;
        var parsed = SyntaxFactory.ParseMemberDeclaration(method) ?? throw new InvalidDataException("Could not parse " + placement.Original);
        var code = Rename(parsed, renames).ToFullString();
        if (current != 0 && current + code.Length > 380_000)
        {
            groups.Add([]);
            current = 0;
        }
        groups[^1].Add(code);
        current += code.Length;
    }
    var directory = Path.Combine(output, partition);
    Directory.CreateDirectory(directory);
    var name = Path.GetFileName(directory);
    for (var index = 0; index < groups.Count; index++)
    {
        var suffix = groups.Count == 1 ? "" : "." + (index + 1).ToString("00");
        var candidate = wrapper + "\n" + string.Concat(groups[index]) + string.Concat(Enumerable.Repeat("}\n", open));
        var errors = CSharpSyntaxTree.ParseText(candidate).GetDiagnostics().Where(item => item.Severity == DiagnosticSeverity.Error).ToArray();
        if (errors.Length > 0)
            throw new InvalidDataException("Invalid partition " + partition + " " + errors[0]);
        File.WriteAllText(Path.Combine(directory, name + suffix + ".g.cs"), candidate);
    }
}
var report = new
{
    SourceType = oldType, OutputType = newType, InvocationOrder = manifest.Select(method => method.Renamed),
    Methods = manifest, Partitions = byFamily.Count, Identified = manifest.Count(method => method.SourceOwner != null),
};
File.WriteAllText(Path.Combine(output, "registration-layout.json"), JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = true }) + "\n");
Console.WriteLine($"Staged {order.Length} initializers in {byFamily.Count} partitions with {report.Identified} directly identified registrations.");

static CompilationUnitSyntax Parse(string file)
{
    var tree = CSharpSyntaxTree.ParseText(File.ReadAllText(file), path: file);
    var error = tree.GetDiagnostics().FirstOrDefault(item => item.Severity == DiagnosticSeverity.Error);
    if (error != null) throw new InvalidDataException(error.ToString());
    return tree.GetCompilationUnitRoot();
}

static ExpressionSyntax Unwrap(ExpressionSyntax expression)
{
    while (expression is ParenthesizedExpressionSyntax parentheses) expression = parentheses.Expression;
    return expression;
}

static Registration? ReadRegistration(InvocationExpressionSyntax invocation, string path)
{
    var access = (MemberAccessExpressionSyntax)invocation.Expression;
    if (access.Name.Identifier.ValueText == "pop") return null;
    var arguments = invocation.ArgumentList.Arguments;
    if (arguments.Count >= 3 && arguments[^2].Expression is LiteralExpressionSyntax id &&
        arguments[^1].Expression is LiteralExpressionSyntax name && id.IsKind(SyntaxKind.StringLiteralExpression) &&
        name.IsKind(SyntaxKind.StringLiteralExpression))
        return new Registration(id.Token.ValueText, name.Token.ValueText);
    throw new InvalidDataException("A source registration has no literal identity in " + path);
}

static string Identifier(string name)
{
    var value = Regex.Replace(name, @"[^A-Za-z0-9_]", "_");
    if (value.Length == 0 || !char.IsLetter(value[0])) value = "_" + value;
    return SyntaxFacts.GetKeywordKind(value) == SyntaxKind.None ? value : "_" + value;
}

static SyntaxNode Rename(SyntaxNode node, IReadOnlyDictionary<string, string> names)
{
    var tokens = node.DescendantTokens().ToArray();
    if (tokens.Any(token => token.IsKind(SyntaxKind.StringLiteralToken) && names.ContainsKey(token.ValueText)))
        throw new InvalidDataException("A renamed identifier also appears as an exact string literal.");
    return node.ReplaceTokens(tokens.Where(token => token.IsKind(SyntaxKind.IdentifierToken) && names.ContainsKey(token.ValueText)),
        (token, _) => SyntaxFactory.Identifier(token.LeadingTrivia, names[token.ValueText], token.TrailingTrivia));
}

record Family(string Prefix, string Directory);
record Registration(string Id, string Name);
record Initializer(string File, string Source, Registration?[] Events);
record MethodPlacement(string Original, string Renamed, string SourceFile, string? SourceOwner, string? SourceId, string Partition, string SourceSha256);
