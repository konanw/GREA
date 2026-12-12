using System.Security.Cryptography;
using System.Text.Json;
using Mono.Cecil;
using Mono.Cecil.Cil;

// Retargets static property reads (e.g. UnityEngine.Screen.get_width) to same-signature static getters of a shim type
// in another managed assembly, writing patched copies of the selected DLLs. Inspected code is never executed.
// Usage: <spec.json> <managed-dir> <output-dir>; prints one JSON report on stdout.
static class Program
{
    sealed record Target(string Type, string[] Getters);
    sealed record Spec(int SchemaVersion, string ShimAssembly, string ShimType, Target[] Targets, string[] Assemblies);

    static string Sha(string path)
    {
        using var stream = File.OpenRead(path);
        return Convert.ToHexString(SHA256.HashData(stream)).ToLowerInvariant();
    }

    static int Main(string[] args)
    {
        try
        {
            if (args.Length != 3) throw new ArgumentException("Expected spec, managed directory and output directory");
            var spec = JsonSerializer.Deserialize<Spec>(File.ReadAllBytes(args[0]),
                new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase }) ?? throw new InvalidDataException("Empty spec");
            if (spec.SchemaVersion != 1 || string.IsNullOrEmpty(spec.ShimAssembly) || string.IsNullOrEmpty(spec.ShimType) ||
                spec.Targets is not { Length: > 0 } || spec.Assemblies is not { Length: > 0 })
                throw new InvalidDataException("Spec requires schemaVersion 1, a shim, targets and assemblies");
            string managed = Path.GetFullPath(args[1]), output = Path.GetFullPath(args[2]);
            Directory.CreateDirectory(output);

            using var resolver = new DefaultAssemblyResolver();
            resolver.AddSearchDirectory(managed);
            var readParameters = new ReaderParameters { AssemblyResolver = resolver, ReadSymbols = false };
            var shimPath = Path.Combine(managed, spec.ShimAssembly + ".dll");
            if (!File.Exists(shimPath)) throw new FileNotFoundException("SHIM_ASSEMBLY_MISSING " + spec.ShimAssembly);
            using var shimAssembly = AssemblyDefinition.ReadAssembly(shimPath, readParameters);
            var shim = shimAssembly.MainModule.GetType(spec.ShimType) ?? throw new InvalidDataException("SHIM_TYPE_MISSING " + spec.ShimType);

            // (declaring type, getter name) -> shim getter with the same static signature.
            var map = new Dictionary<(string, string), MethodDefinition>();
            foreach (var target in spec.Targets)
                foreach (var getter in target.Getters)
                {
                    var name = "get_" + getter;
                    var replacement = shim.Methods.SingleOrDefault(m => m.Name == name && m.IsStatic && m.IsPublic && !m.HasParameters)
                        ?? throw new InvalidDataException("SHIM_GETTER_MISSING " + spec.ShimType + "." + name);
                    map[(target.Type, name)] = replacement;
                }

            var reports = new List<object>();
            foreach (var relative in spec.Assemblies)
            {
                if (Path.GetFileName(relative) != relative || !relative.EndsWith(".dll", StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Assemblies are immediate DLL names: " + relative);
                if (string.Equals(Path.GetFileNameWithoutExtension(relative), spec.ShimAssembly, StringComparison.Ordinal))
                    throw new InvalidDataException("The shim assembly cannot be retargeted");
                var path = Path.Combine(managed, relative);
                var before = Sha(path);
                var counts = new SortedDictionary<string, int>(StringComparer.Ordinal);
                using (var assembly = AssemblyDefinition.ReadAssembly(path, readParameters))
                {
                    var module = assembly.MainModule;
                    foreach (var type in module.GetTypes())
                        foreach (var method in type.Methods)
                        {
                            if (!method.HasBody) continue;
                            foreach (var instruction in method.Body.Instructions)
                            {
                                if (instruction.OpCode.Code != Code.Call || instruction.Operand is not MethodReference called) continue;
                                if (called.HasParameters || called.HasThis) continue;
                                if (!map.TryGetValue((called.DeclaringType.FullName, called.Name), out var replacement)) continue;
                                if (called.ReturnType.FullName != replacement.ReturnType.FullName)
                                    throw new InvalidDataException("SHIM_SIGNATURE_MISMATCH " + called.FullName);
                                instruction.Operand = module.ImportReference(replacement);
                                var key = called.DeclaringType.FullName + "." + called.Name;
                                counts[key] = counts.TryGetValue(key, out var n) ? n + 1 : 1;
                            }
                        }
                    if (counts.Count > 0) assembly.Write(Path.Combine(output, relative));
                }
                reports.Add(new
                {
                    path = relative,
                    sha256 = before,
                    patchedSha256 = counts.Count > 0 ? Sha(Path.Combine(output, relative)) : null,
                    retargeted = counts,
                });
            }
            Console.WriteLine(JsonSerializer.Serialize(new { schemaVersion = 1, shimAssembly = spec.ShimAssembly, shimType = spec.ShimType, assemblies = reports }));
            return 0;
        }
        catch (Exception error)
        {
            Console.WriteLine(JsonSerializer.Serialize(new { schemaVersion = 1, error = error.GetType().Name + ": " + error.Message }));
            return 2;
        }
    }
}
