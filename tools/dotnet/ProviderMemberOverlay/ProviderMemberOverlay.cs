using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

// Apply selected compiled method bodies to their original provider, retaining all other members.
internal sealed class ProviderMemberOverlay
{
    readonly ModuleDefinition target;
    readonly ModuleDefinition donor;
    readonly Dictionary<string, TypeDefinition> types;

    ProviderMemberOverlay(ModuleDefinition target, ModuleDefinition donor)
    {
        this.target = target;
        this.donor = donor;
        types = target.GetTypes().ToDictionary(t => t.FullName);
    }

    bool Local(TypeReference t)
    {
        var scope = t.GetElementType().Scope;
        var assembly = scope as AssemblyNameReference;
        return scope == donor || (assembly != null && assembly.FullName == donor.Assembly.Name.FullName);
    }

    void CheckScope(TypeReference t)
    {
        var source = t.GetElementType().Scope as AssemblyNameReference;
        if (source != null && target.AssemblyReferences.Any(a => a.Name == source.Name && a.FullName != source.FullName))
            throw new InvalidDataException("Different version, culture or key for " + source.Name);
    }

    bool SameType(TypeReference from, TypeReference into)
    {
        if (from.FullName != into.FullName) return false;
        var mapped = MapType(from);
        if (mapped.Scope != into.Scope && mapped.Scope.ToString() != into.Scope.ToString()) return false;
        var generic = from as GenericInstanceType;
        if (generic == null) return true;
        var other = into as GenericInstanceType;
        return other != null && generic.GenericArguments.Zip(other.GenericArguments,SameType).All(v => v);
    }

    TypeReference MapType(TypeReference t)
    {
        var generic = t as GenericInstanceType;
        if (generic != null)
        {
            var result = new GenericInstanceType(MapType(generic.ElementType));
            foreach (var arg in generic.GenericArguments) result.GenericArguments.Add(MapType(arg));
            return result;
        }
        if (t is ByReferenceType) return new ByReferenceType(MapType(((ByReferenceType)t).ElementType));
        if (t is ArrayType && ((ArrayType)t).IsVector) return new ArrayType(MapType(((ArrayType)t).ElementType));
        if (t is TypeSpecification || t is GenericParameter)
            throw new InvalidDataException("Unsupported provider type " + t.FullName);
        if (!Local(t)) { CheckScope(t); return target.ImportReference(t); }
        TypeDefinition mapped;
        if (!types.TryGetValue(t.FullName, out mapped)) throw new InvalidDataException("Missing provider type " + t.FullName);
        return mapped;
    }

    MethodReference MapMethod(MethodReference m)
    {
        var generic = m as GenericInstanceMethod;
        if (generic != null)
        {
            var instance = new GenericInstanceMethod(MapMethod(generic.ElementMethod));
            foreach (var t in generic.GenericArguments) instance.GenericArguments.Add(MapType(t));
            return instance;
        }
        if (Local(m.DeclaringType))
        {
            if (m.HasGenericParameters) throw new InvalidDataException("Unsupported local generic member reference");
            return types[m.DeclaringType.FullName].Methods.Single(v => !v.HasGenericParameters && v.FullName == m.FullName &&
                v.HasThis == m.HasThis && SameType(m.ReturnType,v.ReturnType) &&
                v.Parameters.Zip(m.Parameters,(a,b) => SameType(b.ParameterType,a.ParameterType)).All(equal => equal));
        }
        // An external generic declaration can have its own type parameters. Reject references
        // whose signature would import an unresolved reference to this provider.
        if (EmbeddedLocal(m.DeclaringType) || EmbeddedLocal(m.ReturnType) || m.Parameters.Any(v => EmbeddedLocal(v.ParameterType)))
            throw new InvalidDataException("External signature embeds a provider type " + m.FullName);
        CheckScope(m.DeclaringType);
        return target.ImportReference(m);
    }

    bool EmbeddedLocal(TypeReference t)
    {
        if (t is GenericParameter) return false;
        var spec = t as TypeSpecification;
        if (spec != null && EmbeddedLocal(spec.ElementType)) return true;
        var generic = t as GenericInstanceType;
        return Local(t) || (generic != null && generic.GenericArguments.Any(EmbeddedLocal));
    }

    object Operand(object value, MethodDefinition into, IDictionary<Instruction,Instruction> instructions)
    {
        var t = value as TypeReference;
        if (t != null) return MapType(t);
        var m = value as MethodReference;
        if (m != null) return MapMethod(m);
        var f = value as FieldReference;
        if (f != null)
        {
            if (Local(f.DeclaringType)) return types[f.DeclaringType.FullName].Fields.Single(v => v.FullName == f.FullName && SameType(f.FieldType,v.FieldType));
            if (EmbeddedLocal(f.DeclaringType) || EmbeddedLocal(f.FieldType)) throw new InvalidDataException("Unbound external field");
            CheckScope(f.DeclaringType);
            return target.ImportReference(f);
        }
        if (value is VariableDefinition) return into.Body.Variables[((VariableDefinition)value).Index];
        if (value is ParameterDefinition) return into.Parameters[((ParameterDefinition)value).Index];
        if (value is Instruction) return instructions[(Instruction)value];
        if (value is Instruction[]) return ((Instruction[])value).Select(i => instructions[i]).ToArray();
        if (value == null || value is string || value.GetType().IsPrimitive) return value;
        throw new InvalidDataException("Unsupported IL operand " + value.GetType().Name);
    }

    static bool Declaration(MethodDefinition m)
    {
        if (!m.HasBody || m.Body.HasExceptionHandlers) return false;
        var code = m.Body.Instructions.Where(i => i.OpCode != OpCodes.Nop).ToArray();
        int at = m.IsConstructor && !m.IsStatic ? 2 : 0;
        if (code.Length != at + 3) return false;
        if (at != 0 && (code[0].OpCode != OpCodes.Ldarg_0 || code[1].OpCode != OpCodes.Call ||
            ((MethodReference)code[1].Operand).FullName != "System.Void " + m.DeclaringType.BaseType.FullName + "::.ctor()")) return false;
        return code[at].OpCode == OpCodes.Ldstr &&
            (string)code[at].Operand == "Declaration closure: this member is outside the recovered scope" &&
            code[at+1].OpCode == OpCodes.Newobj && ((MethodReference)code[at+1].Operand).FullName ==
            "System.Void System.NotSupportedException::.ctor(System.String)" && code[at+2].OpCode == OpCodes.Throw;
    }

    void Copy(IList<string> request)
    {
        var definitions = donor.GetTypes().SelectMany(t => t.Methods).Where(m => !m.HasGenericParameters).ToLookup(m => m.FullName);
        var selected = new Dictionary<MethodDefinition, MethodDefinition>();
        foreach (var entry in request)
        {
            var pair = entry.Split('\t');
            if (pair.Length != 2) throw new InvalidDataException("Expected an action and method signature");
            var from = definitions[pair[1]].Single();
            var owner = types[from.DeclaringType.FullName];
            if (from.HasGenericParameters || from.DeclaringType.HasGenericParameters || !from.HasBody ||
                from.Body.HasExceptionHandlers || from.IsPInvokeImpl || from.IsAbstract || Declaration(from))
                throw new InvalidDataException("Unsupported donor body " + from.FullName);
            var into = owner.Methods.SingleOrDefault(m => !m.HasGenericParameters && m.FullName == from.FullName);
            if (into == null && pair[0] == "add")
            {
                if (!from.IsStatic || from.IsSpecialName || from.HasOverrides || from.HasCustomAttributes ||
                    from.ImplAttributes != MethodImplAttributes.IL || from.Parameters.Any(p => p.Attributes != ParameterAttributes.None || p.HasCustomAttributes))
                    throw new InvalidDataException("Only ordinary static member additions are supported");
                into = new MethodDefinition(from.Name, from.Attributes, MapType(from.ReturnType));
                foreach (var arg in from.Parameters) into.Parameters.Add(new ParameterDefinition(arg.Name, arg.Attributes, MapType(arg.ParameterType)));
                owner.Methods.Add(into);
            }
            else if (pair[0] != "replace-declaration" || into == null || !Declaration(into) ||
                from.Attributes != into.Attributes || from.ImplAttributes != into.ImplAttributes ||
                from.CallingConvention != into.CallingConvention ||
                !SameType(from.ReturnType,into.ReturnType) ||
                !from.Parameters.Zip(into.Parameters,(a,b) => SameType(a.ParameterType,b.ParameterType)).All(equal => equal) ||
                !from.Parameters.Select(p => p.Attributes).SequenceEqual(into.Parameters.Select(p => p.Attributes)))
                throw new InvalidDataException("Existing member or contract differs " + from.FullName);
            selected.Add(from, into);
        }
        foreach (var selection in selected)
        {
            var from = selection.Key;
            var into = selection.Value;
            into.Body = new MethodBody(into) { InitLocals = from.Body.InitLocals, MaxStackSize = from.Body.MaxStackSize };
            foreach (var local in from.Body.Variables) into.Body.Variables.Add(new VariableDefinition(MapType(local.VariableType)));
            var map = new Dictionary<Instruction,Instruction>();
            foreach (var source in from.Body.Instructions)
            {
                var dest = Instruction.Create(OpCodes.Nop);
                dest.OpCode = source.OpCode;
                into.Body.Instructions.Add(dest);
                map.Add(source,dest);
            }
            foreach (var kv in map) kv.Value.Operand = Operand(kv.Key.Operand, into, map);
        }
    }

    public static int Main(string[] args)
    {
        using (var target = ModuleDefinition.ReadModule(args[0]))
        using (var donor = ModuleDefinition.ReadModule(args[1]))
        {
            if (target.Assembly.Name.FullName != donor.Assembly.Name.FullName || target.Assembly.Name.HasPublicKey ||
                target.Kind != ModuleKind.Dll || donor.Kind != ModuleKind.Dll ||
                target.Assembly.Modules.Count != 1 || donor.Assembly.Modules.Count != 1 || File.Exists(args[3]))
                throw new InvalidDataException("Provider identities or output differ");
            new ProviderMemberOverlay(target,donor).Copy(File.ReadAllLines(args[2]));
            target.Write(args[3],new WriterParameters { DeterministicMvid=true, Timestamp=0 });
        }
        return 0;
    }
}
