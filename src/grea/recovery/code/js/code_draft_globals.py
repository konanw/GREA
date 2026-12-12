"""Source global environment and ECMAScript built-ins for generated C# code.

Statically generated code resolves undeclared source identifiers against one
global object at run time, exactly as the source language does. The built-ins
below implement the language library in CLR code; they never evaluate source
text. Engine and platform objects (for example an engine namespace or a
mini-game API) are not part of the language: a host registers them with
``DefineGlobal`` and an unregistered name raises a source ReferenceError.
"""

from grea.recovery.code.js.code_draft_library import library
from grea.recovery.code.js.code_draft_hosting import template as hosting


def template():
    return (CORE + library() + hosting()).replace('\r\n', '\n')


CORE = r'''
// Thrown source values keep their identity across CLR try/catch.
public sealed class CLASSNAMEThrow : System.Exception {
    public readonly object Value;
    public CLASSNAMEThrow(object value) : base(CLASSNAME.DescribeThrown(value)) { Value = value; }
}
// Host constructors (engine classes) implement this to take part in new/instanceof.
public interface ICLASSNAMEConstructor {
    object Construct(object[] arguments);
    bool HasInstance(object value);
}
public sealed class CLASSNAMESymbol {
    private static int next;
    public readonly string Description;
    internal readonly string PropertyKey;
    public CLASSNAMESymbol(string description) { Description = description; PropertyKey = "@@sym:" + System.Threading.Interlocked.Increment(ref next) + ":" + description; }
    public override string ToString() { return "Symbol(" + Description + ")"; }
}
// Undeclared source identifiers resolve here at run time.
public sealed class CLASSNAMEGlobalScope : System.Dynamic.DynamicObject {
    private readonly bool strict;
    public CLASSNAMEGlobalScope(bool strict = false) { this.strict = strict; }
    public object this[string name] {
        get { return CLASSNAME.GlobalValue(name); }
        set {
            if (strict && !CLASSNAME.HasGlobal(name)) throw CLASSNAME.ThrowError("ReferenceError", name + " is not defined");
            CLASSNAME.GlobalObject.WriteKey(name, value);
        }
    }
    public override bool TryGetMember(System.Dynamic.GetMemberBinder binder, out object result) { result = CLASSNAME.GlobalValue(binder.Name); return true; }
    public override bool TrySetMember(System.Dynamic.SetMemberBinder binder, object value) { this[binder.Name] = value; return true; }
    public override bool TryInvokeMember(System.Dynamic.InvokeMemberBinder binder, object[] args, out object result) {
        result = CLASSNAME.CallFunction((object)CLASSNAME.GlobalValue(binder.Name), CLASSNAME.Undef, args); return true;
    }
}
// Absent slots travel with the list during inserts/removals. Indexed reads and enumeration
// expose the inherited property or undefined; an explicitly stored undefined remains present.
public sealed class CLASSNAMEArray : System.Collections.Generic.List<dynamic>, System.Collections.IList,
        System.Collections.Generic.IList<object>, System.Dynamic.IDynamicMetaObjectProvider {
    public static readonly object Hole = new CLASSNAME.UndefinedValue();
    internal CLASSNAMEObject Extra;
    internal bool Frozen;
    public CLASSNAMEArray() { }
    public CLASSNAMEArray(int capacity) : base(capacity) { }
    public CLASSNAMEArray(System.Collections.IEnumerable items) { foreach (object item in items) Add(item); }
    internal bool HasSlot(int index) { return index >= 0 && index < Count && !object.ReferenceEquals((object)base[index], Hole); }
    public new dynamic this[int index] {
        get { return HasSlot(index) ? (object)base[index] : CLASSNAME.ReadProperty(this, index); }
        set { RequireMutable(); base[index] = value; }
    }
    internal void RequireMutable() { if (Frozen) throw CLASSNAME.ThrowError("TypeError", "Cannot modify a frozen array"); }
    public new void Add(dynamic item) { RequireMutable(); base.Add((object)item); }
    object System.Collections.IList.this[int index] { get { return this[index]; } set { RequireMutable(); base[index] = value; } }
    int System.Collections.IList.Add(object value) { RequireMutable(); base.Add(value); return Count - 1; }
    void System.Collections.IList.Insert(int index,object value) { RequireMutable(); base.Insert(index,value); }
    void System.Collections.IList.Remove(object value) { RequireMutable(); base.Remove(value); }
    void System.Collections.IList.RemoveAt(int index) { RequireMutable(); base.RemoveAt(index); }
    void System.Collections.IList.Clear() { RequireMutable(); base.Clear(); }
    bool System.Collections.IList.IsReadOnly { get { return Frozen; } }
    bool System.Collections.Generic.ICollection<object>.IsReadOnly { get { return Frozen; } }
    object System.Collections.Generic.IList<object>.this[int index] { get { return this[index]; } set { RequireMutable(); base[index] = value; } }
    void System.Collections.Generic.ICollection<object>.Add(object value) { RequireMutable(); base.Add(value); }
    void System.Collections.Generic.ICollection<object>.Clear() { RequireMutable(); base.Clear(); }
    bool System.Collections.Generic.ICollection<object>.Remove(object value) { RequireMutable(); return base.Remove(value); }
    void System.Collections.Generic.IList<object>.Insert(int index,object value) { RequireMutable(); base.Insert(index,value); }
    void System.Collections.Generic.IList<object>.RemoveAt(int index) { RequireMutable(); base.RemoveAt(index); }
    public new System.Collections.Generic.IEnumerator<object> GetEnumerator() { for (int i = 0; i < Count; i++) yield return this[i]; }
    System.Collections.IEnumerator System.Collections.IEnumerable.GetEnumerator() { return GetEnumerator(); }
    void System.Collections.ICollection.CopyTo(System.Array array, int index) { foreach (object item in this) array.SetValue(item, index++); }
    public new void CopyTo(object[] array, int index) { foreach (object item in this) array[index++] = item; }
    public object ReadKey(object key) { return CLASSNAME.ReadProperty(this, key); }
    public object WriteKey(object key, object value) { return CLASSNAME.WriteProperty(this, key, value); }
    public object InvokeKey(string name, object[] arguments) { return CLASSNAME.InvokeMemberValue(this, name, arguments); }
    public System.Dynamic.DynamicMetaObject GetMetaObject(System.Linq.Expressions.Expression expression) { return new CLASSNAMEListMetaObject(expression, this, typeof(CLASSNAMEArray)); }
}
internal sealed class CLASSNAMEListMetaObject : System.Dynamic.DynamicMetaObject {
    private readonly System.Type type;
    public CLASSNAMEListMetaObject(System.Linq.Expressions.Expression expression, object value, System.Type type)
        : base(expression, System.Dynamic.BindingRestrictions.Empty, value) { this.type = type; }
    private System.Dynamic.DynamicMetaObject Call(string method, params System.Linq.Expressions.Expression[] arguments) {
        return new System.Dynamic.DynamicMetaObject(
            System.Linq.Expressions.Expression.Call(System.Linq.Expressions.Expression.Convert(Expression, type), type.GetMethod(method), arguments),
            System.Dynamic.BindingRestrictions.GetTypeRestriction(Expression, type));
    }
    private static System.Linq.Expressions.Expression Box(System.Dynamic.DynamicMetaObject value) {
        return System.Linq.Expressions.Expression.Convert(value.Expression, typeof(object));
    }
    public override System.Dynamic.DynamicMetaObject BindGetMember(System.Dynamic.GetMemberBinder binder) {
        return Call("ReadKey", System.Linq.Expressions.Expression.Constant(binder.Name, typeof(object)));
    }
    public override System.Dynamic.DynamicMetaObject BindSetMember(System.Dynamic.SetMemberBinder binder, System.Dynamic.DynamicMetaObject value) {
        return Call("WriteKey", System.Linq.Expressions.Expression.Constant(binder.Name, typeof(object)), Box(value));
    }
    public override System.Dynamic.DynamicMetaObject BindGetIndex(System.Dynamic.GetIndexBinder binder, System.Dynamic.DynamicMetaObject[] indices) {
        return indices.Length == 1 ? Call("ReadKey", Box(indices[0])) : binder.FallbackGetIndex(this, indices);
    }
    public override System.Dynamic.DynamicMetaObject BindSetIndex(System.Dynamic.SetIndexBinder binder, System.Dynamic.DynamicMetaObject[] indices, System.Dynamic.DynamicMetaObject value) {
        return indices.Length == 1 ? Call("WriteKey", Box(indices[0]), Box(value)) : binder.FallbackSetIndex(this, indices, value);
    }
    public override System.Dynamic.DynamicMetaObject BindInvokeMember(System.Dynamic.InvokeMemberBinder binder, System.Dynamic.DynamicMetaObject[] arguments) {
        var expressions = new System.Linq.Expressions.Expression[arguments.Length];
        for (int i = 0; i < arguments.Length; i++) expressions[i] = Box(arguments[i]);
        return Call("InvokeKey", System.Linq.Expressions.Expression.Constant(binder.Name),
            System.Linq.Expressions.Expression.NewArrayInit(typeof(object), expressions));
    }
}
public static partial class CLASSNAME {
    // The shared undefined value with a static type, so library calls bind at compile time.
    internal static object Undef { get { return (object)Undefined; } }
    public static CLASSNAMEObject GlobalObject { get; private set; }
    public static readonly dynamic Global = new CLASSNAMEGlobalScope();
    public static readonly dynamic StrictGlobal = new CLASSNAMEGlobalScope(true);
    public static CLASSNAMEObject ArrayPrototype { get; private set; }
    public static CLASSNAMEObject StringPrototype { get; private set; }
    public static CLASSNAMEObject NumberPrototype { get; private set; }
    public static CLASSNAMEObject BooleanPrototype { get; private set; }
    public static CLASSNAMEObject SymbolPrototype { get; private set; }
    public static CLASSNAMEObject ErrorPrototype { get; private set; }
    // level is log, info, debug, warn or error. A Unity host installs UnityEngine.Debug here.
    public static System.Action<string, string> LogSink = (level, text) => {
        if (level == "error" || level == "warn") System.Console.Error.WriteLine(text); else System.Console.Out.WriteLine(text);
    };
    public static System.Func<double> RandomSource;
    private static readonly System.Random random = new System.Random();

    // ---- host registration and lookup
    public static void DefineGlobal(string name, object value) { GlobalObject.DefineData(name, value, true, false, true); }
    public static bool HasGlobal(string name) { return GlobalObject.HasProperty(name); }
    public static dynamic GlobalValue(string name) {
        if (!GlobalObject.HasProperty(name)) throw ThrowError("ReferenceError", name + " is not defined");
        return GlobalObject.ReadKey(name);
    }
    public static string TypeOfGlobal(string name) {
        if (!GlobalObject.HasProperty(name)) return "undefined";
        // A host member that is declared but not bound is absent, exactly as on a host without it.
        if (IsUnboundHostMember(GlobalObject, name)) return "undefined";
        return TypeOf(GlobalObject.ReadKey(name));
    }
    public static CLASSNAMEFunction HostFunction(int arity, System.Func<object, object[], object> body) { return Builtin(arity, body); }

    // Evaluates an expression for its effects where the CLR requires a statement.
    public static void Discard(object value) { }

    // ---- thrown values
    public static string DescribeThrown(object value) {
        try {
            var record = value as CLASSNAMEObject;
            if (record != null && record.HasProperty("message")) {
                object name = record.ReadKey("name");
                return (IsUndefined(name) ? "Error" : ToStringValue(name)) + ": " + ToStringValue(record.ReadKey("message"));
            }
            return ToStringValue(value);
        } catch (System.Exception) { return "Source value thrown"; }
    }
    public static System.Exception Throw(object value) {
        var record = value as CLASSNAMEObject;
        if (record != null && record.Slot is System.Exception && !(record.Slot is CLASSNAMEThrow)) return new CLASSNAMEThrow(value);
        return new CLASSNAMEThrow(value);
    }
    public static dynamic Caught(System.Exception error) {
        var inner = error as System.Reflection.TargetInvocationException;
        while (inner != null && inner.InnerException != null) { error = inner.InnerException; inner = error as System.Reflection.TargetInvocationException; }
        var thrown = error as CLASSNAMEThrow;
        if (thrown != null) return thrown.Value;
        string kind = error is System.NullReferenceException || error is System.InvalidCastException || error is Microsoft.CSharp.RuntimeBinder.RuntimeBinderException ? "TypeError"
            : error is System.ArgumentOutOfRangeException || error is System.IndexOutOfRangeException ? "RangeError" : "Error";
        var result = MakeError(kind, error.Message);
        result.Slot = error;
        result.DefineHidden("stack", error.ToString());
        return result;
    }
    internal static CLASSNAMEObject MakeError(string kind, string message) {
        object ctor = GlobalObject.ReadKey(kind);
        object proto = ctor is CLASSNAMEFunction ? ((CLASSNAMEFunction)ctor).ReadProperty("prototype") : ErrorPrototype;
        var result = new CLASSNAMEObject(IsObject(proto) ? proto : ErrorPrototype);
        result.DefineHidden("message", message);
        result.DefineHidden("stack", kind + ": " + message);
        return result;
    }
    public static System.Exception ThrowError(string kind, string message) { return new CLASSNAMEThrow(MakeError(kind, message)); }

    // ---- conversions
    internal static object NormalizeNumber(double value) {
        if (value >= -2147483648.0 && value <= 2147483647.0 && value == System.Math.Floor(value) && !(value == 0 && 1 / value < 0)) return (int)value;
        return value;
    }
    public static double ToNumber(object value) {
        if (IsObject(value)) return PrimitiveNumber(ToPrimitive(value, "number"));
        return PrimitiveNumber(value);
    }
    public static double ToInteger(object value) {
        double number = ToNumber(value);
        if (double.IsNaN(number)) return 0;
        if (double.IsInfinity(number)) return number;
        return System.Math.Truncate(number);
    }
    internal static int ClampIndex(object value, int length, int fallback) {
        if (IsUndefined(value)) return fallback;
        double number = ToInteger(value);
        if (number < 0) number = System.Math.Max(0, length + number);
        return (int)System.Math.Min(number, length);
    }
    public static string NumberToString(double value) {
        if (double.IsNaN(value)) return "NaN";
        if (double.IsPositiveInfinity(value)) return "Infinity";
        if (double.IsNegativeInfinity(value)) return "-Infinity";
        if (value == 0) return "0";
        string text = value.ToString("R", System.Globalization.CultureInfo.InvariantCulture);
        bool negative = text[0] == '-';
        if (negative) text = text.Substring(1);
        int exponent = 0, marker = text.IndexOfAny(new[] { 'E', 'e' });
        if (marker >= 0) { exponent = int.Parse(text.Substring(marker + 1), System.Globalization.CultureInfo.InvariantCulture); text = text.Substring(0, marker); }
        int dot = text.IndexOf('.');
        string digits = dot < 0 ? text : text.Substring(0, dot) + text.Substring(dot + 1);
        int point = (dot < 0 ? text.Length : dot) + exponent;
        int leading = 0;
        while (leading < digits.Length - 1 && digits[leading] == '0') { leading++; }
        digits = digits.Substring(leading); point -= leading;
        digits = digits.TrimEnd('0');
        if (digits.Length == 0) return "0";
        int count = digits.Length;
        string result;
        if (count <= point && point <= 21) result = digits + new string('0', point - count);
        else if (0 < point && point <= 21) result = digits.Substring(0, point) + "." + digits.Substring(point);
        else if (-6 < point && point <= 0) result = "0." + new string('0', -point) + digits;
        else {
            int e = point - 1;
            result = digits.Substring(0, 1) + (count > 1 ? "." + digits.Substring(1) : "") + "e" + (e < 0 ? "-" : "+") + System.Math.Abs(e).ToString(System.Globalization.CultureInfo.InvariantCulture);
        }
        return negative ? "-" + result : result;
    }
    public static string ToStringValue(object value) {
        if (value is string) return (string)value;
        if (IsUndefined(value)) return "undefined";
        if (object.ReferenceEquals(value, null)) return "null";
        if (value is bool) return (bool)value ? "true" : "false";
        if (value is int) return ((int)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
        if (value is char) return value.ToString();
        if (IsNumber(value)) return NumberToString(System.Convert.ToDouble(value));
        if (value is CLASSNAMESymbol) throw ThrowError("TypeError", "Cannot convert a Symbol value to a string");
        if (IsSourceValue(value)) return ToStringValue(ToPrimitive(value, "string"));
        return System.Convert.ToString(value, System.Globalization.CultureInfo.InvariantCulture);
    }
    internal static bool IsSourceValue(object value) {
        return value is CLASSNAMEObject || value is CLASSNAMEFunction || value is System.Collections.IList;
    }
    public static object ToPrimitive(object value, string hint) {
        if (!IsObject(value)) return value;
        if (value is CLASSNAMESymbol) return value;
        if (!IsSourceValue(value)) return System.Convert.ToString(value, System.Globalization.CultureInfo.InvariantCulture);
        var record = value as CLASSNAMEObject;
        if (hint == "default") hint = record != null && record.Slot is CLASSNAMEDate ? "string" : "number";
        foreach (string name in hint == "string" ? new[] { "toString", "valueOf" } : new[] { "valueOf", "toString" }) {
            object method = ReadProperty(value, name);
            if (!IsCallable(method)) continue;
            object result = CallFunction(method, value);
            if (!IsObject(result) || result is CLASSNAMESymbol) return result;
        }
        throw ThrowError("TypeError", "Cannot convert object to primitive value");
    }
    public static bool IsCallable(object value) { return value is CLASSNAMEFunction || value is System.Delegate; }
    public static object CallFunction(object callee, object receiver, params object[] arguments) {
        var function = callee as CLASSNAMEFunction;
        if (function != null) return function.InvokeArray(receiver, arguments ?? new object[0]);
        var callback = callee as System.Delegate;
        if (callback != null) {
            var parameters = callback.Method.GetParameters();
            if (parameters.Length == 1 && parameters[0].ParameterType == typeof(object[])) return callback.DynamicInvoke(new object[] { arguments ?? new object[0] });
            var adapted = new object[parameters.Length];
            for (int i = 0; i < adapted.Length; i++) adapted[i] = arguments != null && i < arguments.Length ? arguments[i] : (object)Undef;
            try { object result = callback.DynamicInvoke(adapted); return callback.Method.ReturnType == typeof(void) ? (object)Undef : result; }
            catch (System.Reflection.TargetInvocationException error) { System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(error.InnerException ?? error).Throw(); throw; }
        }
        throw ThrowError("TypeError", (IsNullish(callee) || !IsObject(callee) ? ToStringValue(callee) : "value") + " is not a function");
    }

    // ---- operators on values of unknown source type
    public static dynamic Add(object left, object right) {
        if (left is int && right is int) { long sum = (long)(int)left + (int)right; return sum >= int.MinValue && sum <= int.MaxValue ? (object)(int)sum : (double)sum; }
        if (left is string && right is string) return (string)left + (string)right;
        left = ToPrimitive(left, "default"); right = ToPrimitive(right, "default");
        if (left is string || right is string) return ToStringValue(left) + ToStringValue(right);
        return NormalizeNumber(PrimitiveNumber(left) + PrimitiveNumber(right));
    }
    public static dynamic Subtract(object left, object right) {
        if (left is int && right is int) { long value = (long)(int)left - (int)right; return value >= int.MinValue && value <= int.MaxValue ? (object)(int)value : (double)value; }
        return NormalizeNumber(ToNumber(left) - ToNumber(right));
    }
    public static dynamic Multiply(object left, object right) {
        if (left is int && right is int) { long value = (long)(int)left * (int)right; if (value != 0 && value >= int.MinValue && value <= int.MaxValue) return (int)value; }
        return NormalizeNumber(ToNumber(left) * ToNumber(right));
    }
    public static object NumericValue(object value) { return value is int ? value : NormalizeNumber(ToNumber(value)); }
    public static object Increment(object value, int delta) {
        if (value is int) { long next = (long)(int)value + delta; if (next >= int.MinValue && next <= int.MaxValue) return (int)next; return (double)next; }
        return NormalizeNumber(ToNumber(value) + delta);
    }
    public static dynamic Exponent(object left, object right) {
        double b = ToNumber(left), e = ToNumber(right);
        if (double.IsNaN(e) || (System.Math.Abs(b) == 1 && double.IsInfinity(e))) return double.NaN;
        return NormalizeNumber(System.Math.Pow(b, e));
    }
    public static dynamic Divide(object left, object right) { return NormalizeNumber(ToNumber(left) / ToNumber(right)); }
    public static dynamic Modulo(object left, object right) {
        double a = ToNumber(left), b = ToNumber(right);
        if (double.IsNaN(a) || double.IsNaN(b) || double.IsInfinity(a) || b == 0) return double.NaN;
        if (double.IsInfinity(b)) return NormalizeNumber(a);
        double result = a % b;
        if (result == 0 && a < 0) return System.BitConverter.Int64BitsToDouble(long.MinValue);
        return NormalizeNumber(result);
    }
    private static int Relation(object left, object right, out bool undefined) {
        undefined = false;
        left = ToPrimitive(left, "number"); right = ToPrimitive(right, "number");
        if (left is string && right is string) return string.CompareOrdinal((string)left, (string)right);
        double a = PrimitiveNumber(left), b = PrimitiveNumber(right);
        if (double.IsNaN(a) || double.IsNaN(b)) { undefined = true; return 0; }
        return a < b ? -1 : a > b ? 1 : 0;
    }
    public static bool Less(object left, object right) { bool u; int r = Relation(left, right, out u); return !u && r < 0; }
    public static bool LessOrEqual(object left, object right) { bool u; int r = Relation(left, right, out u); return !u && r <= 0; }
    public static bool Greater(object left, object right) { bool u; int r = Relation(left, right, out u); return !u && r > 0; }
    public static bool GreaterOrEqual(object left, object right) { bool u; int r = Relation(left, right, out u); return !u && r >= 0; }

    // ---- member access on values that are not CLR dynamic providers
    private static bool OwnIndex(System.Collections.IList list, int index) {
        var array = list as CLASSNAMEArray;
        return array != null ? array.HasSlot(index) : index >= 0 && index < list.Count;
    }
    private static bool HasIndex(System.Collections.IList list, int index) {
        return OwnIndex(list, index) || list is CLASSNAMEArray && ArrayPrototype.HasProperty(index);
    }
    private static object GetIndex(System.Collections.IList list, int index) {
        return list is CLASSNAMEArray || index >= 0 && index < list.Count ? list[index] : Undef;
    }
    public static dynamic Index(object receiver, object key) {
        var list = receiver as System.Collections.IList;
        if (list != null && key is int) return GetIndex(list, (int)key);
        if (IsNullish(receiver)) throw ThrowError("TypeError", "Cannot read properties of " + ToStringValue(receiver) + " (reading '" + SafeKeyText(key) + "')");
        if (IsSourceValue(receiver) || receiver is string || receiver is bool || IsNumber(receiver) || receiver is CLASSNAMESymbol) return ReadProperty(receiver, key);
        var dictionary = receiver as System.Collections.IDictionary;
        if (dictionary != null) return dictionary.Contains(key) ? dictionary[key] : (object)Undef;
        return ((dynamic)receiver)[(dynamic)key];
    }
    public static dynamic ConstructorOf(object receiver) {
        if (IsNullish(receiver) || IsSourceValue(receiver) || receiver is string || receiver is bool || IsNumber(receiver) || receiver is CLASSNAMESymbol)
            return Index(receiver, "constructor");
        return ((dynamic)receiver).constructor;
    }
    // Unlike a computed key, a CLR host's named member is not an indexer.
    // Route source values through their prototype chain while preserving the
    // same dynamic named-member lookup for non-source host objects.
    private static readonly System.Collections.Generic.Dictionary<string, System.Runtime.CompilerServices.CallSite<System.Func<System.Runtime.CompilerServices.CallSite, object, object>>> hostGetSites = new System.Collections.Generic.Dictionary<string, System.Runtime.CompilerServices.CallSite<System.Func<System.Runtime.CompilerServices.CallSite, object, object>>>();
    public static dynamic GetNamed(object receiver, string name) {
        if (IsNullish(receiver) || IsSourceValue(receiver) || receiver is string || receiver is bool || IsNumber(receiver) || receiver is CLASSNAMESymbol)
            return Index(receiver, name);
        System.Runtime.CompilerServices.CallSite<System.Func<System.Runtime.CompilerServices.CallSite, object, object>> site;
        lock (hostGetSites) {
            if (!hostGetSites.TryGetValue(name, out site)) {
                var info = new[] { Microsoft.CSharp.RuntimeBinder.CSharpArgumentInfo.Create(Microsoft.CSharp.RuntimeBinder.CSharpArgumentInfoFlags.None, null) };
                var binder = Microsoft.CSharp.RuntimeBinder.Binder.GetMember(Microsoft.CSharp.RuntimeBinder.CSharpBinderFlags.None, name, typeof(CLASSNAME), info);
                site = System.Runtime.CompilerServices.CallSite<System.Func<System.Runtime.CompilerServices.CallSite, object, object>>.Create(binder);
                hostGetSites[name] = site;
            }
        }
        return site.Target(site, receiver);
    }
    private static readonly System.Collections.Generic.Dictionary<string, System.Runtime.CompilerServices.CallSite<System.Func<System.Runtime.CompilerServices.CallSite, object, object, object>>> hostSetSites = new System.Collections.Generic.Dictionary<string, System.Runtime.CompilerServices.CallSite<System.Func<System.Runtime.CompilerServices.CallSite, object, object, object>>>();
    public static object SetNamed(object receiver, string name, object value, bool strict) {
        if (strict && (receiver is string || receiver is bool || IsNumber(receiver) || receiver is CLASSNAMESymbol))
            throw ThrowError("TypeError", "Cannot assign property '" + name + "' on a primitive");
        if (IsNullish(receiver) || IsSourceValue(receiver) || receiver is string || receiver is bool || IsNumber(receiver) || receiver is System.Collections.IDictionary || receiver is System.Collections.IList)
            return WriteProperty(receiver, name, value);
        System.Runtime.CompilerServices.CallSite<System.Func<System.Runtime.CompilerServices.CallSite, object, object, object>> site;
        lock (hostSetSites) {
            if (!hostSetSites.TryGetValue(name, out site)) {
                var arg = Microsoft.CSharp.RuntimeBinder.CSharpArgumentInfo.Create(Microsoft.CSharp.RuntimeBinder.CSharpArgumentInfoFlags.None, null);
                var binder = Microsoft.CSharp.RuntimeBinder.Binder.SetMember(Microsoft.CSharp.RuntimeBinder.CSharpBinderFlags.None, name, typeof(CLASSNAME), new[]{arg,arg});
                site = System.Runtime.CompilerServices.CallSite<System.Func<System.Runtime.CompilerServices.CallSite, object, object, object>>.Create(binder);
                hostSetSites[name] = site;
            }
        }
        return site.Target(site, receiver, value);
    }
    private static string SafeKeyText(object key) { try { return ToStringValue(key); } catch (System.Exception) { return "?"; } }
    // JS resolves a method before evaluating call arguments. CLR method groups bind when invoked.
    public readonly struct OperationMember {
        readonly object receiver, callable;
        readonly string name;
        readonly bool source;
        internal OperationMember(object receiver, string name) {
            this.receiver = receiver;
            this.name = name;
            source = IsNullish(receiver) || IsSourceValue(receiver) || receiver is string ||
                receiver is bool || IsNumber(receiver) || receiver is CLASSNAMESymbol;
            callable = source ? (object)GetNamed(receiver, name) : null;
        }
        public object Invoke(object[] arguments) {
            if (!source) return HostInvoke(receiver, name, arguments);
            return CallFunction(callable, receiver, arguments);
        }
    }
    public static OperationMember ResolveOperationMember(object receiver, string name) => new OperationMember(receiver, name);
    public static dynamic InvokeMember(object receiver, string name, object[] arguments) {
        if (IsNullish(receiver)) throw ThrowError("TypeError", "Cannot read properties of " + ToStringValue(receiver) + " (reading '" + name + "')");
        if (IsSourceValue(receiver) || receiver is string || receiver is bool || IsNumber(receiver) || receiver is CLASSNAMESymbol) return InvokeMemberValue(receiver, name, arguments);
        return HostInvoke(receiver, name, arguments);
    }
    private static readonly System.Collections.Generic.Dictionary<string, System.Runtime.CompilerServices.CallSiteBinder> hostBinders = new System.Collections.Generic.Dictionary<string, System.Runtime.CompilerServices.CallSiteBinder>();
    private static object HostInvoke(object receiver, string name, object[] arguments) {
        if (arguments.Length > 13) throw new System.NotSupportedException("Host call has too many arguments: " + name);
        string cacheKey = name + "/" + arguments.Length;
        System.Runtime.CompilerServices.CallSiteBinder binder;
        lock (hostBinders) {
            if (!hostBinders.TryGetValue(cacheKey, out binder)) {
                var info = new Microsoft.CSharp.RuntimeBinder.CSharpArgumentInfo[arguments.Length + 1];
                for (int i = 0; i < info.Length; i++) info[i] = Microsoft.CSharp.RuntimeBinder.CSharpArgumentInfo.Create(Microsoft.CSharp.RuntimeBinder.CSharpArgumentInfoFlags.None, null);
                binder = Microsoft.CSharp.RuntimeBinder.Binder.InvokeMember(Microsoft.CSharp.RuntimeBinder.CSharpBinderFlags.None, name, null, typeof(CLASSNAME), info);
                hostBinders[cacheKey] = binder;
            }
        }
        var types = new System.Type[arguments.Length + 3];
        types[0] = typeof(System.Runtime.CompilerServices.CallSite);
        for (int i = 1; i < types.Length; i++) types[i] = typeof(object);
        var site = System.Runtime.CompilerServices.CallSite.Create(System.Linq.Expressions.Expression.GetFuncType(types), binder);
        var target = (System.Delegate)site.GetType().GetField("Target").GetValue(site);
        var full = new object[arguments.Length + 2];
        full[0] = site; full[1] = receiver; System.Array.Copy(arguments, 0, full, 2, arguments.Length);
        try { return target.DynamicInvoke(full); }
        catch (System.Reflection.TargetInvocationException error) { System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(error.InnerException ?? error).Throw(); throw; }
    }
    private static System.Collections.Generic.IEnumerable<object> IteratorValues(object receiver, object method) {
        object iterator = CallFunction(RequireCallable(method), receiver);
        if (!IsObject(iterator)) throw ThrowError("TypeError", "Iterator is not an object");
        object next = RequireCallable(ReadProperty(iterator, "next"));
        while (true) {
            object step = CallFunction(next, iterator);
            if (!IsObject(step)) throw ThrowError("TypeError", "Iterator result is not an object");
            if (Truth(ReadProperty(step, "done"))) yield break;
            yield return ReadProperty(step, "value");
        }
    }
    public static System.Collections.Generic.IEnumerable<object> Iterate(object value) {
        if (value is string) {
            string text = (string)value;
            for (int i = 0; i < text.Length; i++) {
                if (char.IsHighSurrogate(text[i]) && i + 1 < text.Length && char.IsLowSurrogate(text[i + 1])) { yield return text.Substring(i, 2); i++; }
                else yield return text[i].ToString();
            }
            yield break;
        }
        var list = value as System.Collections.IList;
        if (list != null) { for (int i = 0; i < list.Count; i++) yield return list[i]; yield break; }
        var record = value as CLASSNAMEObject;
        if (record != null) {
            var map = record.Slot as CLASSNAMEMap;
            if (map != null) { foreach (object item in map.Items(record.PrimitiveTag == "Set" ? 1 : 2)) yield return item; yield break; }
            if ((record.Prototype == collectionIteratorPrototype || record.Prototype == arrayIteratorPrototype) && record.Slot is System.Collections.Generic.IEnumerator<object> cursor) {
                while (cursor.MoveNext()) yield return cursor.Current;
                yield break;
            }
            if (record.HasProperty(CollectionIteratorKey)) {
                foreach (object item in IteratorValues(record, record.ReadKey(CollectionIteratorKey))) yield return item;
                yield break;
            }
            if (record.HasProperty("length")) { int count = (int)ToInteger(record.ReadKey("length")); for (int i = 0; i < count; i++) yield return record.ReadKey(i); yield break; }
        }
        var sequence = value as System.Collections.IEnumerable;
        if (sequence != null) { foreach (object item in sequence) yield return item; yield break; }
        throw ThrowError("TypeError", "value is not iterable");
    }

    // ---- property model for arrays and primitives (records and functions keep their own store)
    internal static object PrimitivePrototype(object value) {
        if (value is CLASSNAMETypedArray typed) return typedArrayPrototypes[typed.Kind];
        if (value is System.Collections.IList) return ArrayPrototype;
        if (value is string) return StringPrototype;
        if (value is bool) return BooleanPrototype;
        if (IsNumber(value)) return NumberPrototype;
        if (value is CLASSNAMESymbol) return SymbolPrototype;
        return null;
    }
    internal static bool ArrayIndex(string name, out int index) {
        index = -1;
        if (name.Length == 0 || name.Length > 10 || name[0] < '0' || name[0] > '9') return false;
        return int.TryParse(name, System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out index) && index.ToString(System.Globalization.CultureInfo.InvariantCulture) == name;
    }
    public static object WriteProperty(object receiver, object key, object value) {
        if (receiver is CLASSNAMEObject || receiver is CLASSNAMEFunction) return PropertyStore(receiver).WriteWithReceiver(key, value, receiver);
        if (IsNullish(receiver)) throw ThrowError("TypeError", "Cannot set properties of " + ToStringValue(receiver));
        var typed = receiver as CLASSNAMETypedArray;
        var list = receiver as System.Collections.IList;
        if (list != null) {
            int index;
            if (key is int) index = (int)key; else if (!ArrayIndex(CLASSNAMEObject.Key(key), out index)) index = -1;
            if (index >= 0) {
                if (typed != null) { if (index < typed.Count) typed[index] = value; else ToNumber(value); return value; }
                if (receiver is CLASSNAMEArray frozenArray && frozenArray.Frozen) frozenArray.RequireMutable();
                while (list.Count < index) list.Add(list is CLASSNAMEArray ? CLASSNAMEArray.Hole : Undef);
                if (index == list.Count) list.Add(value); else list[index] = value;
                return value;
            }
            string name = CLASSNAMEObject.Key(key);
            if (typed != null) {
                if (TypedNumericKey(name)) { ToNumber(value); return value; }
                return typed.Properties.WriteWithReceiver(name, value, typed);
            }
            if (name == "length") {
                if (receiver is CLASSNAMEArray frozenArray && frozenArray.Frozen) frozenArray.RequireMutable();
                int length = ArrayLength(value);
                while (list.Count > length) list.RemoveAt(list.Count - 1);
                while (list.Count < length) list.Add(list is CLASSNAMEArray ? CLASSNAMEArray.Hole : Undef);
                return value;
            }
            var array = receiver as CLASSNAMEArray;
            if (array == null) throw new System.NotSupportedException("Named property on a CLR list requires a source array");
            if (array.Frozen) {
                var own = array.Extra?.Own(name);
                if (own != null && own.Accessor && IsCallable(own.Setter)) { CallFunction(own.Setter, array, value); return value; }
                array.RequireMutable();
            }
            if (array.Extra == null) array.Extra = new CLASSNAMEObject(null);
            array.Extra.DefineData(name, value, true, true, true);
            return value;
        }
        if (receiver is string || receiver is bool || IsNumber(receiver)) return value;
        var dictionary = receiver as System.Collections.IDictionary;
        if (dictionary != null) { dictionary[key] = value; return value; }
        ((dynamic)receiver)[(dynamic)key] = (dynamic)value;
        return value;
    }
    public static bool DeleteProperty(object receiver, object key) {
        if (receiver is CLASSNAMEObject || receiver is CLASSNAMEFunction) {
            var store = PropertyStore(receiver); var own = store.Own(key);
            if (own == null) return true;
            if (!own.Configurable) return false;
            store.Remove(key); return true;
        }
        var list = receiver as System.Collections.IList;
        if (list != null) {
            int index; string name = CLASSNAMEObject.Key(key);
            var array = receiver as CLASSNAMEArray;
            if (ArrayIndex(name, out index)) {
                if (index >= list.Count) return true;
                if (array != null && array.Frozen) return !array.HasSlot(index);
                if (receiver is CLASSNAMETypedArray) return false;
                list[index] = array != null ? CLASSNAMEArray.Hole : Undef;
                return true;
            }
            if (receiver is CLASSNAMETypedArray typed) return typed.Extra == null || DeleteProperty(typed.Extra, name);
            if (array != null && array.Extra != null && array.Extra.Contains(name)) {
                if (!array.Extra.Own(name).Configurable) return false;
                array.Extra.Remove(name);
            }
            return name != "length";
        }
        var dictionary = receiver as System.Collections.IDictionary;
        if (dictionary != null) { dictionary.Remove(key); return true; }
        if (IsNullish(receiver)) throw ThrowError("TypeError", "Cannot convert undefined or null to object");
        return true;
    }
    private static void DefineBuiltin(CLASSNAMEObject target, string name, int arity, System.Func<object, object[], object> body) {
        var method = Builtin(arity, body);
        method.Properties.DefineData("name", name, false, false, true);
        target.DefineHidden(name, method);
    }
    private static void DefineGetter(CLASSNAMEObject target, string name, System.Func<object, object> body) {
        target.DefineAccessor(name, Builtin(0, (receiver, args) => body(receiver)));
    }
    private static CLASSNAMEFunction DefineConstructor(string name, int arity, CLASSNAMEObject prototype, System.Func<object, object[], CLASSNAMEFunction, object> body) {
        var ctor = new CLASSNAMEFunction(arity, (receiver, args, self) => body((object)receiver, args, self), true);
        if (prototype != null) { ctor.Properties.DefineData("prototype", prototype, false, false, false); prototype.DefineHidden("constructor", ctor); }
        ctor.Properties.DefineData("name", name, false, false, true);
        if (name != null) GlobalObject.DefineData(name, ctor, true, false, true);
        return ctor;
    }
    // A constructor body receives a fresh instance from new, the derived instance from a
    // source subclass call, or undefined/global for a plain call.
    private static CLASSNAMEObject Constructed(object receiver, CLASSNAMEObject prototype) {
        var record = receiver as CLASSNAMEObject;
        return record != null && !object.ReferenceEquals(record, GlobalObject) && record.Slot == null && record.PrimitiveTag == null && record.HasPrototype(prototype) ? record : null;
    }

    private static void InstallGlobals() {
        GlobalObject = new CLASSNAMEObject();
        foreach (string alias in new[] { "globalThis", "window", "self", "global" }) GlobalObject.DefineData(alias, GlobalObject, true, false, true);
        GlobalObject.DefineData("undefined", Undef, false, false, false);
        GlobalObject.DefineData("NaN", double.NaN, false, false, false);
        GlobalObject.DefineData("Infinity", double.PositiveInfinity, false, false, false);
        GlobalObject.DefineData("Object", (object)ObjectConstructor, true, false, true);
        var function = DefineConstructor("Function", 1, null, (receiver, args, self) => {
            if (args.Length > 0 && ToStringValue(args[args.Length - 1]).Trim() == "return this") return Builtin(0, (r, a) => GlobalObject);
            throw new System.NotSupportedException("Source text is never evaluated; Function(source) has no generated body");
        });
        function.Properties.DefineData("prototype", FunctionPrototype, false, false, false);
        FunctionPrototype.Properties.DefineHidden("constructor", function);
        FunctionPrototype.Properties.DefineHidden("toString", Builtin(0, (receiver, args) => "function () { [native code] }"));
        InstallLibrary();
    }
}
'''
