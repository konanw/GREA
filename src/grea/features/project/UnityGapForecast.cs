// Forecast which recovery gaps a Unity project will reach, from compiled IL only (nothing is executed).
// Job (JSON, first argument): assemblies [{name,path}], rootTypes [{assembly,type,source}],
// focus [{label,assembly,type,method}], output. Writes the report JSON to output.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Text.Json;
using System.Text.Json.Nodes;

static class Program
{
    sealed class Asm { public string Name; public PEReader Pe; public MetadataReader Md; }
    sealed class TypeInfo
    {
        public string Name; public int Asm; public TypeDefinitionHandle Handle; public string Base;
        public List<string> Interfaces = new(); public List<int> Methods = new(); public bool Serializable; public bool ValueType;

    }
    sealed class MethodInfo
    {
        public int Id; public int Asm; public MethodDefinitionHandle Handle; public string Type; public string Name; public int Params;
        public bool Static, Virtual, NewSlot, Abstract; public string Kind; public List<string> Reasons = new();
        public List<int> Calls = new(); public List<(string Type, string Name, int Params)> VirtualCalls = new();
        public HashSet<string> Instantiates = new(); public HashSet<string> TouchesStatics = new();
    }

    // Keyed by the unsigned opcode value: two-byte opcodes are 0xFE00 | second byte.
    static readonly Dictionary<int, OperandType> Operands = typeof(OpCodes).GetFields(BindingFlags.Public | BindingFlags.Static)
        .Select(f => (OpCode)f.GetValue(null)).GroupBy(o => (int)(ushort)o.Value).ToDictionary(g => g.Key, g => g.First().OperandType);
    static readonly string[] Lifecycle = { "Awake", "OnEnable", "Start", "OnDisable", "OnDestroy", "OnApplicationFocus", "OnApplicationPause",
        "OnApplicationQuit", "OnRectTransformDimensionsChange", "OnTransformParentChanged", "OnBeforeTransformParentChanged",
        "OnCanvasGroupChanged", "OnDidApplyAnimationProperties", "OnTransformChildrenChanged", "OnBecameVisible", "OnBecameInvisible" };
    static readonly string[] Frame = { "Update", "LateUpdate", "FixedUpdate", "OnGUI", "OnWillRenderObject", "OnRenderObject", "OnPreRender", "OnPostRender" };
    static readonly string[] Load = { "OnAfterDeserialize", "OnBeforeSerialize", "OnValidate", "Reset" };

    static readonly List<Asm> Asms = new();
    static readonly Dictionary<string, TypeInfo> Types = new();
    static readonly List<MethodInfo> Methods = new();
    static readonly Dictionary<(string, string), List<int>> ByName = new();

    static string TypeName(MetadataReader md, EntityHandle h)
    {
        switch (h.Kind)
        {
            case HandleKind.TypeDefinition:
            {
                var t = md.GetTypeDefinition((TypeDefinitionHandle)h);
                var outer = t.GetDeclaringType();
                var name = md.GetString(t.Name);
                if (!outer.IsNil) return TypeName(md, outer) + "+" + name;
                var ns = md.GetString(t.Namespace);
                return ns.Length > 0 ? ns + "." + name : name;
            }
            case HandleKind.TypeReference:
            {
                var t = md.GetTypeReference((TypeReferenceHandle)h);
                var name = md.GetString(t.Name);
                if (t.ResolutionScope.Kind == HandleKind.TypeReference) return TypeName(md, (EntityHandle)t.ResolutionScope) + "+" + name;
                var ns = md.GetString(t.Namespace);
                return ns.Length > 0 ? ns + "." + name : name;
            }
            case HandleKind.TypeSpecification:
            {
                var r = md.GetBlobReader(md.GetTypeSpecification((TypeSpecificationHandle)h).Signature);
                if (r.ReadSignatureTypeCode() != SignatureTypeCode.GenericTypeInstance) return null;
                r.ReadSignatureTypeCode();
                return TypeName(md, r.ReadTypeHandle());
            }
        }
        return null;
    }

    static int ParamCount(BlobReader r)
    {
        var header = r.ReadSignatureHeader();
        if (header.IsGeneric) r.ReadCompressedInteger();
        return r.ReadCompressedInteger();
    }

    // Named types inside a field or generic signature (element types of arrays and generic arguments too).
    static void SignatureTypes(MetadataReader md, ref BlobReader r, List<string> into)
    {
        var code = r.ReadSignatureTypeCode();
        switch (code)
        {
            case SignatureTypeCode.TypeHandle: into.Add(TypeName(md, r.ReadTypeHandle())); break;
            case SignatureTypeCode.SZArray: case SignatureTypeCode.Pointer: case SignatureTypeCode.ByReference: case SignatureTypeCode.Pinned:
                SignatureTypes(md, ref r, into); break;
            case SignatureTypeCode.Array:
                SignatureTypes(md, ref r, into);
                r.ReadCompressedInteger();                                              // rank
                for (int i = r.ReadCompressedInteger(); i > 0; i--) r.ReadCompressedInteger();        // sizes
                for (int i = r.ReadCompressedInteger(); i > 0; i--) r.ReadCompressedSignedInteger();  // lower bounds
                break;
            case SignatureTypeCode.GenericTypeInstance:
            {
                r.ReadSignatureTypeCode(); into.Add(TypeName(md, r.ReadTypeHandle()));
                int n = r.ReadCompressedInteger();
                for (int i = 0; i < n; i++) SignatureTypes(md, ref r, into);
                break;
            }
            case SignatureTypeCode.GenericTypeParameter: case SignatureTypeCode.GenericMethodParameter: r.ReadCompressedInteger(); break;
            case SignatureTypeCode.RequiredModifier: case SignatureTypeCode.OptionalModifier:
                r.ReadTypeHandle(); SignatureTypes(md, ref r, into); break;
        }
    }

    static IEnumerable<int> Targets(Asm a, EntityHandle h, MethodInfo caller, out (string, string, int)? member)
    {
        member = null;
        var md = a.Md;
        if (h.Kind == HandleKind.MethodSpecification)
        {
            var spec = md.GetMethodSpecification((MethodSpecificationHandle)h);
            var r = md.GetBlobReader(spec.Signature);
            r.ReadByte();
            int n = r.ReadCompressedInteger();
            var args = new List<string>();
            for (int i = 0; i < n; i++) SignatureTypes(md, ref r, args);
            foreach (var t in args) if (t != null) caller.Instantiates.Add(t);
            h = spec.Method;
        }
        string type, name; int count;
        if (h.Kind == HandleKind.MethodDefinition)
        {
            var m = md.GetMethodDefinition((MethodDefinitionHandle)h);
            type = TypeName(md, m.GetDeclaringType()); name = md.GetString(m.Name); count = ParamCount(md.GetBlobReader(m.Signature));
        }
        else if (h.Kind == HandleKind.MemberReference)
        {
            var m = md.GetMemberReference((MemberReferenceHandle)h);
            if (m.GetKind() != MemberReferenceKind.Method) return Array.Empty<int>();
            type = TypeName(md, m.Parent); name = md.GetString(m.Name); count = ParamCount(md.GetBlobReader(m.Signature));
        }
        else return Array.Empty<int>();
        if (type == null) return Array.Empty<int>();
        member = (type, name, count);
        return ByName.TryGetValue((type, name), out var list) ? list.Where(i => Methods[i].Params == count) : Array.Empty<int>();
    }

    static string FieldOwner(MetadataReader md, EntityHandle h) => h.Kind switch
    {
        HandleKind.FieldDefinition => TypeName(md, md.GetFieldDefinition((FieldDefinitionHandle)h).GetDeclaringType()),
        HandleKind.MemberReference => TypeName(md, md.GetMemberReference((MemberReferenceHandle)h).Parent),
        _ => null
    };

    static void ScanBody(Asm a, MethodInfo m)
    {
        var def = a.Md.GetMethodDefinition(m.Handle);
        if (def.RelativeVirtualAddress == 0) return;
        var il = a.Pe.GetMethodBody(def.RelativeVirtualAddress).GetILReader();
        string lastString = null; bool partial = false;
        while (il.RemainingBytes > 0)
        {
            int op = il.ReadByte();
            if (op == 0xFE) op = 0xFE00 | il.ReadByte();
            if (!Operands.TryGetValue(op, out var kind)) break;
            switch (kind)
            {
                case OperandType.InlineNone: break;
                case OperandType.ShortInlineBrTarget: case OperandType.ShortInlineI: case OperandType.ShortInlineVar: il.ReadByte(); break;
                case OperandType.InlineVar: il.ReadUInt16(); break;
                case OperandType.InlineI8: case OperandType.InlineR: il.ReadInt64(); break;
                case OperandType.ShortInlineR: case OperandType.InlineBrTarget: case OperandType.InlineI: case OperandType.InlineSig: il.ReadInt32(); break;
                case OperandType.InlineSwitch: { int n = il.ReadInt32(); il.Offset += 4 * n; break; }
                case OperandType.InlineString:
                {
                    lastString = a.Md.GetUserString(MetadataTokens.UserStringHandle(il.ReadInt32()));
                    if (lastString.StartsWith("root: ")) m.Reasons.Add(lastString.Substring(6));
                    else if (lastString.StartsWith("GREA unrecovered source method") || lastString.StartsWith("GREA unrecovered base constructor")) m.Kind ??= "unrestored";
                    else if (lastString.StartsWith("Declaration closure:")) m.Kind ??= "declaration-only";
                    break;
                }
                case OperandType.InlineField:
                {
                    var owner = FieldOwner(a.Md, MetadataTokens.EntityHandle(il.ReadInt32()));
                    if (owner != null && (op == 0x7E || op == 0x7F || op == 0x80)) m.TouchesStatics.Add(owner);
                    break;
                }
                case OperandType.InlineType: case OperandType.InlineTok:
                {
                    var t = MetadataTokens.EntityHandle(il.ReadInt32());
                    if (t.Kind != HandleKind.MethodDefinition && t.Kind != HandleKind.MemberReference && t.Kind != HandleKind.MethodSpecification)
                    {
                        var name = TypeName(a.Md, t);
                        if (name != null && (op == 0x8D || op == 0xFE15)) m.Instantiates.Add(name);   // newarr / initobj
                    }
                    break;
                }
                case OperandType.InlineMethod:
                {
                    var h = MetadataTokens.EntityHandle(il.ReadInt32());
                    var targets = Targets(a, h, m, out var member).ToList();
                    if (member is (string type, string name, int count))
                    {
                        if (type == "Grea.Recovery.GreaGap" || type == "Grea.Recovery.GreaGapException")
                        {
                            partial = true;
                            if (lastString != null && !lastString.StartsWith("root: ") && !m.Reasons.Contains(lastString)) m.Reasons.Add(lastString);
                        }
                        if (op == 0x73) m.Instantiates.Add(type);                                  // newobj
                        if (op == 0x6F || op == 0xFE07) m.VirtualCalls.Add((type, name, count));   // callvirt / ldvirtftn
                        m.Calls.AddRange(targets);
                    }
                    break;
                }
            }
        }
        if (partial) m.Kind ??= "partial";
    }

    static readonly Dictionary<string, HashSet<string>> Chains = new();
    static HashSet<string> Chain(string type)
    {
        if (type == null) return new HashSet<string>();
        if (Chains.TryGetValue(type, out var known)) return known;
        var seen = new HashSet<string>();
        var todo = new Stack<string>(); todo.Push(type);
        while (todo.Count > 0)
        {
            var t = todo.Pop();
            if (t == null || !seen.Add(t)) continue;
            if (Types.TryGetValue(t, out var info)) { todo.Push(info.Base); foreach (var i in info.Interfaces) todo.Push(i); }
        }
        return Chains[type] = seen;
    }

    static int? Implementation(string type, string name, int count)
    {
        for (var t = type; t != null && Types.TryGetValue(t, out var info); t = info.Base)
            foreach (var id in info.Methods)
                if (Methods[id].Name == name && Methods[id].Params == count && !Methods[id].Abstract) return id;
        return null;
    }

    static bool IsUnityComponent(string type) =>
        Chain(type).Any(t => t == "UnityEngine.MonoBehaviour" || t == "UnityEngine.EventSystems.UIBehaviour");

    // An interface the type (or a base) implements that no recovered assembly declares: the engine calls through it.
    static bool HasExternalInterface(string type) =>
        Chain(type).Any(t => Types.TryGetValue(t, out var info) && info.Interfaces.Any(i => i != null && !Types.ContainsKey(i)));

    static void Main(string[] argv)
    {
        var job = JsonNode.Parse(File.ReadAllText(argv[0]));
        foreach (var node in job["assemblies"].AsArray())
        {
            var pe = new PEReader(File.OpenRead((string)node["path"]));
            Asms.Add(new Asm { Name = (string)node["name"], Pe = pe, Md = pe.GetMetadataReader() });
        }
        for (int ai = 0; ai < Asms.Count; ai++)
        {
            var md = Asms[ai].Md;
            foreach (var th in md.TypeDefinitions)
            {
                var t = md.GetTypeDefinition(th);
                var info = new TypeInfo { Name = TypeName(md, th), Asm = ai, Handle = th, Serializable = (t.Attributes & TypeAttributes.Serializable) != 0 };
                if (!t.BaseType.IsNil) info.Base = TypeName(md, t.BaseType);
                info.ValueType = info.Base == "System.ValueType" || info.Base == "System.Enum";
                foreach (var ih in t.GetInterfaceImplementations()) info.Interfaces.Add(TypeName(md, md.GetInterfaceImplementation(ih).Interface));
                foreach (var mh in t.GetMethods())
                {
                    var d = md.GetMethodDefinition(mh);
                    var m = new MethodInfo { Id = Methods.Count, Asm = ai, Handle = mh, Type = info.Name, Name = md.GetString(d.Name),
                        Params = ParamCount(md.GetBlobReader(d.Signature)), Static = (d.Attributes & MethodAttributes.Static) != 0,
                        Virtual = (d.Attributes & MethodAttributes.Virtual) != 0, NewSlot = (d.Attributes & MethodAttributes.NewSlot) != 0,
                        Abstract = (d.Attributes & MethodAttributes.Abstract) != 0 };
                    Methods.Add(m); info.Methods.Add(m.Id);
                    var key = (info.Name, m.Name);
                    if (!ByName.TryGetValue(key, out var list)) ByName[key] = list = new List<int>();
                    list.Add(m.Id);
                }
                if (info.Name != null) Types[info.Name] = info;
            }
        }
        foreach (var m in Methods) ScanBody(Asms[m.Asm], m);
        foreach (var m in Methods) if (m.Type != null && m.Type.StartsWith("Grea.Recovery.")) m.Kind = null;   // the gap helpers themselves

        // Serialized closure of asset-referenced types: their own constructors run when Unity loads the asset.
        var rootTypes = new Dictionary<string, string>();
        foreach (var r in job["rootTypes"].AsArray()) rootTypes[(string)r["type"]] = (string)r["source"];
        var serialized = new HashSet<string>(); var pending = new Queue<string>(rootTypes.Keys.Where(Types.ContainsKey));
        while (pending.Count > 0)
        {
            var name = pending.Dequeue();
            if (!serialized.Add(name)) continue;
            foreach (var t in Chain(name).Where(Types.ContainsKey))
            {
                var info = Types[t]; var md = Asms[info.Asm].Md;
                foreach (var fh in md.GetTypeDefinition(info.Handle).GetFields())
                {
                    var f = md.GetFieldDefinition(fh);
                    if ((f.Attributes & (FieldAttributes.Static | FieldAttributes.NotSerialized | FieldAttributes.Literal)) != 0) continue;
                    bool marked = f.GetCustomAttributes().Any(ch => {
                        var ca = md.GetCustomAttribute(ch);
                        var ctor = ca.Constructor.Kind == HandleKind.MemberReference ? md.GetMemberReference((MemberReferenceHandle)ca.Constructor).Parent
                                 : (EntityHandle)md.GetMethodDefinition((MethodDefinitionHandle)ca.Constructor).GetDeclaringType();
                        return TypeName(md, ctor) == "UnityEngine.SerializeField"; });
                    if ((f.Attributes & FieldAttributes.FieldAccessMask) != FieldAttributes.Public && !marked) continue;
                    var r = md.GetBlobReader(f.Signature); r.ReadSignatureHeader();
                    var names = new List<string>(); SignatureTypes(md, ref r, names);
                    foreach (var n in names)
                        if (n != null && Types.TryGetValue(n, out var ft) && (ft.Serializable || ft.ValueType) && !serialized.Contains(n)) pending.Enqueue(n);
                }
            }
        }

        // Rapid type analysis over every phase together: instantiated types decide which overrides a virtual call reaches.
        var instantiated = new HashSet<string>();
        var phases = new Dictionary<string, List<(int Method, string Root)>> { ["load"] = new(), ["lifecycle"] = new(), ["frame"] = new() };
        var work = new Queue<int>();
        var sites = new HashSet<(string Type, string Name, int Params)>();
        var resolved = new Dictionary<(string, string, int), List<int>>();
        void Root(string phase, int id, string type) { phases[phase].Add((id, type)); work.Enqueue(id); }
        void AddRoots(string type)
        {
            foreach (var t in Chain(type).Where(Types.ContainsKey))
                foreach (var id in Types[t].Methods)
                {
                    var m = Methods[id];
                    if (m.Static && m.Name != ".cctor") continue;
                    if (serialized.Contains(type) && ((m.Name == ".ctor" && m.Params == 0 && t == type) || m.Name == ".cctor" || Load.Contains(m.Name)))
                        Root("load", id, type);
                    if (!IsUnityComponent(type) || m.Abstract) continue;
                    if (Frame.Contains(m.Name) && m.Params == 0) Root("frame", id, type);
                    else if (Lifecycle.Contains(m.Name)) Root("lifecycle", id, type);
                    else if (m.Virtual && !m.NewSlot && Implementation(Types[t].Base, m.Name, m.Params) == null) Root("lifecycle", id, type);   // engine virtual override
                    else if (m.Virtual && m.NewSlot && !m.Static && HasExternalInterface(type))
                        Root("lifecycle", id, type);   // implements an engine interface (event handlers)
                }
        }
        void Instantiate(string type)
        {
            if (type == null || !Types.ContainsKey(type) || !instantiated.Add(type)) return;
            AddRoots(type);
            resolved.Clear();
            foreach (var site in sites)
                if (Chain(type).Contains(site.Type) && Implementation(type, site.Name, site.Params) is int impl) work.Enqueue(impl);
        }
        foreach (var t in serialized) Instantiate(t);
        var focus = new Dictionary<string, List<(int Method, string Root)>>();
        foreach (var f in job["focus"]?.AsArray() ?? new JsonArray())
        {
            var label = (string)f["label"];
            if (!focus.ContainsKey(label)) focus[label] = new();
            if (ByName.TryGetValue(((string)f["type"], (string)f["method"]), out var ids))
                foreach (var id in ids) { focus[label].Add((id, label)); work.Enqueue(id); }
        }
        List<int> Resolve((string Type, string Name, int Params) site)
        {
            if (resolved.TryGetValue(site, out var known)) return known;
            var found = new List<int>();
            foreach (var s in instantiated)
                if (Chain(s).Contains(site.Type) && Implementation(s, site.Name, site.Params) is int impl) found.Add(impl);
            return resolved[site] = found;
        }
        IEnumerable<int> Next(MethodInfo m)
        {
            foreach (var c in m.Calls) yield return c;
            foreach (var t in m.Instantiates.Append(m.Type).Concat(m.TouchesStatics))
                if (ByName.TryGetValue((t, ".cctor"), out var cc)) foreach (var c in cc) yield return c;
            foreach (var v in m.VirtualCalls) foreach (var c in Resolve(v)) yield return c;
        }
        var reached = new HashSet<int>();
        while (work.Count > 0)
        {
            var id = work.Dequeue();
            if (!reached.Add(id)) continue;
            var m = Methods[id];
            foreach (var t in m.Instantiates) Instantiate(t);
            foreach (var v in m.VirtualCalls) sites.Add(v);
            foreach (var n in Next(m)) if (!reached.Contains(n)) work.Enqueue(n);
        }

        // Shortest path per phase over the final graph. Paths continue through gaps, so deeper gaps are listed too;
        // `blockedBy` names the first other gap on the path, which would throw before this one is reached.
        Dictionary<int, int> Search(IEnumerable<(int Method, string Root)> roots, out Dictionary<int, string> rootOf)
        {
            var parent = new Dictionary<int, int>(); rootOf = new Dictionary<int, string>();
            var q = new Queue<int>();
            foreach (var (mid, root) in roots) if (!parent.ContainsKey(mid)) { parent[mid] = -1; rootOf[mid] = root; q.Enqueue(mid); }
            while (q.Count > 0)
            {
                var id = q.Dequeue();
                foreach (var n in Next(Methods[id])) if (!parent.ContainsKey(n)) { parent[n] = id; rootOf[n] = rootOf[id]; q.Enqueue(n); }
            }
            return parent;
        }
        string Display(int id) { var m = Methods[id]; return Asms[m.Asm].Name + ":" + m.Type + "." + m.Name + "/" + m.Params; }
        var searches = phases.ToDictionary(p => p.Key, p => (Parent: Search(p.Value, out var r), Root: r));
        foreach (var f in focus) searches["focus:" + f.Key] = (Search(f.Value, out var r), r);

        var gaps = new JsonArray(); var byReason = new Dictionary<string, Dictionary<string, int>>();
        foreach (var m in Methods.Where(x => x.Kind != null))
        {
            var where = new JsonObject();
            foreach (var (phase, s) in searches)
            {
                if (!s.Parent.ContainsKey(m.Id)) continue;
                var chain = new List<int>();
                for (int at = m.Id, guard = 0; at != -1 && guard < 256; at = s.Parent[at], guard++) chain.Add(at);
                chain.Reverse();
                var blocker = chain.Take(chain.Count - 1).Where(x => Methods[x].Kind != null).Select(x => (int?)x).FirstOrDefault();
                var entry = new JsonObject { ["depth"] = chain.Count - 1, ["root"] = s.Root[m.Id],
                    ["path"] = new JsonArray(chain.Take(16).Select(x => (JsonNode)Display(x)).ToArray()) };
                if (blocker is int b) entry["blockedBy"] = Display(b);
                where[phase] = entry;
                var reason = m.Reasons.FirstOrDefault() ?? m.Kind;
                if (!byReason.ContainsKey(phase)) byReason[phase] = new();
                byReason[phase][reason] = byReason[phase].GetValueOrDefault(reason) + 1;
            }
            if (where.Count == 0 && m.Kind == "declaration-only") continue;
            gaps.Add(new JsonObject
            {
                ["assembly"] = Asms[m.Asm].Name, ["type"] = m.Type, ["method"] = m.Name, ["parameters"] = m.Params,
                ["token"] = MetadataTokens.GetToken(m.Handle), ["kind"] = m.Kind,
                ["reasons"] = new JsonArray(m.Reasons.Distinct().Select(x => (JsonNode)x).ToArray()), ["reached"] = where
            });
        }
        var report = new JsonObject
        {
            ["schemaVersion"] = 1,
            ["methods"] = Methods.Count,
            ["gapMethods"] = new JsonObject(Methods.Where(x => x.Kind != null).GroupBy(x => x.Kind).Select(g => KeyValuePair.Create(g.Key, (JsonNode)g.Count()))),
            ["rootTypes"] = rootTypes.Count, ["serializedTypes"] = serialized.Count, ["instantiatedTypes"] = instantiated.Count,
            ["reachedMethods"] = reached.Count,
            ["phaseRoots"] = new JsonObject(searches.Select(s => KeyValuePair.Create(s.Key, (JsonNode)s.Value.Root.Values.Distinct().Count()))),
            ["reachedGaps"] = new JsonObject(searches.Select(s => KeyValuePair.Create(s.Key, (JsonNode)Methods.Count(x => x.Kind != null && s.Value.Parent.ContainsKey(x.Id))))),
            ["byReason"] = new JsonObject(byReason.Select(p => KeyValuePair.Create(p.Key, (JsonNode)new JsonObject(p.Value.OrderByDescending(kv => kv.Value).Select(kv => KeyValuePair.Create(kv.Key, (JsonNode)kv.Value)))))),
            ["gaps"] = gaps
        };
        File.WriteAllText((string)job["output"], report.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
    }
}
