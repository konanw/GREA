using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;

namespace Grea.Recovery {
    // Inspect the compiled candidate in the Editor without invoking game methods.
    public static class RuntimeDependencies {
        [Serializable] public class Root { public string assembly, type, method; public string[] parameters; public bool matchParameters; }
        [Serializable] public class Finding { public string kind, detail; public string[] methods, edges; }
        [Serializable] public class Result {
            public string status;
            public int visited, externalEdges, dynamicEdges;
            public Finding[] findings;
        }

        const BindingFlags Declared = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance |
                                      BindingFlags.Static | BindingFlags.DeclaredOnly;
        static readonly Dictionary<short, OpCode> Codes = typeof(OpCodes).GetFields(BindingFlags.Public | BindingFlags.Static)
            .Where(f => f.FieldType == typeof(OpCode)).Select(f => (OpCode)f.GetValue(null)).ToDictionary(op => op.Value);
        sealed class Step { public MethodBase method; public Step parent; public string edge; }

        static string Name(MethodBase method) {
            string generic = method.IsGenericMethod
                ? "<" + string.Join(",", method.GetGenericArguments().Select(t => t.ToString())) + ">" : "";
            return method.DeclaringType.Assembly.GetName().Name + "::" + method.DeclaringType + "." +
                method.Name + generic + "(" + string.Join(",", method.GetParameters().Select(p => p.ParameterType.ToString())) + ")";
        }
        static MethodBase Entry(Assembly asm, Root entry) {
            var type = asm.GetType(entry.type, true);
            var candidates = type.GetMethods(Declared).Cast<MethodBase>().Concat(type.GetConstructors(Declared));
            var matches = candidates.Where(m => m.Name == entry.method && (!entry.matchParameters ||
                m.GetParameters().Select(p => p.ParameterType.ToString()).SequenceEqual(entry.parameters))).ToArray();
            if (matches.Length != 1) throw new InvalidDataException("Missing or ambiguous dependency entry: " + entry.type + "." + entry.method);
            return matches[0];
        }

        static int OperandSize(OperandType type, byte[] il, int at) {
            switch (type) {
                case OperandType.InlineNone: return 0;
                case OperandType.ShortInlineI: case OperandType.ShortInlineVar: case OperandType.ShortInlineBrTarget: return 1;
                case OperandType.InlineVar: return 2;
                case OperandType.InlineI8: case OperandType.InlineR: return 8;
                case OperandType.InlineSwitch:
                    int count = BitConverter.ToInt32(il, at);
                    if (count < 0 || count > (il.Length-at-4)/4) throw new InvalidDataException("Invalid IL switch");
                    return 4 + count*4;
                default: return 4;
            }
        }
        static bool GapText(string s) => s == "Declaration closure: this member is outside the recovered scope" ||
            s.StartsWith("GREA unrecovered source method ", StringComparison.Ordinal);

        public static Result Inspect(Root[] roots, string[] assemblies) {
            var allowed = new HashSet<string>(assemblies, StringComparer.Ordinal);
            var loaded = AppDomain.CurrentDomain.GetAssemblies().Where(a => allowed.Contains(a.GetName().Name))
                .ToDictionary(a => a.GetName().Name, StringComparer.Ordinal);
            var result = new Result();
            var findings = new List<Finding>();
            var visited = new HashSet<MethodBase>();
            var queue = new Queue<Step>();
            var reported = new HashSet<string>();
            bool limited = false;
            void Report(Step s, string kind, string detail) {
                if (!reported.Add(kind + "|" + Name(s.method) + "|" + detail)) return;
                var methods = new Stack<string>(); var edges = new Stack<string>();
                for (var p=s; p!=null; p=p.parent) {
                    methods.Push(Name(p.method));
                    if (p.parent!=null) edges.Push(p.edge);
                }
                findings.Add(new Finding { kind=kind, detail=detail, methods=methods.ToArray(), edges=edges.ToArray() });
            }
            void Follow(Step from, MethodBase method, string edge) {
                if (method == null || method.DeclaringType == null) return;
                if (!allowed.Contains(method.DeclaringType.Assembly.GetName().Name)) { ++result.externalEdges; return; }
                if (!visited.Add(method)) return;
                if (visited.Count > 16384) {
                    if (!limited) Report(new Step {method=method,parent=from,edge=edge}, "inspection limit", "16384 methods");
                    limited=true;
                    return;
                }
                queue.Enqueue(new Step {method=method, parent=from, edge=edge});
            }
            foreach (var root in roots) {
                if (!loaded.TryGetValue(root.assembly, out var assembly)) throw new InvalidDataException("Missing dependency entry assembly: " + root.assembly);
                Follow(null, Entry(assembly, root), "");
            }
            while (queue.Count != 0 && !limited) {
                var step=queue.Dequeue(); var m=step.method; ++result.visited;
                if (m.IsAbstract) { ++result.dynamicEdges; continue; }
                try {
                    if (m.IsStatic || m.IsConstructor) Follow(step, m.DeclaringType.TypeInitializer, "type initialization");
                    var il=m.GetMethodBody()?.GetILAsByteArray();
                    if (il==null) { ++result.externalEdges; continue; }
                    var typeArgs=m.DeclaringType.IsGenericType ? m.DeclaringType.GetGenericArguments() : null;
                    var methodArgs=m.IsGenericMethod ? m.GetGenericArguments() : null;
                    string literal=null, exception=null;
                    for (int i=0; i<il.Length;) {
                        short code=il[i++];
                        if (code==0xfe) code=unchecked((short)(0xfe00|il[i++]));
                        var op=Codes[code]; int at=i; i=checked(i+OperandSize(op.OperandType, il, i));
                        if (i>il.Length) throw new InvalidDataException("Truncated IL operand");
                        if (op==OpCodes.Nop) continue;
                        if (op==OpCodes.Throw && exception!=null) Report(step,"placeholder",exception);
                        exception=null;
                        if (op.OperandType==OperandType.InlineMethod) {
                            var target=m.Module.ResolveMethod(BitConverter.ToInt32(il,at),typeArgs,methodArgs);
                            var owner=target.DeclaringType;
                            if (op==OpCodes.Newobj && owner==typeof(NotSupportedException) && literal!=null && GapText(literal))
                                exception=literal;
                            if (owner?.FullName=="Grea.Recovery.GreaGap" && target.Name=="Unrecovered" ||
                                owner?.FullName=="Grea.Recovery.GreaGapException" && op==OpCodes.Newobj)
                                Report(step,"partial body",literal ?? target.Name);
                            // Native AddComponent<T> constructs the closed managed component, including its field initializers.
                            if (owner==typeof(UnityEngine.GameObject) && target.Name=="AddComponent" && target.IsGenericMethod) {
                                var component=target.GetGenericArguments().Single();
                                if (!component.ContainsGenericParameters)
                                    Follow(step, component.GetConstructor(Declared, null, Type.EmptyTypes, null), "AddComponent<T> constructor");
                                else ++result.dynamicEdges;
                            }
                            if ((op==OpCodes.Callvirt || op==OpCodes.Ldvirtftn) && target.IsVirtual &&
                                !target.IsFinal && owner!=null && !owner.IsSealed) ++result.dynamicEdges;
                            Follow(step,target,op.Name);
                        } else if (op==OpCodes.Ldsfld || op==OpCodes.Ldsflda || op==OpCodes.Stsfld) {
                            var field=m.Module.ResolveField(BitConverter.ToInt32(il,at),typeArgs,methodArgs);
                            Follow(step,field.DeclaringType?.TypeInitializer,op.Name+" initialization");
                        } else if (op==OpCodes.Calli) ++result.dynamicEdges;
                        literal=op==OpCodes.Ldstr ? m.Module.ResolveString(BitConverter.ToInt32(il,at)) : null;
                    }
                } catch (Exception error) when (error is ArgumentException || error is BadImageFormatException ||
                    error is InvalidDataException || error is NotSupportedException || error is MissingMemberException ||
                    error is TypeLoadException || error is FileNotFoundException || error is InvalidOperationException) {
                    Report(step,"unresolved metadata",error.GetType().Name+": "+error.Message);
                }
            }
            result.findings=findings.ToArray();
            result.status=limited || findings.Any(f=>f.kind=="unresolved metadata") ? "incomplete" :
                findings.Count>0 ? "known_gaps" : "no_known_gaps";
            return result;
        }
    }
}
