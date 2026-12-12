"""Hosting surface of the generated runtime: modules, declared host members and bound hosts.

Generated code reaches its host in two ways: through module ``require`` calls of
the source package format and through undeclared global names. This template
gives both a deterministic shape:

* a module registry (``DefineModule``/``RequireModule``) with package-relative
  path resolution and a small table of standard helper modules whose exact
  behaviour is part of the language library;
* declared host members (``DeclareHostPath``): the names a host must provide
  exist, but reading an unbound member raises a source error that names the
  exact path, so a run stops at the first missing binding instead of guessing;
* host profiles (``IHostProfile``) that install real bindings for a family of
  hosts. Nothing here evaluates source text.
"""


def template():
    return HOSTING


HOSTING = r'''
// A host profile installs real bindings on the source global object.
public interface ICLASSNAMEHostProfile {
    string Name { get; }
    // Host paths (dotted, from the source global object) that this profile binds.
    System.Collections.Generic.IEnumerable<string> BoundPaths { get; }
    void Install();
}
public static partial class CLASSNAME {
    // ---- host members that are declared but not bound
    public static System.Exception HostNotBound(string path) {
        var error = MakeError("Error", "Host member '" + path + "' is not bound");
        error.DefineHidden("name", "HostNotBoundError");
        error.DefineHidden("hostPath", path);
        return new CLASSNAMEThrow(error);
    }
    public static string HostPathOf(object thrown) {
        var record = thrown as CLASSNAMEObject;
        if (record == null) return null;
        object path = record.Own("hostPath") != null ? record.ReadKey("hostPath") : null;
        return path as string;
    }
    private static readonly System.Collections.Generic.HashSet<object> unboundGetters = new System.Collections.Generic.HashSet<object>();
    public static bool IsUnboundHostMember(object owner, string name) {
        if (!(owner is CLASSNAMEObject || owner is CLASSNAMEFunction)) return false;
        var own = PropertyStore(owner).Own(name);
        return own != null && own.Accessor && unboundGetters.Contains(own.Getter);
    }
    private static readonly System.Collections.Generic.HashSet<string> declaredHostPaths = new System.Collections.Generic.HashSet<string>(System.StringComparer.Ordinal);
    public static System.Collections.Generic.IEnumerable<string> DeclaredHostPaths { get { return declaredHostPaths; } }
    private sealed class ConstructorBinding {
        internal System.Func<object, object[], object> Initialize;
    }
    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<CLASSNAMEFunction, ConstructorBinding> constructorBindings =
        new System.Runtime.CompilerServices.ConditionalWeakTable<CLASSNAMEFunction, ConstructorBinding>();
    // Upgrade the declaration in place: source aliases, prototype methods and static properties keep their identity.
    public static object BindDeclaredConstructor(string path, System.Func<object, object[], object> initialize) {
        DeclareHostPath(path);
        object current = GlobalObject;
        foreach (var key in path.Split('.')) current = ReadProperty(current, key);
        if (!(current is CLASSNAMEFunction cls)) throw ThrowError("TypeError", "Expected a class at " + path);
        if (constructorBindings.TryGetValue(cls, out var binding)) {
            binding.Initialize = initialize;
            declaredHostPaths.Remove(path);
        }
        return cls;
    }
    // A declared constructor exists as a value (typeof, extends, instanceof) but cannot run.
    public static CLASSNAMEFunction DeclaredConstructor(string path) {
        var binding = new ConstructorBinding();
        var ctor = new CLASSNAMEFunction(0, (receiver, args, self) => {
            if (binding.Initialize == null) throw HostNotBound(path);
            return binding.Initialize((object)receiver, args);
        }, true);
        constructorBindings.Add(ctor, binding);
        ctor.Properties.DefineData("name", path.Substring(path.LastIndexOf('.') + 1), false, false, true);
        return ctor;
    }
    // CamelCase names (Node, EventHandler) are classes by the source convention; ALL_CAPS names are constants.
    private static bool LooksLikeConstructor(string segment) {
        if (segment.Length == 0 || !char.IsUpper(segment[0])) return false;
        foreach (char c in segment) if (char.IsLower(c)) return true;
        return false;
    }
    // A declared method: reading it yields a function, calling it raises HostNotBound.
    public static CLASSNAMEFunction DeclaredMethod(string path) {
        var method = new CLASSNAMEFunction(0, (receiver, args, self) => { throw HostNotBound(path); }, false);
        method.Properties.DefineData("name", path.Substring(path.LastIndexOf('.') + 1), false, false, true);
        return method;
    }
    // Declare one dotted host path. Existing members are never replaced; missing intermediate
    // members become plain records (or declared constructors for capitalized names); a missing
    // leaf becomes an accessor that raises HostNotBound when read.
    public static void DeclareHostPath(string path) { DeclareHostPath(path, false); }
    // callable: the source only ever calls this member, so it is declared as a method.
    public static void DeclareHostPath(string path, bool callable) {
        if (string.IsNullOrEmpty(path)) throw new System.ArgumentException("Empty host path");
        string[] parts = path.Split('.');
        object current = GlobalObject;
        for (int i = 0; i < parts.Length; i++) {
            string name = parts[i];
            if (name.Length == 0) throw new System.ArgumentException("Invalid host path: " + path);
            if (!(current is CLASSNAMEObject || current is CLASSNAMEFunction)) return;  // a bound host value owns the rest
            var store = PropertyStore(current);
            var own = store.Own(name);
            string prefix = string.Join(".", parts, 0, i + 1);
            bool leaf = i == parts.Length - 1;
            if (own == null) {
                // An inherited host member already owns this path. Declarations must not
                // shadow its implementation or add properties to a shared base object.
                if (HasProperty(current, name)) return;
                if (leaf && (LooksLikeConstructor(name) || callable || (i > 0 && parts[i - 1] == "prototype"))) {
                    // Classes and methods exist as values; using them raises HostNotBound.
                    object member = LooksLikeConstructor(name) ? (object)DeclaredConstructor(prefix) : DeclaredMethod(prefix);
                    store.DefineData(name, member, true, false, true);
                    declaredHostPaths.Add(prefix);
                    return;
                }
                if (leaf) {
                    var getter = Builtin(0, (receiver, args) => { throw HostNotBound(prefix); });
                    unboundGetters.Add(getter);
                    store.DefineAccessor(name, getter);
                    store.Own(name).Setter = Builtin(1, (receiver, args) => {
                        var target = PropertyStore(receiver);
                        target.DefineData(name, Argument(args, 0), true, true, true);
                        if (object.ReferenceEquals(store, target)) {
                            unboundGetters.Remove(getter);
                            declaredHostPaths.Remove(prefix);
                        }
                        return Undefined;
                    });
                    declaredHostPaths.Add(prefix);
                    return;
                }
                object created = LooksLikeConstructor(name) ? (object)DeclaredConstructor(prefix) : new CLASSNAMEObject();
                store.DefineData(name, created, true, false, true);
                declaredHostPaths.Add(prefix);
                current = created;
                continue;
            }
            if (leaf) return;
            if (own.Accessor) {
                // A declared leaf that turns out to have members becomes a container.
                if (!unboundGetters.Remove(own.Getter)) return;
                object created = LooksLikeConstructor(name) ? (object)DeclaredConstructor(prefix) : new CLASSNAMEObject();
                store.DefineData(name, created, true, false, true);
                current = created;
                continue;
            }
            current = own.Value;
        }
    }
    // Bind one dotted host path to a value, creating plain records for missing intermediates.
    public static void BindHostPath(string path, object value) {
        if (string.IsNullOrEmpty(path)) throw new System.ArgumentException("Empty host path");
        string[] parts = path.Split('.');
        if (System.Array.IndexOf(parts, "") >= 0) throw new System.ArgumentException("Invalid host path: " + path);
        object current = GlobalObject;
        for (int i = 0; i < parts.Length - 1; i++) {
            var store = PropertyStore(current);
            var own = store.Own(parts[i]);
            if (own == null || (own.Accessor && unboundGetters.Remove(own.Getter))) {
                var created = new CLASSNAMEObject(); store.DefineData(parts[i], created, true, false, true); current = created;
            } else current = own.Accessor ? ReadProperty(current, parts[i]) : own.Value;
        }
        var owner = PropertyStore(current);
        string leaf = parts[parts.Length - 1];
        var previous = owner.Own(leaf);
        if (previous != null && previous.Accessor) unboundGetters.Remove(previous.Getter);
        owner.DefineData(leaf, value, true, false, true);
        declaredHostPaths.Remove(path);
    }
    private static readonly System.Collections.Generic.Dictionary<string, ICLASSNAMEHostProfile> installedProfiles = new System.Collections.Generic.Dictionary<string, ICLASSNAMEHostProfile>(System.StringComparer.Ordinal);
    public static ICLASSNAMEHostProfile InstallHostProfile(ICLASSNAMEHostProfile profile) {
        ICLASSNAMEHostProfile installed;
        if (installedProfiles.TryGetValue(profile.Name, out installed)) return installed;
        profile.Install();
        installedProfiles.Add(profile.Name, profile);
        return profile;
    }

    // ---- package modules: define(id, factory) and require(id) of the source package format
    private sealed class ModuleRecord { internal object Factory; internal CLASSNAMEObject Module; }
    private static readonly System.Collections.Generic.Dictionary<string, ModuleRecord> modules = new System.Collections.Generic.Dictionary<string, ModuleRecord>(System.StringComparer.Ordinal);
    public static System.Collections.Generic.IEnumerable<string> DefinedModules { get { return modules.Keys; } }
    public static string ResolveModuleId(string id, string from) {
        if (string.IsNullOrEmpty(id)) throw ThrowError("Error", "Empty module id");
        var parts = new System.Collections.Generic.List<string>();
        if (id.StartsWith("./", System.StringComparison.Ordinal) || id.StartsWith("../", System.StringComparison.Ordinal)) {
            if (!string.IsNullOrEmpty(from)) {
                int slash = from.LastIndexOf('/');
                if (slash > 0) parts.AddRange(from.Substring(0, slash).Split('/'));
            }
        }
        foreach (string part in id.Split('/')) {
            if (part.Length == 0 || part == ".") continue;
            if (part == "..") { if (parts.Count > 0) parts.RemoveAt(parts.Count - 1); continue; }
            parts.Add(part);
        }
        string path = string.Join("/", parts);
        return path.EndsWith(".js", System.StringComparison.Ordinal) ? path : path + ".js";
    }
    public static void DefineModule(string id, object factory) {
        string path = ResolveModuleId(id, null);
        if (!IsCallable(factory) && !IsObject(factory)) throw ThrowError("TypeError", "Module factory must be a function or exports value: " + path);
        modules[path] = new ModuleRecord { Factory = factory };
    }
    public static dynamic RequireModule(string id, string from) {
        string path = ResolveModuleId(id, from);
        ModuleRecord record;
        if (!modules.TryGetValue(path, out record)) {
            object standard = StandardModule(path);
            if (standard == null) throw ThrowError("Error", "Cannot find module '" + id + "' from '" + (from ?? "") + "'");
            // A standard module provides its exports value directly; it is not a factory.
            record = new ModuleRecord { Module = NewModuleObject(path) };
            record.Module.WriteKey("exports", standard);
            modules[path] = record;
        }
        if (record.Module != null) return ReadProperty(record.Module, "exports");
        // Publish the in-progress exports for cycles. A failed factory must run again on the next require.
        record.Module = NewModuleObject(path);
        try {
            object exports = ReadProperty(record.Module, "exports");
            if (IsCallable(record.Factory)) CallFunction(record.Factory, exports, ModuleRequire(path), record.Module, exports);
            else record.Module.WriteKey("exports", record.Factory);
            return ReadProperty(record.Module, "exports");
        } catch {
            record.Module = null;
            throw;
        }
    }
    // The require function a module sees: ids resolve against the module's own path.
    public static CLASSNAMEFunction ModuleRequire(string from) {
        return Builtin(1, (receiver, args) => RequireModule(ToStringValue(Argument(args, 0)), from));
    }
    // A module object for running a generated module function as the package loader would.
    public static CLASSNAMEObject NewModuleObject(string path) {
        var module = new CLASSNAMEObject();
        module.Add("exports", new CLASSNAMEObject());
        module.Add("id", path);
        return module;
    }
    // Standard helper modules whose behaviour is part of the language library. Polyfill helpers
    // only install builtins the runtime already provides, so their exports are an empty object.
    private static object StandardModule(string path) {
        const string prefix = "@babel/runtime/helpers/";
        if (!path.StartsWith(prefix, System.StringComparison.Ordinal)) return null;
        string name = path.Substring(prefix.Length);
        if (name.EndsWith(".js", System.StringComparison.Ordinal)) name = name.Substring(0, name.Length - 3);
        switch (name) {
            case "Objectvalues": case "Objectentries": case "Arrayincludes": case "Arrayfind": case "ArrayfindIndex":
            case "Objectassign": case "Stringincludes": case "StringstartsWith": case "StringendsWith": case "PromiseFinally":
                return new CLASSNAMEObject();
            case "typeof":
                return Builtin(1, (receiver, args) => TypeOf(Argument(args, 0)));
            case "interopRequireDefault":
                return Builtin(1, (receiver, args) => {
                    object value = Argument(args, 0);
                    if (IsObject(value) && Truth(ReadProperty(value, "__esModule"))) return value;
                    var wrapper = new CLASSNAMEObject(); wrapper.Add("default", value); return wrapper;
                });
            case "classCallCheck":
                return Builtin(2, (receiver, args) => {
                    if (!InstanceOf(Argument(args, 0), Argument(args, 1))) throw ThrowError("TypeError", "Cannot call a class as a function");
                    return Undef;
                });
            case "defineProperty":
                return Builtin(3, (receiver, args) => {
                    object target = Argument(args, 0), key = Argument(args, 1);
                    if (HasProperty(target, key)) { var descriptor = new CLASSNAMEObject(); descriptor.Add("value", Argument(args, 2)); descriptor.Add("enumerable", true); descriptor.Add("configurable", true); descriptor.Add("writable", true);
                        CallFunction(ReadProperty(ObjectConstructor, "defineProperty"), ObjectConstructor, target, key, descriptor); }
                    else WriteProperty(target, key, Argument(args, 2));
                    return target;
                });
            default:
                return null;
        }
    }
}
'''
