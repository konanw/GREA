"""ECMAScript library objects for the generated source global environment.

CLR implementations of the language library only. Nothing here evaluates
source text or imitates an engine; documented deviations are listed in the
JavaScript recovery reference (iterator protocol, subclassing of exotic
built-ins, locale-sensitive formatting).
"""


def library():
    return ERRORS_AND_ARRAYS + STRINGS_AND_NUMBERS + JSON_AND_DATE + COLLECTIONS_AND_ASYNC + BINARY_AND_REGEXP


ERRORS_AND_ARRAYS = r'''
public static partial class CLASSNAME {
    private static void InstallLibrary() {
        InstallErrors(); InstallSymbol(); InstallArray(); InstallString(); InstallNumber(); InstallMath(); InstallJson();
        InstallDate(); InstallCollections(); InstallPromise(); InstallTimers(); InstallBinary(); InstallRegExp(); InstallMisc();
    }
    private static void InstallErrors() {
        ErrorPrototype = new CLASSNAMEObject();
        ErrorPrototype.DefineHidden("name", "Error"); ErrorPrototype.DefineHidden("message", "");
        DefineBuiltin(ErrorPrototype, "toString", 0, (receiver, args) => {
            object name = ReadProperty(receiver, "name"), message = ReadProperty(receiver, "message");
            string n = IsUndefined(name) ? "Error" : ToStringValue(name), m = IsUndefined(message) ? "" : ToStringValue(message);
            return n.Length == 0 ? m : m.Length == 0 ? n : n + ": " + m;
        });
        var error = ErrorConstructor("Error", ErrorPrototype);
        DefineBuiltin(error.Properties, "captureStackTrace", 1, (receiver, args) => Undef);
        foreach (string kind in new[] { "TypeError", "RangeError", "ReferenceError", "SyntaxError", "EvalError", "URIError" }) {
            var prototype = new CLASSNAMEObject(ErrorPrototype);
            prototype.DefineHidden("name", kind); prototype.DefineHidden("message", "");
            var ctor = ErrorConstructor(kind, prototype);
            ctor.PrototypeParent = error; ctor.PrototypeWasSet = true;
        }
    }
    private static CLASSNAMEFunction ErrorConstructor(string kind, CLASSNAMEObject prototype) {
        return DefineConstructor(kind, 1, prototype, (receiver, args, self) => {
            var target = receiver as CLASSNAMEObject;
            if (target == null || object.ReferenceEquals(target, GlobalObject) || !target.HasPrototype(ErrorPrototype)) target = new CLASSNAMEObject(prototype);
            if (!IsUndefined(Argument(args, 0))) target.DefineHidden("message", ToStringValue(args[0]));
            object name = ReadProperty(target, "name");
            target.DefineHidden("stack", (IsUndefined(name) ? kind : ToStringValue(name)) + ": " + ToStringValue(ReadProperty(target, "message")) + "\n" + System.Environment.StackTrace);
            return target;
        });
    }
    private static readonly System.Collections.Generic.Dictionary<string, CLASSNAMESymbol> symbolRegistry = new System.Collections.Generic.Dictionary<string, CLASSNAMESymbol>();
    private static void InstallSymbol() {
        SymbolPrototype = new CLASSNAMEObject();
        var symbol = DefineConstructor("Symbol", 0, SymbolPrototype, (receiver, args, self) => new CLASSNAMESymbol(IsUndefined(Argument(args, 0)) ? "" : ToStringValue(args[0])));
        foreach (string name in new[] { "iterator", "asyncIterator", "hasInstance", "toStringTag", "toPrimitive", "species", "unscopables" })
            symbol.Properties.DefineData(name, new CLASSNAMESymbol("Symbol." + name), false, false, false);
        DefineBuiltin(symbol.Properties, "for", 1, (receiver, args) => {
            string key = ToStringValue(Argument(args, 0));
            lock (symbolRegistry) { CLASSNAMESymbol found; if (!symbolRegistry.TryGetValue(key, out found)) symbolRegistry[key] = found = new CLASSNAMESymbol(key); return found; }
        });
        DefineBuiltin(SymbolPrototype, "toString", 0, (receiver, args) => receiver.ToString());
        DefineGetter(SymbolPrototype, "description", receiver => receiver is CLASSNAMESymbol ? ((CLASSNAMESymbol)receiver).Description : (object)Undef);
    }

    // ---- arrays
    private static System.Collections.IList RequireList(object receiver) {
        var list = receiver as System.Collections.IList;
        if (list == null) throw ThrowError("TypeError", "Array method called on a value that is not a source array");
        return list;
    }
    // Read-only algorithms also accept array-likes such as an arguments object or a string.
    private static System.Collections.IList ListView(object receiver) {
        var list = receiver as System.Collections.IList;
        if (list != null) return list;
        var result = new CLASSNAMEArray();
        if (receiver is string) { foreach (char c in (string)receiver) result.Add(c.ToString()); return result; }
        if (IsNullish(receiver)) throw ThrowError("TypeError", "Array method called on null or undefined");
        int length = IterationLength(receiver);
        for (int i = 0; i < length; i++) result.Add(HasProperty(receiver, i) ? ReadProperty(receiver, i) : CLASSNAMEArray.Hole);
        return result;
    }
    private static object RequireCallable(object value) {
        if (!IsCallable(value)) throw ThrowError("TypeError", ToStringValue(IsObject(value) ? "value" : value) + " is not a function");
        return value;
    }
    private static int ArrayLength(object value) {
        double length = ToNumber(value);
        if (length < 0 || length != System.Math.Floor(length) || length > 100000000) throw ThrowError("RangeError", "Invalid array length");
        return (int)length;
    }
    private static CLASSNAMEArray SizedArray(int length) {
        var result = new CLASSNAMEArray(length);
        for (int i = 0; i < length; i++) result.Add(CLASSNAMEArray.Hole);
        return result;
    }
    private static int IterationLength(object receiver) {
        double length = ToInteger((object)Length(receiver));
        return (int)System.Math.Min(int.MaxValue, System.Math.Max(0, length));
    }
    private static System.Collections.Generic.IEnumerable<int> PresentIndices(object receiver, int length, bool reverse = false) {
        var list = receiver as System.Collections.IList;
        for (int k = 0; k < length; k++) {
            int index = reverse ? length - 1 - k : k;
            if (list != null ? HasIndex(list, index) : HasProperty(receiver, index)) yield return index;
        }
    }
    private static object SlotOrHole(System.Collections.IList list, int index) {
        return HasIndex(list, index) ? list[index] : CLASSNAMEArray.Hole;
    }
    private static void AppendSlots(CLASSNAMEArray result, System.Collections.IList list, int start, int end) {
        for (int i = start; i < end; i++) result.Add(SlotOrHole(list, i));
    }
    private static CLASSNAMEArray SliceList(System.Collections.IList list, int start, int end) {
        var result = new CLASSNAMEArray(System.Math.Max(0, end - start));
        AppendSlots(result, list, start, end);
        return result;
    }
    private static void Flatten(System.Collections.IList source, CLASSNAMEArray target, double depth) {
        foreach (int index in PresentIndices(source, source.Count)) {
            object item = source[index];
            var nested = item as System.Collections.IList;
            if (nested != null && depth >= 1) Flatten(nested, target, depth - 1); else target.Add(item);
        }
    }
    private static int SortCompare(object left, object right, object comparer, bool numeric) {
        bool lu = IsUndefined(left), ru = IsUndefined(right);
        if (lu || ru) return lu && ru ? 0 : lu ? 1 : -1;
        if (!IsUndefined(comparer)) { double order = ToNumber(CallFunction(comparer, Undef, left, right)); return order < 0 ? -1 : order > 0 ? 1 : 0; }
        if (!numeric) return string.CompareOrdinal(ToStringValue(left), ToStringValue(right));
        double a = System.Convert.ToDouble(left), b = System.Convert.ToDouble(right);
        if (double.IsNaN(a)) return double.IsNaN(b) ? 0 : 1;
        if (double.IsNaN(b)) return -1;
        if (a == 0 && b == 0) return System.BitConverter.DoubleToInt64Bits(a).CompareTo(System.BitConverter.DoubleToInt64Bits(b));
        return a.CompareTo(b);
    }
    private static object StableSort(object receiver, object comparer, bool numeric = false) {
        if (!IsUndefined(comparer)) RequireCallable(comparer);
        if (IsNullish(receiver)) throw ThrowError("TypeError", "Cannot sort null or undefined");
        object target = BoxObject(receiver);
        int length = IterationLength(target);
        if (length == 0) return target;
        var present = new System.Collections.Generic.List<object>();
        foreach (int index in PresentIndices(target, length)) present.Add(ReadProperty(target, index));
        var items = present.ToArray();
        var buffer = new object[items.Length];
        MergeSort(items, buffer, 0, items.Length, comparer, numeric);
        for (int i = 0; i < items.Length; i++) WriteProperty(target, i, items[i]);
        for (int i = items.Length; i < length; i++)
            if (!DeleteProperty(target, i)) throw ThrowError("TypeError", "Cannot delete a sorted index");
        return target;
    }
    private static void MergeSort(object[] items, object[] buffer, int start, int end, object comparer, bool numeric) {
        if (end - start < 2) return;
        int middle = (start + end) / 2;
        MergeSort(items, buffer, start, middle, comparer, numeric); MergeSort(items, buffer, middle, end, comparer, numeric);
        int a = start, b = middle, k = start;
        while (a < middle && b < end) buffer[k++] = SortCompare(items[b], items[a], comparer, numeric) < 0 ? items[b++] : items[a++];
        while (a < middle) buffer[k++] = items[a++];
        while (b < end) buffer[k++] = items[b++];
        System.Array.Copy(buffer, start, items, start, end - start);
    }
    private static string JoinList(System.Collections.IList list, string separator) {
        var text = new System.Text.StringBuilder();
        for (int i = 0; i < list.Count; i++) { if (i > 0) text.Append(separator); if (!IsNullish(list[i])) text.Append(ToStringValue(list[i])); }
        return text.ToString();
    }
    private static void InstallArray() {
        CollectionIteratorKey = CLASSNAMEObject.Key(ReadProperty(GlobalValue("Symbol"), "iterator"));
        arrayIteratorPrototype = IteratorPrototype();
        ArrayPrototype = new CLASSNAMEObject();
        var array = DefineConstructor("Array", 1, ArrayPrototype, (receiver, args, self) => {
            if (args.Length == 1 && IsNumber(args[0])) {
                return SizedArray(ArrayLength(args[0]));
            }
            return new CLASSNAMEArray(args);
        });
        DefineBuiltin(array.Properties, "isArray", 1, (receiver, args) => Argument(args, 0) is System.Collections.IList && !(Argument(args, 0) is CLASSNAMETypedArray));
        DefineBuiltin(array.Properties, "of", 0, (receiver, args) => new CLASSNAMEArray(args));
        DefineBuiltin(array.Properties, "from", 1, (receiver, args) => {
            var result = new CLASSNAMEArray(); object source = Argument(args, 0), map = Argument(args, 1); int index = 0;
            foreach (object item in Iterate(source)) { result.Add(IsUndefined(map) ? item : CallFunction(map, Argument(args, 2), item, index)); index++; }
            return result;
        });
        var p = ArrayPrototype;
        DefineBuiltin(p, "toLocaleString", 0, (receiver, args) => {
            int length = IterationLength(receiver);
            var result = new System.Text.StringBuilder();
            for (int i = 0; i < length; i++) {
                if (i > 0) result.Append(',');
                object item = Index(receiver, i);
                if (!IsNullish(item)) result.Append(ToStringValue((object)InvokeMember(item, "toLocaleString", args)));
            }
            return result.ToString();
        });
        DefineBuiltin(p, "push", 1, (receiver, args) => { var list = RequireList(receiver); if(receiver is CLASSNAMEArray a)a.RequireMutable(); foreach (object item in args) list.Add(item); return list.Count; });
        DefineBuiltin(p, "pop", 0, (receiver, args) => { var list = RequireList(receiver); if(receiver is CLASSNAMEArray a)a.RequireMutable(); if (list.Count == 0) return Undef; object last = list[list.Count - 1]; list.RemoveAt(list.Count - 1); return last; });
        DefineBuiltin(p, "shift", 0, (receiver, args) => { var list = RequireList(receiver); if(receiver is CLASSNAMEArray a)a.RequireMutable(); if (list.Count == 0) return Undef; object first = list[0]; list.RemoveAt(0); return first; });
        DefineBuiltin(p, "unshift", 1, (receiver, args) => { var list = RequireList(receiver); if(receiver is CLASSNAMEArray a)a.RequireMutable(); for (int i = 0; i < args.Length; i++) list.Insert(i, args[i]); return list.Count; });
        DefineBuiltin(p, "slice", 2, (receiver, args) => { var list = ListView(receiver); int start = ClampIndex(Argument(args, 0), list.Count, 0), end = ClampIndex(Argument(args, 1), list.Count, list.Count); return SliceList(list, start, System.Math.Max(start, end)); });
        DefineBuiltin(p, "splice", 2, (receiver, args) => {
            var list = RequireList(receiver); int start = ClampIndex(Argument(args, 0), list.Count, 0);
            if(receiver is CLASSNAMEArray a)a.RequireMutable();
            int count = args.Length == 0 ? 0 : args.Length == 1 ? list.Count - start : (int)System.Math.Max(0, System.Math.Min(ToInteger(args[1]), list.Count - start));
            var removed = SliceList(list, start, start + count);
            for (int i = 0; i < count; i++) list.RemoveAt(start);
            for (int i = 2; i < args.Length; i++) list.Insert(start + i - 2, args[i]);
            return removed;
        });
        DefineBuiltin(p, "concat", 1, (receiver, args) => {
            var list = ListView(receiver);
            var result = SliceList(list, 0, list.Count);
            foreach (object item in args) {
                var nested = item as System.Collections.IList;
                if (nested != null) AppendSlots(result, nested, 0, nested.Count); else result.Add(item);
            }
            return result;
        });
        DefineBuiltin(p, "join", 1, (receiver, args) => JoinList(ListView(receiver), IsUndefined(Argument(args, 0)) ? "," : ToStringValue(args[0])));
        DefineBuiltin(p, "toString", 0, (receiver, args) => JoinList(ListView(receiver), ","));
        DefineBuiltin(p, "reverse", 0, (receiver, args) => {
            var list = RequireList(receiver);
            for (int i = 0, j = list.Count - 1; i < j; i++, j--) {
                object first = SlotOrHole(list, i); list[i] = SlotOrHole(list, j); list[j] = first;
            }
            return receiver;
        });
        DefineBuiltin(p, "indexOf", 1, (receiver, args) => { var list = ListView(receiver); for (int i = ClampIndex(Argument(args, 1), list.Count, 0); i < list.Count; i++) if (HasIndex(list, i) && StrictEqual(list[i], Argument(args, 0))) return i; return -1; });
        DefineBuiltin(p, "lastIndexOf", 1, (receiver, args) => { var list = ListView(receiver); int from = args.Length > 1 ? (int)System.Math.Min(ToInteger(args[1]) < 0 ? list.Count + ToInteger(args[1]) : ToInteger(args[1]), list.Count - 1) : list.Count - 1; for (int i = from; i >= 0; i--) if (HasIndex(list, i) && StrictEqual(list[i], Argument(args, 0))) return i; return -1; });
        DefineBuiltin(p, "includes", 1, (receiver, args) => { var list = ListView(receiver); for (int i = ClampIndex(Argument(args, 1), list.Count, 0); i < list.Count; i++) { object item = list[i]; if (StrictEqual(item, Argument(args, 0)) || IsNumber(item) && IsNumber(Argument(args, 0)) && double.IsNaN(System.Convert.ToDouble(item)) && double.IsNaN(System.Convert.ToDouble(args[0]))) return true; } return false; });
        DefineBuiltin(p, "forEach", 1, (receiver, args) => {
            int length = IterationLength(receiver); object fn = RequireCallable(Argument(args, 0));
            foreach (int i in PresentIndices(receiver, length)) CallFunction(fn, Argument(args, 1), (object)Index(receiver, i), i, receiver);
            return Undef;
        });
        DefineBuiltin(p, "map", 1, (receiver, args) => {
            int length = IterationLength(receiver); object fn = RequireCallable(Argument(args, 0));
            var result = SizedArray(length);
            foreach (int i in PresentIndices(receiver, length)) result[i] = CallFunction(fn, Argument(args, 1), (object)Index(receiver, i), i, receiver);
            return result;
        });
        DefineBuiltin(p, "filter", 1, (receiver, args) => {
            int length = IterationLength(receiver); object fn = RequireCallable(Argument(args, 0));
            var result = new CLASSNAMEArray();
            foreach (int i in PresentIndices(receiver, length)) {
                object item = Index(receiver, i);
                if (Truth(CallFunction(fn, Argument(args, 1), item, i, receiver))) result.Add(item);
            }
            return result;
        });
        foreach (string name in new[] { "some", "every" }) {
            bool some = name == "some";
            DefineBuiltin(p, name, 1, (receiver, args) => {
                int length = IterationLength(receiver); object fn = RequireCallable(Argument(args, 0));
                foreach (int i in PresentIndices(receiver, length))
                    if (Truth(CallFunction(fn, Argument(args, 1), (object)Index(receiver, i), i, receiver)) == some) return some;
                return !some;
            });
        }
        foreach (string name in new[] { "find", "findIndex", "findLast", "findLastIndex" }) {
            bool last = name.StartsWith("findLast", System.StringComparison.Ordinal), index = name.EndsWith("Index", System.StringComparison.Ordinal);
            DefineBuiltin(p, name, 1, (receiver, args) => {
                int length = IterationLength(receiver); object fn = RequireCallable(Argument(args, 0));
                for (int k = 0; k < length; k++) {
                    int i = last ? length - 1 - k : k;
                    object item = Index(receiver, i);
                    if (Truth(CallFunction(fn, Argument(args, 1), item, i, receiver))) return index ? (object)i : item;
                }
                return index ? -1 : (object)Undef;
            });
        }
        foreach (string name in new[] { "reduce", "reduceRight" }) {
            bool right = name == "reduceRight";
            DefineBuiltin(p, name, 1, (receiver, args) => {
                int length = IterationLength(receiver); object fn = RequireCallable(Argument(args, 0));
                bool initialized = args.Length > 1;
                object value = Argument(args, 1);
                foreach (int i in PresentIndices(receiver, length, right)) {
                    object item = Index(receiver, i);
                    value = initialized ? CallFunction(fn, Undef, value, item, i, receiver) : item;
                    initialized = true;
                }
                if (!initialized) throw ThrowError("TypeError", "Reduce of empty array with no initial value");
                return value;
            });
        }
        DefineBuiltin(p, "fill", 1, (receiver, args) => { var list = RequireList(receiver); int start = ClampIndex(Argument(args, 1), list.Count, 0), end = ClampIndex(Argument(args, 2), list.Count, list.Count); for (int i = start; i < end; i++) list[i] = Argument(args, 0); return receiver; });
        DefineBuiltin(p, "sort", 1, (receiver, args) => StableSort(receiver, Argument(args, 0)));
        foreach (string name in new[] { "keys", "values", "entries" }) {
            string mode = name;
            DefineBuiltin(p, mode, 0, (receiver, args) => new CLASSNAMEObject(arrayIteratorPrototype) {
                Slot = ArrayItems(receiver, mode).GetEnumerator() });
        }
        p.DefineHidden(CollectionIteratorKey, p.ReadKey("values"));
        DefineBuiltin(p, "flat", 0, (receiver, args) => { var result = new CLASSNAMEArray(); Flatten(ListView(receiver), result, IsUndefined(Argument(args, 0)) ? 1 : ToInteger(args[0])); return result; });
        DefineBuiltin(p, "flatMap", 1, (receiver, args) => {
            int length = IterationLength(receiver); object fn = RequireCallable(Argument(args, 0));
            var result = new CLASSNAMEArray();
            foreach (int i in PresentIndices(receiver, length)) {
                object item = CallFunction(fn, Argument(args, 1), (object)Index(receiver, i), i, receiver);
                var nested = item as System.Collections.IList;
                if (nested != null) Flatten(nested, result, 0); else result.Add(item);
            }
            return result;
        });
        DefineBuiltin(p, "at", 1, (receiver, args) => { var list = ListView(receiver); double i = ToInteger(Argument(args, 0)); if (i < 0) i += list.Count; return i >= 0 && i < list.Count ? list[(int)i] : (object)Undef; });
    }
}
'''

STRINGS_AND_NUMBERS = r'''
public static partial class CLASSNAME {
    private static string ThisString(object receiver) {
        if (IsNullish(receiver)) throw ThrowError("TypeError", "String method called on null or undefined");
        var box = receiver as CLASSNAMEObject;
        if (box != null && box.Slot is string) return (string)box.Slot;
        return ToStringValue(receiver);
    }
    private static double ThisNumber(object receiver) {
        if (IsNumber(receiver)) return System.Convert.ToDouble(receiver);
        var box = receiver as CLASSNAMEObject;
        if (box != null && box.Slot != null && IsNumber(box.Slot)) return System.Convert.ToDouble(box.Slot);
        throw ThrowError("TypeError", "Number method called on an incompatible receiver");
    }
    private static string Pad(string text, object lengthValue, object fill, bool start) {
        int length = (int)ToInteger(lengthValue); string filler = IsUndefined(fill) ? " " : ToStringValue(fill);
        if (length <= text.Length || filler.Length == 0) return text;
        var padding = new System.Text.StringBuilder();
        while (padding.Length < length - text.Length) padding.Append(filler);
        string cut = padding.ToString(0, length - text.Length);
        return start ? cut + text : text + cut;
    }
    private static bool IsLineSpace(char c) { return IsSourceSpace(c); }
    private static string TrimSource(string text, bool start, bool end) {
        int a = 0, b = text.Length;
        if (start) while (a < b && IsLineSpace(text[a])) a++;
        if (end) while (b > a && IsLineSpace(text[b - 1])) b--;
        return text.Substring(a, b - a);
    }
    private static void InstallString() {
        StringPrototype = new CLASSNAMEObject();
        var ctor = DefineConstructor("String", 1, StringPrototype, (receiver, args, self) => {
            string text = args.Length == 0 ? "" : args[0] is CLASSNAMESymbol ? args[0].ToString() : ToStringValue(args[0]);
            var box = Constructed(receiver, StringPrototype);
            if (box == null) return text;
            box.Slot = text; box.PrimitiveTag = "String"; box.DefineData("length", text.Length, false, false, false); return box;
        });
        DefineBuiltin(ctor.Properties, "fromCharCode", 1, (receiver, args) => { var text = new System.Text.StringBuilder(); foreach (object code in args) text.Append((char)(ushort)UInt32(ToNumber(code))); return text.ToString(); });
        DefineBuiltin(ctor.Properties, "fromCodePoint", 1, (receiver, args) => { var text = new System.Text.StringBuilder(); foreach (object code in args) text.Append(char.ConvertFromUtf32((int)ToInteger(code))); return text.ToString(); });
        var p = StringPrototype;
        DefineBuiltin(p, "sub", 0, (receiver, args) => {
            if (IsNullish(receiver)) throw ThrowError("TypeError", "String.prototype.sub requires a receiver");
            return "<sub>" + ToStringValue(receiver) + "</sub>";
        });
        DefineBuiltin(p, "toString", 0, (receiver, args) => ThisString(receiver));
        DefineBuiltin(p, "valueOf", 0, (receiver, args) => ThisString(receiver));
        DefineBuiltin(p, "charAt", 1, (receiver, args) => { string s = ThisString(receiver); double i = ToInteger(Argument(args, 0)); return i >= 0 && i < s.Length ? s[(int)i].ToString() : ""; });
        DefineBuiltin(p, "at", 1, (receiver, args) => { string s = ThisString(receiver); double i = ToInteger(Argument(args, 0)); if (i < 0) i += s.Length; return i >= 0 && i < s.Length ? s[(int)i].ToString() : (object)Undef; });
        DefineBuiltin(p, "charCodeAt", 1, (receiver, args) => { string s = ThisString(receiver); double i = ToInteger(Argument(args, 0)); return i >= 0 && i < s.Length ? (object)(int)s[(int)i] : double.NaN; });
        DefineBuiltin(p, "codePointAt", 1, (receiver, args) => { string s = ThisString(receiver); double i = ToInteger(Argument(args, 0)); if (i < 0 || i >= s.Length) return Undef; int k = (int)i; return char.IsHighSurrogate(s[k]) && k + 1 < s.Length && char.IsLowSurrogate(s[k + 1]) ? char.ConvertToUtf32(s[k], s[k + 1]) : (int)s[k]; });
        DefineBuiltin(p, "indexOf", 1, (receiver, args) => { string s = ThisString(receiver); string find = ToStringValue(Argument(args, 0)); int from = (int)System.Math.Min(System.Math.Max(ToInteger(Argument(args, 1)), 0), s.Length); return s.IndexOf(find, from, System.StringComparison.Ordinal); });
        DefineBuiltin(p, "lastIndexOf", 1, (receiver, args) => { string s = ThisString(receiver); string find = ToStringValue(Argument(args, 0)); double position = ToNumber(Argument(args, 1)); int from = double.IsNaN(position) ? s.Length : (int)System.Math.Min(System.Math.Max(position, 0), s.Length); for (int i = System.Math.Min(from, s.Length - find.Length); i >= 0; i--) if (string.CompareOrdinal(s, i, find, 0, find.Length) == 0) return i; return -1; });
        DefineBuiltin(p, "includes", 1, (receiver, args) => ThisString(receiver).IndexOf(ToStringValue(Argument(args, 0)), (int)System.Math.Min(System.Math.Max(ToInteger(Argument(args, 1)), 0), ThisString(receiver).Length), System.StringComparison.Ordinal) >= 0);
        DefineBuiltin(p, "startsWith", 1, (receiver, args) => { string s = ThisString(receiver), find = ToStringValue(Argument(args, 0)); int from = (int)System.Math.Min(System.Math.Max(ToInteger(Argument(args, 1)), 0), s.Length); return from + find.Length <= s.Length && string.CompareOrdinal(s, from, find, 0, find.Length) == 0; });
        DefineBuiltin(p, "endsWith", 1, (receiver, args) => { string s = ThisString(receiver), find = ToStringValue(Argument(args, 0)); int end = IsUndefined(Argument(args, 1)) ? s.Length : (int)System.Math.Min(System.Math.Max(ToInteger(args[1]), 0), s.Length); return end - find.Length >= 0 && string.CompareOrdinal(s, end - find.Length, find, 0, find.Length) == 0; });
        DefineBuiltin(p, "slice", 2, (receiver, args) => { string s = ThisString(receiver); int start = ClampIndex(Argument(args, 0), s.Length, 0), end = ClampIndex(Argument(args, 1), s.Length, s.Length); return end > start ? s.Substring(start, end - start) : ""; });
        DefineBuiltin(p, "substring", 2, (receiver, args) => { string s = ThisString(receiver); int a = (int)System.Math.Min(System.Math.Max(ToInteger(Argument(args, 0)), 0), s.Length), b = IsUndefined(Argument(args, 1)) ? s.Length : (int)System.Math.Min(System.Math.Max(ToInteger(args[1]), 0), s.Length); return s.Substring(System.Math.Min(a, b), System.Math.Abs(a - b)); });
        DefineBuiltin(p, "substr", 2, (receiver, args) => { string s = ThisString(receiver); int start = ClampIndex(Argument(args, 0), s.Length, 0); int length = IsUndefined(Argument(args, 1)) ? s.Length - start : (int)System.Math.Min(System.Math.Max(ToInteger(args[1]), 0), s.Length - start); return s.Substring(start, length); });
        DefineBuiltin(p, "toLowerCase", 0, (receiver, args) => ThisString(receiver).ToLowerInvariant());
        DefineBuiltin(p, "toUpperCase", 0, (receiver, args) => ThisString(receiver).ToUpperInvariant());
        DefineBuiltin(p, "toLocaleLowerCase", 0, (receiver, args) => ThisString(receiver).ToLowerInvariant());
        DefineBuiltin(p, "toLocaleUpperCase", 0, (receiver, args) => ThisString(receiver).ToUpperInvariant());
        DefineBuiltin(p, "trim", 0, (receiver, args) => TrimSource(ThisString(receiver), true, true));
        foreach (string name in new[] { "trimStart", "trimLeft" }) DefineBuiltin(p, name, 0, (receiver, args) => TrimSource(ThisString(receiver), true, false));
        foreach (string name in new[] { "trimEnd", "trimRight" }) DefineBuiltin(p, name, 0, (receiver, args) => TrimSource(ThisString(receiver), false, true));
        DefineBuiltin(p, "padStart", 2, (receiver, args) => Pad(ThisString(receiver), Argument(args, 0), Argument(args, 1), true));
        DefineBuiltin(p, "padEnd", 2, (receiver, args) => Pad(ThisString(receiver), Argument(args, 0), Argument(args, 1), false));
        DefineBuiltin(p, "repeat", 1, (receiver, args) => { double count = ToInteger(Argument(args, 0)); if (count < 0 || double.IsInfinity(count)) throw ThrowError("RangeError", "Invalid count value"); var text = new System.Text.StringBuilder(); string s = ThisString(receiver); for (int i = 0; i < (int)count; i++) text.Append(s); return text.ToString(); });
        DefineBuiltin(p, "concat", 1, (receiver, args) => { var text = new System.Text.StringBuilder(ThisString(receiver)); foreach (object item in args) text.Append(ToStringValue(item)); return text.ToString(); });
        DefineBuiltin(p, "localeCompare", 1, (receiver, args) => { int order = string.Compare(ThisString(receiver), ToStringValue(Argument(args, 0)), System.StringComparison.InvariantCulture); return order < 0 ? -1 : order > 0 ? 1 : 0; });
        DefineBuiltin(p, "normalize", 0, (receiver, args) => { string form = IsUndefined(Argument(args, 0)) ? "NFC" : ToStringValue(args[0]); return ThisString(receiver).Normalize(form == "NFD" ? System.Text.NormalizationForm.FormD : form == "NFKC" ? System.Text.NormalizationForm.FormKC : form == "NFKD" ? System.Text.NormalizationForm.FormKD : System.Text.NormalizationForm.FormC); });
        DefineBuiltin(p, "split", 2, (receiver, args) => {
            string s = ThisString(receiver); object separator = Argument(args, 0); var result = new CLASSNAMEArray();
            double limit = IsUndefined(Argument(args, 1)) ? 4294967295.0 : UInt32(ToNumber(args[1]));
            if (limit == 0) return result;
            if (IsUndefined(separator)) { result.Add(s); return result; }
            var pattern = RegExpOf(separator);
            if (pattern != null) { if (s.Length == 0) { if (!pattern.Regex.IsMatch(s)) result.Add(s); return result; } foreach (string part in pattern.Regex.Split(s)) { if (result.Count >= limit) break; result.Add(part); } return result; }
            string sep = ToStringValue(separator);
            if (sep.Length == 0) { foreach (char c in s) { if (result.Count >= limit) break; result.Add(c.ToString()); } return result; }
            int from = 0;
            while (result.Count < limit) { int at = s.IndexOf(sep, from, System.StringComparison.Ordinal); if (at < 0) { result.Add(s.Substring(from)); break; } result.Add(s.Substring(from, at - from)); from = at + sep.Length; }
            return result;
        });
        DefineBuiltin(p, "replace", 2, (receiver, args) => ReplaceText(ThisString(receiver), Argument(args, 0), Argument(args, 1), false));
        DefineBuiltin(p, "replaceAll", 2, (receiver, args) => ReplaceText(ThisString(receiver), Argument(args, 0), Argument(args, 1), true));
        DefineBuiltin(p, "match", 1, (receiver, args) => {
            string s = ThisString(receiver); var pattern = RegExpOf(Argument(args, 0)) ?? NewRegExp(IsUndefined(Argument(args, 0)) ? "(?:)" : ToStringValue(args[0]), "");
            if (!pattern.Global) return RegExpExec(pattern, null, s);
            var result = new CLASSNAMEArray(); foreach (System.Text.RegularExpressions.Match m in pattern.Regex.Matches(s)) result.Add(m.Value);
            return result.Count == 0 ? null : result;
        });
        DefineBuiltin(p, "matchAll", 1, (receiver, args) => { string s = ThisString(receiver); var pattern = RegExpOf(Argument(args, 0)) ?? NewRegExp(ToStringValue(Argument(args, 0)), "g"); var result = new CLASSNAMEArray(); foreach (System.Text.RegularExpressions.Match m in pattern.Regex.Matches(s)) result.Add(MatchResult(m, s)); return result; });
        DefineBuiltin(p, "search", 1, (receiver, args) => { string s = ThisString(receiver); var pattern = RegExpOf(Argument(args, 0)) ?? NewRegExp(ToStringValue(Argument(args, 0)), ""); var m = pattern.Regex.Match(s); return m.Success ? m.Index : -1; });
    }
    private static string RadixString(double value, int radix) {
        if (double.IsNaN(value)) return "NaN";
        if (double.IsInfinity(value)) return value > 0 ? "Infinity" : "-Infinity";
        bool negative = value < 0; value = System.Math.Abs(value);
        double whole = System.Math.Floor(value), fraction = value - whole;
        const string digits = "0123456789abcdefghijklmnopqrstuvwxyz";
        var text = new System.Text.StringBuilder();
        if (whole == 0) text.Append('0');
        while (whole > 0) { double q = System.Math.Floor(whole / radix); text.Insert(0, digits[(int)(whole - q * radix)]); whole = q; }
        if (fraction > 0) { text.Append('.'); for (int i = 0; i < 52 && fraction > 0; i++) { fraction *= radix; int d = (int)System.Math.Floor(fraction); text.Append(digits[d]); fraction -= d; } }
        return (negative ? "-" : "") + text;
    }
    private static string ExponentText(double value, string format) {
        string text = value.ToString(format, System.Globalization.CultureInfo.InvariantCulture);
        int marker = text.IndexOf('e'); if (marker < 0) return text;
        int exponent = int.Parse(text.Substring(marker + 1), System.Globalization.CultureInfo.InvariantCulture);
        return text.Substring(0, marker) + "e" + (exponent < 0 ? "-" : "+") + System.Math.Abs(exponent).ToString(System.Globalization.CultureInfo.InvariantCulture);
    }
    public static dynamic ParseInt(object input, object radixValue) {
        string text = TrimSource(ToStringValue(input), true, false); int radix = (int)ToInteger(radixValue), i = 0; bool negative = false;
        if (i < text.Length && (text[i] == '+' || text[i] == '-')) { negative = text[i] == '-'; i++; }
        if ((radix == 0 || radix == 16) && i + 1 < text.Length && text[i] == '0' && (text[i + 1] == 'x' || text[i + 1] == 'X')) { radix = 16; i += 2; }
        if (radix == 0) radix = 10;
        if (radix < 2 || radix > 36) return double.NaN;
        double result = 0; int start = i;
        for (; i < text.Length; i++) {
            char c = text[i]; int digit = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'z' ? c - 'a' + 10 : c >= 'A' && c <= 'Z' ? c - 'A' + 10 : 99;
            if (digit >= radix) break; result = result * radix + digit;
        }
        if (i == start) return double.NaN;
        return NormalizeNumber(negative ? -result : result);
    }
    public static dynamic ParseFloat(object input) {
        string text = TrimSource(ToStringValue(input), true, false);
        var match = System.Text.RegularExpressions.Regex.Match(text, @"\A[+-]?(?:Infinity|(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?)");
        if (!match.Success) return double.NaN;
        if (match.Value.EndsWith("Infinity", System.StringComparison.Ordinal)) return match.Value[0] == '-' ? double.NegativeInfinity : double.PositiveInfinity;
        return NormalizeNumber(double.Parse(match.Value, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture));
    }
    private static void InstallNumber() {
        NumberPrototype = new CLASSNAMEObject(); BooleanPrototype = new CLASSNAMEObject();
        var number = DefineConstructor("Number", 1, NumberPrototype, (receiver, args, self) => {
            object value = NormalizeNumber(args.Length == 0 ? 0 : ToNumber(args[0]));
            var box = Constructed(receiver, NumberPrototype); if (box == null) return value;
            box.Slot = value; box.PrimitiveTag = "Number"; return box;
        });
        var constants = new System.Collections.Generic.Dictionary<string, double> { { "MAX_SAFE_INTEGER", 9007199254740991.0 }, { "MIN_SAFE_INTEGER", -9007199254740991.0 }, { "MAX_VALUE", double.MaxValue }, { "MIN_VALUE", 5e-324 }, { "EPSILON", 2.220446049250313e-16 }, { "POSITIVE_INFINITY", double.PositiveInfinity }, { "NEGATIVE_INFINITY", double.NegativeInfinity }, { "NaN", double.NaN } };
        foreach (var constant in constants) number.Properties.DefineData(constant.Key, constant.Value, false, false, false);
        DefineBuiltin(number.Properties, "isNaN", 1, (receiver, args) => IsNumber(Argument(args, 0)) && double.IsNaN(System.Convert.ToDouble(args[0])));
        DefineBuiltin(number.Properties, "isFinite", 1, (receiver, args) => IsNumber(Argument(args, 0)) && !double.IsNaN(System.Convert.ToDouble(args[0])) && !double.IsInfinity(System.Convert.ToDouble(args[0])));
        DefineBuiltin(number.Properties, "isInteger", 1, (receiver, args) => { if (!IsNumber(Argument(args, 0))) return false; double v = System.Convert.ToDouble(args[0]); return !double.IsInfinity(v) && v == System.Math.Floor(v); });
        DefineBuiltin(number.Properties, "isSafeInteger", 1, (receiver, args) => { if (!IsNumber(Argument(args, 0))) return false; double v = System.Convert.ToDouble(args[0]); return v == System.Math.Floor(v) && System.Math.Abs(v) <= 9007199254740991.0; });
        var parseInt = Builtin(2, (receiver, args) => ParseInt(Argument(args, 0), Argument(args, 1)));
        var parseFloat = Builtin(1, (receiver, args) => ParseFloat(Argument(args, 0)));
        number.Properties.DefineHidden("parseInt", parseInt); number.Properties.DefineHidden("parseFloat", parseFloat);
        GlobalObject.DefineHidden("parseInt", parseInt); GlobalObject.DefineHidden("parseFloat", parseFloat);
        DefineBuiltin(GlobalObject, "isNaN", 1, (receiver, args) => double.IsNaN(ToNumber(Argument(args, 0))));
        DefineBuiltin(GlobalObject, "isFinite", 1, (receiver, args) => { double v = ToNumber(Argument(args, 0)); return !double.IsNaN(v) && !double.IsInfinity(v); });
        var p = NumberPrototype;
        DefineBuiltin(p, "valueOf", 0, (receiver, args) => NormalizeNumber(ThisNumber(receiver)));
        DefineBuiltin(p, "toString", 1, (receiver, args) => { double v = ThisNumber(receiver); int radix = IsUndefined(Argument(args, 0)) ? 10 : (int)ToInteger(args[0]); if (radix < 2 || radix > 36) throw ThrowError("RangeError", "toString() radix must be between 2 and 36"); return radix == 10 ? NumberToString(v) : RadixString(v, radix); });
        DefineBuiltin(p, "toLocaleString", 0, (receiver, args) => { double v = ThisNumber(receiver); return v.ToString("#,##0.###", System.Globalization.CultureInfo.InvariantCulture); });
        DefineBuiltin(p, "toFixed", 1, (receiver, args) => { double v = ThisNumber(receiver); int digits = (int)ToInteger(Argument(args, 0)); if (digits < 0 || digits > 100) throw ThrowError("RangeError", "toFixed() digits argument must be between 0 and 100"); if (double.IsNaN(v) || double.IsInfinity(v) || System.Math.Abs(v) >= 1e21) return NumberToString(v); return ExactFixed(v, digits); });
        DefineBuiltin(p, "toPrecision", 1, (receiver, args) => { double v = ThisNumber(receiver); if (IsUndefined(Argument(args, 0))) return NumberToString(v); int precision = (int)ToInteger(args[0]); if (precision < 1 || precision > 100) throw ThrowError("RangeError", "toPrecision() argument must be between 1 and 100"); if (double.IsNaN(v) || double.IsInfinity(v)) return NumberToString(v); int exponent = v == 0 ? 0 : (int)System.Math.Floor(System.Math.Log10(System.Math.Abs(v))); if (exponent < -6 || exponent >= precision) return ExponentText(v, "0." + new string('0', precision - 1) + "e+0").Replace(".e", "e"); return v.ToString("F" + System.Math.Max(0, precision - 1 - exponent), System.Globalization.CultureInfo.InvariantCulture); });
        DefineBuiltin(p, "toExponential", 1, (receiver, args) => { double v = ThisNumber(receiver); if (double.IsNaN(v) || double.IsInfinity(v)) return NumberToString(v); int digits = IsUndefined(Argument(args, 0)) ? -1 : (int)ToInteger(args[0]); return ExponentText(v, digits < 0 ? "0.################e+0" : digits == 0 ? "0e+0" : "0." + new string('0', digits) + "e+0"); });
        var boolean = DefineConstructor("Boolean", 1, BooleanPrototype, (receiver, args, self) => { bool value = Truth(Argument(args, 0)); var box = Constructed(receiver, BooleanPrototype); if (box == null) return value; box.Slot = value; box.PrimitiveTag = "Boolean"; return box; });
        DefineBuiltin(BooleanPrototype, "valueOf", 0, (receiver, args) => receiver is bool ? receiver : ((CLASSNAMEObject)receiver).Slot);
        DefineBuiltin(BooleanPrototype, "toString", 0, (receiver, args) => Truth(receiver is bool ? receiver : ((CLASSNAMEObject)receiver).Slot) ? "true" : "false");
    }
    // The source rounds the exact binary value half up; expand it exactly.
    private static string ExactFixed(double value, int digits) {
        long bits = System.BitConverter.DoubleToInt64Bits(System.Math.Abs(value));
        int exponent = (int)((bits >> 52) & 0x7ff); long mantissa = bits & 0xfffffffffffffL;
        if (exponent == 0) exponent++; else mantissa |= 1L << 52;
        exponent -= 1075;
        var numerator = new System.Numerics.BigInteger(mantissa) * System.Numerics.BigInteger.Pow(10, digits);
        System.Numerics.BigInteger scaled;
        if (exponent >= 0) scaled = numerator * System.Numerics.BigInteger.Pow(2, exponent);
        else { var divisor = System.Numerics.BigInteger.Pow(2, -exponent); System.Numerics.BigInteger remainder; scaled = System.Numerics.BigInteger.DivRem(numerator, divisor, out remainder); if (remainder * 2 >= divisor) scaled += 1; }
        string text = scaled.ToString(System.Globalization.CultureInfo.InvariantCulture);
        if (digits > 0) { if (text.Length <= digits) text = new string('0', digits - text.Length + 1) + text; text = text.Substring(0, text.Length - digits) + "." + text.Substring(text.Length - digits); }
        return value < 0 ? "-" + text : text;
    }
    private static void InstallMath() {
        var math = new CLASSNAMEObject(); GlobalObject.DefineData("Math", math, true, false, true);
        var constants = new System.Collections.Generic.Dictionary<string, double> { { "E", System.Math.E }, { "LN10", 2.302585092994046 }, { "LN2", 0.6931471805599453 }, { "LOG10E", 0.4342944819032518 }, { "LOG2E", 1.4426950408889634 }, { "PI", System.Math.PI }, { "SQRT1_2", 0.7071067811865476 }, { "SQRT2", 1.4142135623730951 } };
        foreach (var constant in constants) math.DefineData(constant.Key, constant.Value, false, false, false);
        var unary = new System.Collections.Generic.Dictionary<string, System.Func<double, double>> {
            { "abs", System.Math.Abs }, { "acos", System.Math.Acos }, { "acosh", v => System.Math.Log(v + System.Math.Sqrt(v * v - 1)) }, { "asin", System.Math.Asin },
            { "asinh", v => double.IsNegativeInfinity(v) ? v : System.Math.Log(v + System.Math.Sqrt(v * v + 1)) }, { "atan", System.Math.Atan }, { "atanh", v => 0.5 * System.Math.Log((1 + v) / (1 - v)) },
            { "cbrt", v => v < 0 ? -System.Math.Pow(-v, 1.0 / 3.0) : System.Math.Pow(v, 1.0 / 3.0) }, { "ceil", System.Math.Ceiling }, { "cos", System.Math.Cos }, { "cosh", System.Math.Cosh },
            { "exp", System.Math.Exp }, { "expm1", v => System.Math.Exp(v) - 1 }, { "floor", System.Math.Floor }, { "fround", v => (double)(float)v }, { "log", System.Math.Log },
            { "log10", System.Math.Log10 }, { "log1p", v => System.Math.Log(1 + v) }, { "log2", v => System.Math.Log(v) / 0.6931471805599453 },
            { "round", v => { if (double.IsNaN(v) || double.IsInfinity(v)) return v; double floor = System.Math.Floor(v); return v - floor >= 0.5 ? floor + 1 : floor; } },
            { "sign", v => double.IsNaN(v) ? v : v > 0 ? 1 : v < 0 ? -1 : v }, { "sin", System.Math.Sin }, { "sinh", System.Math.Sinh }, { "sqrt", System.Math.Sqrt },
            { "tan", System.Math.Tan }, { "tanh", System.Math.Tanh }, { "trunc", System.Math.Truncate } };
        foreach (var entry in unary) { var operation = entry.Value; DefineBuiltin(math, entry.Key, 1, (receiver, args) => NormalizeNumber(operation(ToNumber(Argument(args, 0))))); }
        DefineBuiltin(math, "atan2", 2, (receiver, args) => NormalizeNumber(System.Math.Atan2(ToNumber(Argument(args, 0)), ToNumber(Argument(args, 1)))));
        DefineBuiltin(math, "pow", 2, (receiver, args) => NormalizeNumber(System.Math.Pow(ToNumber(Argument(args, 0)), ToNumber(Argument(args, 1)))));
        DefineBuiltin(math, "max", 2, (receiver, args) => { double result = double.NegativeInfinity; foreach (object item in args) { double v = ToNumber(item); if (double.IsNaN(v)) return double.NaN; if (v > result) result = v; } return NormalizeNumber(result); });
        DefineBuiltin(math, "min", 2, (receiver, args) => { double result = double.PositiveInfinity; foreach (object item in args) { double v = ToNumber(item); if (double.IsNaN(v)) return double.NaN; if (v < result) result = v; } return NormalizeNumber(result); });
        DefineBuiltin(math, "hypot", 2, (receiver, args) => { double sum = 0; foreach (object item in args) { double v = ToNumber(item); sum += v * v; } return NormalizeNumber(System.Math.Sqrt(sum)); });
        DefineBuiltin(math, "imul", 2, (receiver, args) => unchecked((int)UInt32(Argument(args, 0)) * (int)UInt32(Argument(args, 1))));
        DefineBuiltin(math, "clz32", 1, (receiver, args) => { uint v = UInt32(Argument(args, 0)); int count = 0; while (count < 32 && (v & 0x80000000u) == 0) { v <<= 1; count++; } return count; });
        DefineBuiltin(math, "random", 0, (receiver, args) => { if (RandomSource != null) return RandomSource(); lock (random) return random.NextDouble(); });
    }
}
'''

JSON_AND_DATE = r'''
internal sealed class CLASSNAMEDate { internal double Time; }
public static partial class CLASSNAME {
    // ---- JSON
    private static string Quote(string text) {
        var result = new System.Text.StringBuilder("\"");
        foreach (char c in text) {
            switch (c) {
                case '"': result.Append("\\\""); break; case '\\': result.Append("\\\\"); break; case '\b': result.Append("\\b"); break;
                case '\f': result.Append("\\f"); break; case '\n': result.Append("\\n"); break; case '\r': result.Append("\\r"); break; case '\t': result.Append("\\t"); break;
                default: if (c < 0x20) result.Append("\\u").Append(((int)c).ToString("x4", System.Globalization.CultureInfo.InvariantCulture)); else result.Append(c); break;
            }
        }
        return result.Append('"').ToString();
    }
    private static string Stringify(object holder, object key, object value, object replacer, System.Collections.IList allow, string gap, string indent, System.Collections.Generic.List<object> stack) {
        if (IsSourceValue(value)) { object toJson = ReadProperty(value, "toJSON"); if (IsCallable(toJson)) value = CallFunction(toJson, value, key); }
        if (IsCallable(replacer)) value = CallFunction(replacer, holder, key, value);
        var box = value as CLASSNAMEObject;
        if (box != null && (box.Slot is string || box.Slot is bool || box.Slot != null && IsNumber(box.Slot))) value = box.Slot;
        if (object.ReferenceEquals(value, null)) return "null";
        if (value is bool) return (bool)value ? "true" : "false";
        if (value is string) return Quote((string)value);
        if (IsNumber(value)) { double number = System.Convert.ToDouble(value); return double.IsNaN(number) || double.IsInfinity(number) ? "null" : NumberToString(number); }
        if (IsUndefined(value) || IsCallable(value) || value is CLASSNAMESymbol) return null;
        foreach (object seen in stack) if (object.ReferenceEquals(seen, value)) throw ThrowError("TypeError", "Converting circular structure to JSON");
        stack.Add(value);
        string inner = indent + gap, open = gap.Length == 0 ? "" : "\n" + inner, close = gap.Length == 0 ? "" : "\n" + indent, comma = gap.Length == 0 ? "," : ",\n" + inner;
        var parts = new System.Collections.Generic.List<string>(); string text;
        var list = value as System.Collections.IList;
        if (list != null) {
            for (int i = 0; i < list.Count; i++) parts.Add(Stringify(value, i.ToString(System.Globalization.CultureInfo.InvariantCulture), list[i], replacer, allow, gap, inner, stack) ?? "null");
            text = parts.Count == 0 ? "[]" : "[" + open + string.Join(comma, parts) + close + "]";
        } else {
            System.Collections.IEnumerable keys = allow != null ? (System.Collections.IEnumerable)allow : OwnKeys(value);
            foreach (object name in keys) {
                string k = ToStringValue(name);
                if (allow != null && !HasOwn(value, k)) continue;
                string item = Stringify(value, k, ReadProperty(value, k), replacer, allow, gap, inner, stack);
                if (item != null) parts.Add(Quote(k) + (gap.Length == 0 ? ":" : ": ") + item);
            }
            text = parts.Count == 0 ? "{}" : "{" + open + string.Join(comma, parts) + close + "}";
        }
        stack.RemoveAt(stack.Count - 1);
        return text;
    }
    private sealed class JsonReader {
        private readonly string text; private int at;
        internal JsonReader(string text) { this.text = text; }
        private System.Exception Fail(string message) { return ThrowError("SyntaxError", message + " in JSON at position " + at); }
        private void Space() { while (at < text.Length && (text[at] == ' ' || text[at] == '\t' || text[at] == '\n' || text[at] == '\r')) at++; }
        internal object Document() { object value = Value(); Space(); if (at != text.Length) throw Fail("Unexpected token"); return value; }
        private object Value() {
            Space(); if (at >= text.Length) throw Fail("Unexpected end of JSON input");
            char c = text[at];
            if (c == '{') {
                at++; var record = new CLASSNAMEObject(); Space();
                if (at < text.Length && text[at] == '}') { at++; return record; }
                while (true) {
                    Space(); if (at >= text.Length || text[at] != '"') throw Fail("Expected property name");
                    string key = String(); Space(); if (at >= text.Length || text[at] != ':') throw Fail("Expected ':'"); at++;
                    record.Add(key, Value()); Space();
                    if (at < text.Length && text[at] == ',') { at++; continue; }
                    if (at < text.Length && text[at] == '}') { at++; return record; }
                    throw Fail("Expected ',' or '}'");
                }
            }
            if (c == '[') {
                at++; var array = new CLASSNAMEArray(); Space();
                if (at < text.Length && text[at] == ']') { at++; return array; }
                while (true) {
                    array.Add(Value()); Space();
                    if (at < text.Length && text[at] == ',') { at++; continue; }
                    if (at < text.Length && text[at] == ']') { at++; return array; }
                    throw Fail("Expected ',' or ']'");
                }
            }
            if (c == '"') return String();
            if (string.CompareOrdinal(text, at, "true", 0, 4) == 0) { at += 4; return true; }
            if (string.CompareOrdinal(text, at, "false", 0, 5) == 0) { at += 5; return false; }
            if (string.CompareOrdinal(text, at, "null", 0, 4) == 0) { at += 4; return null; }
            var match = System.Text.RegularExpressions.Regex.Match(text.Substring(at, System.Math.Min(64, text.Length - at)), @"\A-?(?:0|[1-9][0-9]*)(?:[.][0-9]+)?(?:[eE][+-]?[0-9]+)?");
            if (!match.Success) throw Fail("Unexpected token " + c);
            at += match.Length;
            return NormalizeNumber(double.Parse(match.Value, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture));
        }
        private string String() {
            var result = new System.Text.StringBuilder(); at++;
            while (true) {
                if (at >= text.Length) throw Fail("Unterminated string");
                char c = text[at++];
                if (c == '"') return result.ToString();
                if (c < 0x20) throw Fail("Bad control character in string literal");
                if (c != '\\') { result.Append(c); continue; }
                if (at >= text.Length) throw Fail("Unterminated string");
                char e = text[at++];
                switch (e) {
                    case '"': result.Append('"'); break; case '\\': result.Append('\\'); break; case '/': result.Append('/'); break; case 'b': result.Append('\b'); break;
                    case 'f': result.Append('\f'); break; case 'n': result.Append('\n'); break; case 'r': result.Append('\r'); break; case 't': result.Append('\t'); break;
                    case 'u':
                        int code; if (at + 4 > text.Length || !int.TryParse(text.Substring(at, 4), System.Globalization.NumberStyles.AllowHexSpecifier, System.Globalization.CultureInfo.InvariantCulture, out code)) throw Fail("Bad Unicode escape");
                        result.Append((char)code); at += 4; break;
                    default: throw Fail("Bad escaped character");
                }
            }
        }
    }
    private static object Revive(object holder, object key, object reviver) {
        object value = ReadProperty(holder, key);
        var list = value as System.Collections.IList;
        if (list != null) { for (int i = 0; i < list.Count; i++) list[i] = Revive(value, i, reviver); }
        else if (value is CLASSNAMEObject) foreach (object name in new System.Collections.ArrayList(OwnKeys(value))) { object next = Revive(value, name, reviver); if (IsUndefined(next)) DeleteProperty(value, name); else WriteProperty(value, name, next); }
        return CallFunction(reviver, holder, ToStringValue(key), value);
    }
    private static void InstallJson() {
        var json = new CLASSNAMEObject(); GlobalObject.DefineData("JSON", json, true, false, true);
        DefineBuiltin(json, "stringify", 3, (receiver, args) => {
            object space = Argument(args, 2); string gap = "";
            if (IsNumber(space)) gap = new string(' ', (int)System.Math.Min(10, System.Math.Max(0, ToInteger(space)))); else if (space is string) gap = ((string)space).Length > 10 ? ((string)space).Substring(0, 10) : (string)space;
            object replacer = Argument(args, 1); var allow = replacer as System.Collections.IList;
            var holder = new CLASSNAMEObject(); holder.Add("", Argument(args, 0));
            string text = Stringify(holder, "", Argument(args, 0), IsCallable(replacer) ? replacer : Undef, allow, gap, "", new System.Collections.Generic.List<object>());
            return text == null ? (object)Undef : text;
        });
        DefineBuiltin(json, "parse", 2, (receiver, args) => {
            object value = new JsonReader(ToStringValue(Argument(args, 0))).Document();
            if (!IsCallable(Argument(args, 1))) return value;
            var holder = new CLASSNAMEObject(); holder.Add("", value); return Revive(holder, "", args[1]);
        });
    }

    // ---- Date (milliseconds since the epoch; local fields use the host time zone)
    private static readonly System.DateTime epoch = new System.DateTime(1970, 1, 1, 0, 0, 0, System.DateTimeKind.Utc);
    public static System.Func<double> ClockSource;
    private static double Now() { return ClockSource != null ? ClockSource() : System.Math.Floor((System.DateTime.UtcNow - epoch).TotalMilliseconds); }
    private static CLASSNAMEDate ThisDate(object receiver) {
        var record = receiver as CLASSNAMEObject; var date = record == null ? null : record.Slot as CLASSNAMEDate;
        if (date == null) throw ThrowError("TypeError", "this is not a Date object");
        return date;
    }
    private static bool ValidTime(double time) { return !double.IsNaN(time) && System.Math.Abs(time) <= 8.64e15; }
    private static System.DateTime Utc(double time) { return epoch.AddMilliseconds(time); }
    private static System.DateTime Local(double time) { return System.TimeZoneInfo.ConvertTimeFromUtc(Utc(time), System.TimeZoneInfo.Local); }
    private static double FromFields(double year, double month, double day, double hour, double minute, double second, double ms, bool local) {
        if (double.IsNaN(year + month + day + hour + minute + second + ms)) return double.NaN;
        double y = System.Math.Truncate(year) + System.Math.Floor(System.Math.Truncate(month) / 12), m = ((System.Math.Truncate(month) % 12) + 12) % 12;
        if (y < 1 || y > 9999) return double.NaN;
        var start = new System.DateTime((int)y, (int)m + 1, 1, 0, 0, 0, System.DateTimeKind.Unspecified);
        double offset = (System.Math.Truncate(day) - 1) * 86400000.0 + System.Math.Truncate(hour) * 3600000.0 + System.Math.Truncate(minute) * 60000.0 + System.Math.Truncate(second) * 1000.0 + System.Math.Truncate(ms);
        try {
            var value = start.AddMilliseconds(offset);
            if (local) value = System.TimeZoneInfo.ConvertTimeToUtc(System.TimeZoneInfo.Local.IsInvalidTime(value) ? value.AddHours(1) : value, System.TimeZoneInfo.Local);
            return System.Math.Floor((System.DateTime.SpecifyKind(value, System.DateTimeKind.Utc) - epoch).TotalMilliseconds);
        } catch (System.ArgumentException) { return double.NaN; }
    }
    private static double ParseDate(string text) {
        text = text.Trim();
        var iso = System.Text.RegularExpressions.Regex.Match(text, @"\A([+-]\d{6}|\d{4})(?:-(\d{2})(?:-(\d{2}))?)?(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?)?\s*(Z|[+-]\d{2}:?\d{2})?\z");
        if (iso.Success) {
            System.Func<int, double, double> part = (group, fallback) => iso.Groups[group].Success ? double.Parse(iso.Groups[group].Value, System.Globalization.CultureInfo.InvariantCulture) : fallback;
            double fraction = iso.Groups[7].Success ? double.Parse("0." + iso.Groups[7].Value, System.Globalization.CultureInfo.InvariantCulture) * 1000 : 0;
            bool hasTime = iso.Groups[4].Success, hasZone = iso.Groups[8].Success;
            double time = FromFields(part(1, 0), part(2, 1) - 1, part(3, 1), part(4, 0), part(5, 0), part(6, 0), System.Math.Floor(fraction), hasTime && !hasZone);
            if (hasZone && iso.Groups[8].Value != "Z") { string zone = iso.Groups[8].Value.Replace(":", ""); double minutes = int.Parse(zone.Substring(1, 2), System.Globalization.CultureInfo.InvariantCulture) * 60 + int.Parse(zone.Substring(3, 2), System.Globalization.CultureInfo.InvariantCulture); time -= (zone[0] == '-' ? -1 : 1) * minutes * 60000.0; }
            return time;
        }
        System.DateTimeOffset parsed;
        if (System.DateTimeOffset.TryParse(text.Replace("GMT", "+00:00").Replace("UTC", "+00:00"), System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.AssumeLocal | System.Globalization.DateTimeStyles.AllowWhiteSpaces, out parsed))
            return System.Math.Floor((parsed.UtcDateTime - epoch).TotalMilliseconds);
        return double.NaN;
    }
    private static readonly string[] weekdays = { "Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat" };
    private static readonly string[] months = { "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec" };
    private static string ZoneText(double time, bool colon) {
        var offset = System.TimeZoneInfo.Local.GetUtcOffset(Utc(time)); int minutes = (int)System.Math.Abs(offset.TotalMinutes);
        return (offset < System.TimeSpan.Zero ? "-" : "+") + (minutes / 60).ToString("00", System.Globalization.CultureInfo.InvariantCulture) + (colon ? ":" : "") + (minutes % 60).ToString("00", System.Globalization.CultureInfo.InvariantCulture);
    }
    private static string DateText(double time, int mode) {
        if (!ValidTime(time)) return "Invalid Date";
        var t = Local(time);
        string date = weekdays[(int)t.DayOfWeek] + " " + months[t.Month - 1] + " " + t.Day.ToString("00", System.Globalization.CultureInfo.InvariantCulture) + " " + t.Year.ToString("0000", System.Globalization.CultureInfo.InvariantCulture);
        string clock = t.ToString("HH:mm:ss", System.Globalization.CultureInfo.InvariantCulture) + " GMT" + ZoneText(time, false);
        return mode == 1 ? date : mode == 2 ? clock : date + " " + clock;
    }
    private static void InstallDate() {
        var prototype = new CLASSNAMEObject();
        var date = DefineConstructor("Date", 7, prototype, (receiver, args, self) => {
            var target = Constructed(receiver, prototype);
            if (target == null) return DateText(Now(), 0);
            double time;
            if (args.Length == 0) time = Now();
            else if (args.Length == 1) {
                var other = args[0] as CLASSNAMEObject; object primitive = other != null && other.Slot is CLASSNAMEDate ? ((CLASSNAMEDate)other.Slot).Time : ToPrimitive(args[0], "default");
                time = primitive is string ? ParseDate((string)primitive) : ToNumber(primitive);
                if (!double.IsNaN(time)) time = System.Math.Truncate(time);
            } else {
                double year = ToNumber(args[0]); if (!double.IsNaN(year) && System.Math.Truncate(year) >= 0 && System.Math.Truncate(year) <= 99) year = 1900 + System.Math.Truncate(year);
                time = FromFields(year, ToNumber(args[1]), args.Length > 2 ? ToNumber(args[2]) : 1, args.Length > 3 ? ToNumber(args[3]) : 0, args.Length > 4 ? ToNumber(args[4]) : 0, args.Length > 5 ? ToNumber(args[5]) : 0, args.Length > 6 ? ToNumber(args[6]) : 0, true);
            }
            target.Slot = new CLASSNAMEDate { Time = ValidTime(time) ? time : double.NaN }; target.PrimitiveTag = "Date"; return target;
        });
        DefineBuiltin(date.Properties, "now", 0, (receiver, args) => Now());
        DefineBuiltin(date.Properties, "parse", 1, (receiver, args) => ParseDate(ToStringValue(Argument(args, 0))));
        DefineBuiltin(date.Properties, "UTC", 7, (receiver, args) => FromFields(ToNumber(Argument(args, 0)), args.Length > 1 ? ToNumber(args[1]) : 0, args.Length > 2 ? ToNumber(args[2]) : 1, args.Length > 3 ? ToNumber(args[3]) : 0, args.Length > 4 ? ToNumber(args[4]) : 0, args.Length > 5 ? ToNumber(args[5]) : 0, args.Length > 6 ? ToNumber(args[6]) : 0, false));
        var p = prototype;
        foreach (string name in new[] { "getTime", "valueOf" }) DefineBuiltin(p, name, 0, (receiver, args) => ThisDate(receiver).Time);
        var getters = new System.Collections.Generic.Dictionary<string, System.Func<System.DateTime, int>> {
            { "FullYear", t => t.Year }, { "Month", t => t.Month - 1 }, { "Date", t => t.Day }, { "Day", t => (int)t.DayOfWeek }, { "Hours", t => t.Hour },
            { "Minutes", t => t.Minute }, { "Seconds", t => t.Second }, { "Milliseconds", t => t.Millisecond } };
        foreach (var getter in getters) {
            var read = getter.Value;
            DefineBuiltin(p, "get" + getter.Key, 0, (receiver, args) => { double time = ThisDate(receiver).Time; return ValidTime(time) ? (object)read(Local(time)) : double.NaN; });
            DefineBuiltin(p, "getUTC" + getter.Key, 0, (receiver, args) => { double time = ThisDate(receiver).Time; return ValidTime(time) ? (object)read(Utc(time)) : double.NaN; });
        }
        DefineBuiltin(p, "getYear", 0, (receiver, args) => { double time = ThisDate(receiver).Time; return ValidTime(time) ? (object)(Local(time).Year - 1900) : double.NaN; });
        DefineBuiltin(p, "getTimezoneOffset", 0, (receiver, args) => { double time = ThisDate(receiver).Time; return ValidTime(time) ? (object)(int)-System.TimeZoneInfo.Local.GetUtcOffset(Utc(time)).TotalMinutes : double.NaN; });
        DefineBuiltin(p, "setTime", 1, (receiver, args) => { double time = System.Math.Truncate(ToNumber(Argument(args, 0))); ThisDate(receiver).Time = ValidTime(time) ? time : double.NaN; return ThisDate(receiver).Time; });
        // Field setters rebuild the time from the current fields with the listed positions replaced.
        var setters = new System.Collections.Generic.Dictionary<string, int> { { "FullYear", 0 }, { "Month", 1 }, { "Date", 2 }, { "Hours", 3 }, { "Minutes", 4 }, { "Seconds", 5 }, { "Milliseconds", 6 } };
        foreach (var setter in setters) foreach (bool utc in new[] { false, true }) {
            int first = setter.Value; bool universal = utc;
            DefineBuiltin(p, (universal ? "setUTC" : "set") + setter.Key, 1, (receiver, args) => {
                var slot = ThisDate(receiver); double time = ValidTime(slot.Time) ? slot.Time : (first == 0 ? 0 : double.NaN);
                if (double.IsNaN(time)) return double.NaN;
                var t = universal ? Utc(time) : Local(time);
                var fields = new double[] { t.Year, t.Month - 1, t.Day, t.Hour, t.Minute, t.Second, t.Millisecond };
                int limit = first == 0 ? 3 : first == 1 ? 3 : first == 2 ? 3 : 7;
                for (int i = 0; i < args.Length && first + i < limit; i++) fields[first + i] = ToNumber(args[i]);
                double next = FromFields(fields[0], fields[1], fields[2], fields[3], fields[4], fields[5], fields[6], !universal);
                slot.Time = ValidTime(next) ? next : double.NaN; return slot.Time;
            });
        }
        foreach (string name in new[] { "toISOString", "toJSON" }) { bool json = name == "toJSON"; DefineBuiltin(p, name, 0, (receiver, args) => { double time = ThisDate(receiver).Time; if (!ValidTime(time)) { if (json) return null; throw ThrowError("RangeError", "Invalid time value"); } return Utc(time).ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", System.Globalization.CultureInfo.InvariantCulture); }); }
        DefineBuiltin(p, "toString", 0, (receiver, args) => DateText(ThisDate(receiver).Time, 0));
        DefineBuiltin(p, "toDateString", 0, (receiver, args) => DateText(ThisDate(receiver).Time, 1));
        DefineBuiltin(p, "toTimeString", 0, (receiver, args) => DateText(ThisDate(receiver).Time, 2));
        DefineBuiltin(p, "toUTCString", 0, (receiver, args) => { double time = ThisDate(receiver).Time; if (!ValidTime(time)) return "Invalid Date"; var t = Utc(time); return weekdays[(int)t.DayOfWeek] + ", " + t.Day.ToString("00", System.Globalization.CultureInfo.InvariantCulture) + " " + months[t.Month - 1] + " " + t.Year.ToString("0000", System.Globalization.CultureInfo.InvariantCulture) + " " + t.ToString("HH:mm:ss", System.Globalization.CultureInfo.InvariantCulture) + " GMT"; });
        DefineBuiltin(p, "toLocaleDateString", 0, (receiver, args) => { double time = ThisDate(receiver).Time; if (!ValidTime(time)) return "Invalid Date"; var t = Local(time); return t.Year + "/" + t.Month + "/" + t.Day; });
        DefineBuiltin(p, "toLocaleTimeString", 0, (receiver, args) => { double time = ThisDate(receiver).Time; return ValidTime(time) ? Local(time).ToString("HH:mm:ss", System.Globalization.CultureInfo.InvariantCulture) : "Invalid Date"; });
        DefineBuiltin(p, "toLocaleString", 0, (receiver, args) => { double time = ThisDate(receiver).Time; if (!ValidTime(time)) return "Invalid Date"; var t = Local(time); return t.Year + "/" + t.Month + "/" + t.Day + " " + t.ToString("HH:mm:ss", System.Globalization.CultureInfo.InvariantCulture); });
    }
}
'''

COLLECTIONS_AND_ASYNC = r'''
// Insertion-ordered keyed collection with source SameValueZero key equality.
internal sealed class CLASSNAMEMap {
    private sealed class KeyComparer : System.Collections.Generic.IEqualityComparer<object> {
        public new bool Equals(object left, object right) { return CLASSNAME.SameValueZero(left, right); }
        public int GetHashCode(object value) {
            if (object.ReferenceEquals(value, null)) return 0;
            if (value is string) return value.GetHashCode();
            if (value is bool) return (bool)value ? 1 : 2;
            if (value is int || value is double || value is float || value is long || value is uint || value is short || value is byte || value is ulong || value is ushort || value is sbyte || value is decimal) { double number = System.Convert.ToDouble(value); return number == 0 ? 0 : number.GetHashCode(); }
            return System.Runtime.CompilerServices.RuntimeHelpers.GetHashCode(value);
        }
    }
    private sealed class Entry { internal object Key, Value; internal long Order; internal bool Removed; }
    private long sequence;
    private readonly System.Collections.Generic.List<Entry> entries = new System.Collections.Generic.List<Entry>();
    private readonly System.Collections.Generic.Dictionary<object, Entry> index = new System.Collections.Generic.Dictionary<object, Entry>(new KeyComparer());
    private Entry nullEntry;
    private int iterating;
    internal int Count { get { return index.Count + (nullEntry != null ? 1 : 0); } }
    private Entry Find(object key) { if (object.ReferenceEquals(key, null)) return nullEntry; Entry entry; return index.TryGetValue(key, out entry) ? entry : null; }
    internal bool Has(object key) { return Find(key) != null; }
    internal object Get(object key) { var entry = Find(key); return entry == null ? (object)CLASSNAME.Undef : entry.Value; }
    internal void Set(object key, object value) {
        var entry = Find(key);
        if (entry != null) { entry.Value = value; return; }
        entry = new Entry { Key = key, Value = value, Order = ++sequence }; entries.Add(entry);
        if (object.ReferenceEquals(key, null)) nullEntry = entry; else index[key] = entry;
    }
    internal bool Delete(object key) {
        var entry = Find(key); if (entry == null) return false;
        entry.Removed = true;
        if (object.ReferenceEquals(key, null)) nullEntry = null; else index.Remove(key);
        if (iterating == 0) entries.Remove(entry);
        return true;
    }
    internal void Clear() { foreach (var entry in entries) entry.Removed = true; index.Clear(); nullEntry = null; if (iterating == 0) entries.Clear(); }
    // Entries appended during iteration are visited; removed entries are skipped.
    internal void ForEach(System.Action<object, object> visit) {
        iterating++;
        try { for (int i = 0; i < entries.Count; i++) if (!entries[i].Removed) visit(entries[i].Key, entries[i].Value); }
        finally { if (--iterating == 0) entries.RemoveAll(entry => entry.Removed); }
    }
    // shape: 0 keys, 1 values, 2 [key, value] pairs.
    internal System.Collections.Generic.IEnumerable<object> Items(int shape) {
        long previous = 0;
        int index = 0;
        while (true) {
            // A delete or clear between next() calls can shift the underlying list.
            if (index > entries.Count || (index > 0 && entries[index - 1].Order != previous)) {
                int lo = 0, hi = entries.Count;
                while (lo < hi) {
                    int mid = lo + (hi - lo) / 2;
                    if (entries[mid].Order <= previous) lo = mid + 1; else hi = mid;
                }
                index = lo;
            }
            if (index == entries.Count) yield break;
            var entry = entries[index++];
            previous = entry.Order;
            if (!entry.Removed) yield return shape == 0 ? entry.Key : shape == 1 ? entry.Value : new CLASSNAMEArray { entry.Key, entry.Value };
        }
    }
}
internal sealed class CLASSNAMEPromise {
    internal int State;           // 0 pending, 1 fulfilled, 2 rejected
    internal object Value = CLASSNAME.Undef;
    internal bool Handled;
    internal readonly System.Collections.Generic.List<System.Action> Reactions = new System.Collections.Generic.List<System.Action>();
}
public static partial class CLASSNAME {
    internal static bool SameValueZero(object left, object right) {
        if (IsNumber(left) && IsNumber(right)) { double a = System.Convert.ToDouble(left), b = System.Convert.ToDouble(right); return a == b || double.IsNaN(a) && double.IsNaN(b); }
        return StrictEqual(left, right);
    }
    private static CLASSNAMEMap ThisMap(object receiver, string tag) {
        var record = receiver as CLASSNAMEObject; var map = record == null || record.PrimitiveTag != tag ? null : record.Slot as CLASSNAMEMap;
        if (map == null) throw ThrowError("TypeError", "Method " + tag + ".prototype called on incompatible receiver");
        return map;
    }
    private static string CollectionIteratorKey;
    private static CLASSNAMEObject collectionIteratorPrototype;
    private static CLASSNAMEObject CollectionIterator(object receiver, string tag, int shape) {
        return new CLASSNAMEObject(collectionIteratorPrototype) { Slot = ThisMap(receiver, tag).Items(shape).GetEnumerator() };
    }
    private static CLASSNAMEObject arrayIteratorPrototype;
    private static System.Collections.Generic.IEnumerable<object> ArrayItems(object receiver, string mode) {
        for (int i = 0; i < IterationLength(receiver); i++) {
            if (mode == "keys") yield return i;
            else {
                object item = Index(receiver, i);
                yield return mode == "entries" ? (object)new CLASSNAMEArray {i, item} : item;
            }
        }
    }
    private static CLASSNAMEObject IteratorPrototype() {
        var prototype = new CLASSNAMEObject();
        prototype.DefineHidden(CollectionIteratorKey, Builtin(0, (r,a) => r));
        DefineBuiltin(prototype, "next", 0, (r,a) => {
            var cursor = (r as CLASSNAMEObject)?.Slot as System.Collections.Generic.IEnumerator<object>;
            if (cursor == null) throw ThrowError("TypeError", "Invalid collection iterator receiver");
            bool more = cursor.MoveNext();
            return new CLASSNAMEObject { { "value", more ? cursor.Current : (object)Undef }, { "done", !more } };
        });
        return prototype;
    }
    private static void InstallCollections() {
        collectionIteratorPrototype = IteratorPrototype();
        foreach (string kind in new[] { "Map", "Set" }) {
            string tag = kind; bool isMap = kind == "Map"; var prototype = new CLASSNAMEObject();
            DefineConstructor(kind, 0, prototype, (receiver, args, self) => {
                var target = Constructed(receiver, prototype);
                if (target == null) throw ThrowError("TypeError", "Constructor " + tag + " requires 'new'");
                var map = new CLASSNAMEMap(); target.Slot = map; target.PrimitiveTag = tag;
                if (!IsNullish(Argument(args, 0))) foreach (object item in Iterate(args[0])) { if (isMap) map.Set((object)Index(item, 0), (object)Index(item, 1)); else map.Set(item, item); }
                return target;
            });
            DefineGetter(prototype, "size", receiver => ThisMap(receiver, tag).Count);
            DefineBuiltin(prototype, "has", 1, (receiver, args) => ThisMap(receiver, tag).Has(Argument(args, 0)));
            DefineBuiltin(prototype, "delete", 1, (receiver, args) => ThisMap(receiver, tag).Delete(Argument(args, 0)));
            DefineBuiltin(prototype, "clear", 0, (receiver, args) => { ThisMap(receiver, tag).Clear(); return Undef; });
            DefineBuiltin(prototype, "forEach", 1, (receiver, args) => { object fn = RequireCallable(Argument(args, 0)); ThisMap(receiver, tag).ForEach((key, value) => CallFunction(fn, Argument(args, 1), value, key, receiver)); return Undef; });
            DefineBuiltin(prototype, "keys", 0, (receiver, args) => CollectionIterator(receiver, tag, 0));
            DefineBuiltin(prototype, "values", 0, (receiver, args) => CollectionIterator(receiver, tag, 1));
            DefineBuiltin(prototype, "entries", 0, (receiver, args) => CollectionIterator(receiver, tag, 2));
            prototype.DefineHidden(CollectionIteratorKey, prototype.ReadKey(isMap ? "entries" : "values"));
            if (isMap) {
                DefineBuiltin(prototype, "get", 1, (receiver, args) => ThisMap(receiver, tag).Get(Argument(args, 0)));
                DefineBuiltin(prototype, "set", 2, (receiver, args) => { ThisMap(receiver, tag).Set(Argument(args, 0), Argument(args, 1)); return receiver; });
            } else DefineBuiltin(prototype, "add", 1, (receiver, args) => { ThisMap(receiver, tag).Set(Argument(args, 0), Argument(args, 0)); return receiver; });
        }
        foreach (string kind in new[] { "WeakMap", "WeakSet" }) {
            string tag = kind; bool isMap = kind == "WeakMap"; var prototype = new CLASSNAMEObject();
            System.Func<object, System.Runtime.CompilerServices.ConditionalWeakTable<object, object>> table = receiver => {
                var record = receiver as CLASSNAMEObject; var slot = record == null || record.PrimitiveTag != tag ? null : record.Slot as System.Runtime.CompilerServices.ConditionalWeakTable<object, object>;
                if (slot == null) throw ThrowError("TypeError", "Method " + tag + ".prototype called on incompatible receiver"); return slot;
            };
            System.Func<object, object> key = value => { if (!IsObject(value)) throw ThrowError("TypeError", "Invalid value used as weak key"); return value; };
            DefineConstructor(kind, 0, prototype, (receiver, args, self) => {
                var target = Constructed(receiver, prototype); if (target == null) throw ThrowError("TypeError", "Constructor " + tag + " requires 'new'");
                var slot = new System.Runtime.CompilerServices.ConditionalWeakTable<object, object>(); target.Slot = slot; target.PrimitiveTag = tag;
                if (!IsNullish(Argument(args, 0))) foreach (object item in Iterate(args[0])) { if (isMap) { object weakKey = key((object)Index(item, 0)); slot.Remove(weakKey); slot.Add(weakKey, (object)Index(item, 1)); } else { slot.Remove(key(item)); slot.Add(item, item); } }
                return target;
            });
            DefineBuiltin(prototype, "has", 1, (receiver, args) => { object found; return IsObject(Argument(args, 0)) && table(receiver).TryGetValue(args[0], out found); });
            DefineBuiltin(prototype, "delete", 1, (receiver, args) => IsObject(Argument(args, 0)) && table(receiver).Remove(args[0]));
            prototype.DefineHidden(CollectionIteratorKey, prototype.ReadKey(isMap ? "entries" : "values"));
            if (isMap) {
                DefineBuiltin(prototype, "get", 1, (receiver, args) => { object found; return IsObject(Argument(args, 0)) && table(receiver).TryGetValue(args[0], out found) ? found : (object)Undef; });
                DefineBuiltin(prototype, "set", 2, (receiver, args) => { var slot = table(receiver); slot.Remove(key(Argument(args, 0))); slot.Add(args[0], Argument(args, 1)); return receiver; });
            } else DefineBuiltin(prototype, "add", 1, (receiver, args) => { var slot = table(receiver); slot.Remove(key(Argument(args, 0))); slot.Add(args[0], args[0]); return receiver; });
        }
    }

    // ---- jobs: promise reactions run after the current synchronous code, timers by host time
    private static readonly System.Collections.Generic.Queue<System.Action> jobs = new System.Collections.Generic.Queue<System.Action>();
    private static readonly System.Collections.Generic.List<CLASSNAMEObject> rejected = new System.Collections.Generic.List<CLASSNAMEObject>();
    private static bool draining;
    public static void EnqueueJob(System.Action job) { jobs.Enqueue(job); }
    // Drain the promise job queue. A host calls this after each entry into generated code.
    public static void RunJobs() {
        if (draining) return;
        draining = true;
        try {
            int budget = 10000000;
            while (jobs.Count > 0) { if (--budget < 0) throw new System.InvalidOperationException("Source job queue did not settle"); jobs.Dequeue()(); }
        } finally { draining = false; }
        if (rejected.Count == 0) return;
        var pending = rejected.ToArray(); rejected.Clear();
        foreach (var promise in pending) { var state = (CLASSNAMEPromise)promise.Slot; if (!state.Handled) LogSink("error", "Unhandled promise rejection: " + DescribeThrown(state.Value)); }
    }
    private static CLASSNAMEObject promisePrototype;
    private static CLASSNAMEPromise ThisPromise(object receiver) {
        var record = receiver as CLASSNAMEObject; var state = record == null ? null : record.Slot as CLASSNAMEPromise;
        if (state == null) throw ThrowError("TypeError", "Method Promise.prototype called on incompatible receiver");
        return state;
    }
    public static CLASSNAMEObject NewPromise() { var promise = new CLASSNAMEObject(promisePrototype); promise.Slot = new CLASSNAMEPromise(); promise.PrimitiveTag = "Promise"; return promise; }
    private static void Settle(CLASSNAMEObject promise, int state, object value) {
        var slot = (CLASSNAMEPromise)promise.Slot;
        if (slot.State != 0) return;
        slot.State = state; slot.Value = value;
        if (state == 2 && !slot.Handled) rejected.Add(promise);
        foreach (var reaction in slot.Reactions) jobs.Enqueue(reaction);
        slot.Reactions.Clear();
    }
    public static void RejectPromise(CLASSNAMEObject promise, object reason) { Settle(promise, 2, reason); }
    // The executor (or thenable) gets one shared decision, including while adoption is pending.
    private static void CallWithResolvers(CLASSNAMEObject promise, object callable, object receiver) {
        bool resolved = false;
        try {
            CallFunction(callable, receiver,
                Builtin(1, (r, a) => {
                    if (!resolved) { resolved = true; ResolvePromise(promise, Argument(a, 0)); }
                    return Undef;
                }),
                Builtin(1, (r, a) => {
                    if (!resolved) { resolved = true; Settle(promise, 2, Argument(a, 0)); }
                    return Undef;
                }));
        } catch (System.Exception error) {
            if (!resolved) { resolved = true; Settle(promise, 2, (object)Caught(error)); }
        }
    }
    public static void ResolvePromise(CLASSNAMEObject promise, object value) {
        if (((CLASSNAMEPromise)promise.Slot).State != 0) return;
        if (object.ReferenceEquals(value, promise)) { Settle(promise, 2, MakeError("TypeError", "Chaining cycle detected for promise")); return; }
        if (IsSourceValue(value)) {
            object then;
            try { then = ReadProperty(value, "then"); } catch (System.Exception error) { Settle(promise, 2, (object)Caught(error)); return; }
            if (IsCallable(then)) {
                jobs.Enqueue(() => CallWithResolvers(promise, then, value));
                return;
            }
        }
        Settle(promise, 1, value);
    }
    public static CLASSNAMEObject PromiseThen(CLASSNAMEObject promise, object onFulfilled, object onRejected) {
        var slot = (CLASSNAMEPromise)promise.Slot; var result = NewPromise();
        System.Action reaction = () => {
            object handler = slot.State == 1 ? onFulfilled : onRejected;
            if (!IsCallable(handler)) { if (slot.State == 1) ResolvePromise(result, slot.Value); else Settle(result, 2, slot.Value); return; }
            try { ResolvePromise(result, CallFunction(handler, Undef, slot.Value)); }
            catch (System.Exception error) { Settle(result, 2, (object)Caught(error)); }
        };
        slot.Handled = true;
        if (slot.State == 0) slot.Reactions.Add(reaction); else jobs.Enqueue(reaction);
        return result;
    }
    private static CLASSNAMEObject ToPromise(object value) {
        var record = value as CLASSNAMEObject;
        if (record != null && record.Slot is CLASSNAMEPromise) return record;
        var promise = NewPromise(); ResolvePromise(promise, value); return promise;
    }
    private static void InstallPromise() {
        promisePrototype = new CLASSNAMEObject();
        var ctor = DefineConstructor("Promise", 1, promisePrototype, (receiver, args, self) => {
            var target = Constructed(receiver, promisePrototype);
            if (target == null) throw ThrowError("TypeError", "Promise constructor cannot be invoked without 'new'");
            object executor = RequireCallable(Argument(args, 0));
            target.Slot = new CLASSNAMEPromise(); target.PrimitiveTag = "Promise";
            CallWithResolvers(target, executor, Undef);
            return target;
        });
        DefineBuiltin(promisePrototype, "then", 2, (receiver, args) => { ThisPromise(receiver); return PromiseThen((CLASSNAMEObject)receiver, Argument(args, 0), Argument(args, 1)); });
        DefineBuiltin(promisePrototype, "catch", 1, (receiver, args) => { ThisPromise(receiver); return PromiseThen((CLASSNAMEObject)receiver, Undef, Argument(args, 0)); });
        DefineBuiltin(promisePrototype, "finally", 1, (receiver, args) => {
            ThisPromise(receiver); object handler = Argument(args, 0);
            if (!IsCallable(handler)) return PromiseThen((CLASSNAMEObject)receiver, handler, handler);
            return PromiseThen((CLASSNAMEObject)receiver,
                Builtin(1, (r, a) => PromiseThen(ToPromise(CallFunction(handler, Undef)), Builtin(0, (r2, a2) => Argument(a, 0)), Undef)),
                Builtin(1, (r, a) => PromiseThen(ToPromise(CallFunction(handler, Undef)), Builtin(0, (r2, a2) => { throw Throw(Argument(a, 0)); }), Undef)));
        });
        DefineBuiltin(ctor.Properties, "resolve", 1, (receiver, args) => ToPromise(Argument(args, 0)));
        DefineBuiltin(ctor.Properties, "reject", 1, (receiver, args) => { var promise = NewPromise(); Settle(promise, 2, Argument(args, 0)); return promise; });
        foreach (string name in new[] { "all", "allSettled", "any", "race" }) {
            string mode = name;
            DefineBuiltin(ctor.Properties, name, 1, (receiver, args) => {
                var result = NewPromise(); var values = new CLASSNAMEArray(); int remaining = 0, total = 0;
                var items = new System.Collections.Generic.List<object>(Iterate(Argument(args, 0)));
                if (items.Count == 0) { if (mode == "any") Settle(result, 2, MakeError("Error", "All promises were rejected")); else if (mode != "race") ResolvePromise(result, values); return result; }
                foreach (object item in items) {
                    int index = total++; remaining++; values.Add(Undef);
                    PromiseThen(ToPromise(item),
                        Builtin(1, (r, a) => {
                            if (mode == "race" || mode == "any") { ResolvePromise(result, Argument(a, 0)); return Undef; }
                            if (mode == "all") values[index] = Argument(a, 0);
                            else { var entry = new CLASSNAMEObject(); entry.Add("status", "fulfilled"); entry.Add("value", Argument(a, 0)); values[index] = entry; }
                            if (--remaining == 0) ResolvePromise(result, values);
                            return Undef;
                        }),
                        Builtin(1, (r, a) => {
                            if (mode == "race" || mode == "all") { Settle(result, 2, Argument(a, 0)); return Undef; }
                            if (mode == "any") { values[index] = Argument(a, 0); if (--remaining == 0) { var error = MakeError("Error", "All promises were rejected"); error.DefineHidden("errors", values); Settle(result, 2, error); } return Undef; }
                            var entry = new CLASSNAMEObject(); entry.Add("status", "rejected"); entry.Add("reason", Argument(a, 0)); values[index] = entry;
                            if (--remaining == 0) ResolvePromise(result, values);
                            return Undef;
                        }));
                }
                return result;
            });
        }
        DefineBuiltin(GlobalObject, "queueMicrotask", 1, (receiver, args) => { object fn = RequireCallable(Argument(args, 0)); jobs.Enqueue(() => CallFunction(fn, Undef)); return Undef; });
    }

    // ---- timers driven by host time
    private sealed class Timer { internal int Id; internal double Due, Interval; internal object Callback; internal object[] Arguments; internal bool Repeat, Cancelled; internal long Order; }
    private static readonly System.Collections.Generic.List<Timer> timers = new System.Collections.Generic.List<Timer>();
    private static int nextTimer; private static long timerOrder; private static double timerClock;
    public static double TimerClock { get { return timerClock; } }
    public static int PendingTimers { get { int count = 0; foreach (var timer in timers) if (!timer.Cancelled) count++; return count; } }
    private static object AddTimer(object[] args, bool repeat) {
        object callback = RequireCallable(Argument(args, 0)); double delay = IsUndefined(Argument(args, 1)) ? 0 : ToNumber(args[1]);
        if (double.IsNaN(delay) || delay < 0) delay = 0;
        var extra = new object[System.Math.Max(0, args.Length - 2)]; if (extra.Length > 0) System.Array.Copy(args, 2, extra, 0, extra.Length);
        var timer = new Timer { Id = ++nextTimer, Due = timerClock + delay, Interval = System.Math.Max(repeat ? 1 : 0, delay), Callback = callback, Arguments = extra, Repeat = repeat, Order = ++timerOrder };
        timers.Add(timer); return timer.Id;
    }
    private static object ClearTimer(object id) {
        if (IsNullish(id)) return Undef;
        double wanted = ToNumber(id);
        foreach (var timer in timers) if (timer.Id == wanted) timer.Cancelled = true;
        return Undef;
    }
    // Advance host time by elapsedMilliseconds, run due timers in order and settle promise jobs.
    public static void Tick(double elapsedMilliseconds) {
        RunJobs();
        double target = timerClock + System.Math.Max(0, elapsedMilliseconds);
        int budget = 1000000;
        while (true) {
            Timer next = null;
            foreach (var timer in timers) if (!timer.Cancelled && timer.Due <= target && (next == null || timer.Due < next.Due || timer.Due == next.Due && timer.Order < next.Order)) next = timer;
            if (next == null) break;
            if (--budget < 0) throw new System.InvalidOperationException("Source timers did not settle");
            timerClock = System.Math.Max(timerClock, next.Due);
            if (next.Repeat) { next.Due += next.Interval; next.Order = ++timerOrder; } else next.Cancelled = true;
            try { CallFunction(next.Callback, Undef, next.Arguments); }
            catch (System.Exception error) { LogSink("error", "Uncaught error in timer: " + DescribeThrown((object)Caught(error))); }
            RunJobs();
        }
        timers.RemoveAll(timer => timer.Cancelled);
        timerClock = target;
    }
    private static void InstallTimers() {
        DefineBuiltin(GlobalObject, "setTimeout", 2, (receiver, args) => AddTimer(args, false));
        DefineBuiltin(GlobalObject, "setInterval", 2, (receiver, args) => AddTimer(args, true));
        DefineBuiltin(GlobalObject, "clearTimeout", 1, (receiver, args) => ClearTimer(Argument(args, 0)));
        DefineBuiltin(GlobalObject, "clearInterval", 1, (receiver, args) => ClearTimer(Argument(args, 0)));
    }
}
'''

BINARY_AND_REGEXP = r'''
// Typed view over a shared byte buffer; values follow the source element conversions.
public sealed class CLASSNAMETypedArray : System.Collections.IList, System.Dynamic.IDynamicMetaObjectProvider {
    internal readonly CLASSNAMEObject Buffer; internal readonly int Offset, Length, Size; internal readonly string Kind;
    internal CLASSNAMETypedArray(string kind, CLASSNAMEObject buffer, int offset, int length) { Kind = kind; Buffer = buffer; Offset = offset; Length = length; Size = CLASSNAME.ElementSize(kind); }
    internal CLASSNAMEObject Extra;
    internal CLASSNAMEObject Properties => Extra ?? (Extra = new CLASSNAMEObject(null));
    internal byte[] Bytes { get { return (byte[])Buffer.Slot; } }
    public int Count { get { return Length; } }
    public object this[int index] {
        get { return index >= 0 && index < Length ? CLASSNAME.ReadElement(Bytes, Offset + index * Size, Kind, true) : (object)CLASSNAME.Undef; }
        set { if (index >= 0 && index < Length) CLASSNAME.WriteElement(Bytes, Offset + index * Size, Kind, value, true); }
    }
    public object ReadKey(object key) { return CLASSNAME.ReadProperty(this, key); }
    public object WriteKey(object key, object value) { return CLASSNAME.WriteProperty(this, key, value); }
    public object InvokeKey(string name, object[] arguments) { return CLASSNAME.InvokeMemberValue(this, name, arguments); }
    public System.Dynamic.DynamicMetaObject GetMetaObject(System.Linq.Expressions.Expression expression) { return new CLASSNAMEListMetaObject(expression, this, typeof(CLASSNAMETypedArray)); }
    public bool IsFixedSize { get { return true; } } public bool IsReadOnly { get { return false; } } public bool IsSynchronized { get { return false; } } public object SyncRoot { get { return this; } }
    public int Add(object value) { throw new System.NotSupportedException("Typed array length is fixed"); }
    public void Clear() { throw new System.NotSupportedException("Typed array length is fixed"); }
    public void Insert(int index, object value) { throw new System.NotSupportedException("Typed array length is fixed"); }
    public void Remove(object value) { throw new System.NotSupportedException("Typed array length is fixed"); }
    public void RemoveAt(int index) { throw new System.NotSupportedException("Typed array length is fixed"); }
    public bool Contains(object value) { return IndexOf(value) >= 0; }
    public int IndexOf(object value) { for (int i = 0; i < Length; i++) if (CLASSNAME.StrictEqual(this[i], value)) return i; return -1; }
    public void CopyTo(System.Array array, int index) { for (int i = 0; i < Length; i++) array.SetValue(this[i], index + i); }
    public System.Collections.IEnumerator GetEnumerator() { for (int i = 0; i < Length; i++) yield return this[i]; }
}
internal sealed class CLASSNAMERegExp {
    internal System.Text.RegularExpressions.Regex Regex; internal string Source, Flags; internal bool Global, Sticky;
}
public static partial class CLASSNAME {
    public static CLASSNAMEObject TypedArrayPrototype { get; private set; }
    private static readonly System.Collections.Generic.Dictionary<string, CLASSNAMEObject> typedArrayPrototypes = new System.Collections.Generic.Dictionary<string, CLASSNAMEObject>();
    private static CLASSNAMEObject bufferPrototype, regExpPrototype;
    internal static int ElementSize(string kind) {
        switch (kind) { case "Int8": case "Uint8": case "Uint8Clamped": return 1; case "Int16": case "Uint16": return 2; case "Float64": return 8; default: return 4; }
    }
    internal static object ReadElement(byte[] bytes, int at, string kind, bool little) {
        int size = ElementSize(kind); var raw = new byte[size]; System.Array.Copy(bytes, at, raw, 0, size);
        if (little != System.BitConverter.IsLittleEndian) System.Array.Reverse(raw);
        switch (kind) {
            case "Int8": return (int)(sbyte)raw[0]; case "Uint8": case "Uint8Clamped": return (int)raw[0];
            case "Int16": return (int)System.BitConverter.ToInt16(raw, 0); case "Uint16": return (int)System.BitConverter.ToUInt16(raw, 0);
            case "Int32": return System.BitConverter.ToInt32(raw, 0); case "Uint32": return NormalizeNumber(System.BitConverter.ToUInt32(raw, 0));
            case "Float32": return NormalizeNumber(System.BitConverter.ToSingle(raw, 0)); default: return NormalizeNumber(System.BitConverter.ToDouble(raw, 0));
        }
    }
    internal static void WriteElement(byte[] bytes, int at, string kind, object value, bool little) {
        double number = ToNumber(value); byte[] raw;
        switch (kind) {
            case "Int8": case "Uint8": raw = new[] { (byte)UInt32(number) }; break;
            case "Uint8Clamped": raw = new[] { (byte)(double.IsNaN(number) ? 0 : System.Math.Min(255, System.Math.Max(0, System.Math.Round(number)))) }; break;
            case "Int16": case "Uint16": raw = System.BitConverter.GetBytes((ushort)UInt32(number)); break;
            case "Int32": case "Uint32": raw = System.BitConverter.GetBytes(UInt32(number)); break;
            case "Float32": raw = System.BitConverter.GetBytes((float)number); break;
            default: raw = System.BitConverter.GetBytes(number); break;
        }
        if (little != System.BitConverter.IsLittleEndian) System.Array.Reverse(raw);
        System.Array.Copy(raw, 0, bytes, at, raw.Length);
    }
    public static CLASSNAMEObject NewArrayBuffer(byte[] bytes) { var buffer = new CLASSNAMEObject(bufferPrototype); buffer.Slot = bytes; buffer.PrimitiveTag = "ArrayBuffer"; return buffer; }
    public static CLASSNAMETypedArray NewTypedArray(string kind, CLASSNAMEObject buffer, int offset, int length) { return new CLASSNAMETypedArray(kind, buffer, offset, length); }
    private static byte[] BufferBytes(object value) {
        var record = value as CLASSNAMEObject; var bytes = record == null || record.PrimitiveTag != "ArrayBuffer" ? null : record.Slot as byte[];
        if (bytes == null) throw ThrowError("TypeError", "value is not an ArrayBuffer");
        return bytes;
    }
    private static CLASSNAMETypedArray ThisTyped(object receiver) {
        var typed = receiver as CLASSNAMETypedArray; if (typed == null) throw ThrowError("TypeError", "this is not a typed array"); return typed;
    }
    private static CLASSNAMETypedArray CopyTyped(CLASSNAMETypedArray source) {
        var bytes = new byte[source.Length * source.Size];
        System.Array.Copy(source.Bytes, source.Offset, bytes, 0, bytes.Length);
        return new CLASSNAMETypedArray(source.Kind, NewArrayBuffer(bytes), 0, source.Length);
    }
    private static CLASSNAMEFunction TypedConstructor(object value) {
        if (value is CLASSNAMEFunction ctor && ctor.CanConstruct) return ctor;
        throw ThrowError("TypeError", "TypedArray factory requires a constructor");
    }
    private static CLASSNAMETypedArray ConstructTyped(CLASSNAMEFunction ctor, int length) {
        var view = ThisTyped((object)Construct(ctor, new object[] { length }));
        if (view.Length < length) throw ThrowError("TypeError", "Constructed typed array is too short");
        return view;
    }
    private static void InstallBinary() {
        bufferPrototype = new CLASSNAMEObject();
        var buffer = DefineConstructor("ArrayBuffer", 1, bufferPrototype, (receiver, args, self) => {
            double length = ToInteger(Argument(args, 0)); if (length < 0 || length > 1073741824) throw ThrowError("RangeError", "Invalid array buffer length");
            return NewArrayBuffer(new byte[(int)length]);
        });
        DefineBuiltin(buffer.Properties, "isView", 1, (receiver, args) => Argument(args, 0) is CLASSNAMETypedArray || Argument(args, 0) is CLASSNAMEObject && ((CLASSNAMEObject)args[0]).PrimitiveTag == "DataView");
        DefineGetter(bufferPrototype, "byteLength", receiver => BufferBytes(receiver).Length);
        DefineBuiltin(bufferPrototype, "slice", 2, (receiver, args) => { var bytes = BufferBytes(receiver); int start = ClampIndex(Argument(args, 0), bytes.Length, 0), end = ClampIndex(Argument(args, 1), bytes.Length, bytes.Length); var copy = new byte[System.Math.Max(0, end - start)]; System.Array.Copy(bytes, start, copy, 0, copy.Length); return NewArrayBuffer(copy); });
        TypedArrayPrototype = new CLASSNAMEObject(ObjectPrototype);
        var intrinsic = DefineConstructor(null, 0, TypedArrayPrototype, (r, args, self) => {
            throw ThrowError("TypeError", "TypedArray is an abstract constructor");
        });
        intrinsic.Properties.DefineData("name", "TypedArray", false, false, true);
        DefineBuiltin(intrinsic.Properties, "of", 0, (receiver, args) => {
            var view = ConstructTyped(TypedConstructor(receiver), args.Length);
            for (int i = 0; i < args.Length; i++) view[i] = args[i];
            return view;
        });
        DefineBuiltin(intrinsic.Properties, "from", 1, (receiver, args) => {
            var ctor = TypedConstructor(receiver);
            object source = Argument(args, 0), mapper = Argument(args, 1), thisArg = Argument(args, 2);
            if (!IsUndefined(mapper)) RequireCallable(mapper);
            object method = ReadProperty(source, CollectionIteratorKey);
            if (!IsNullish(method)) source = new CLASSNAMEArray(IteratorValues(source, method));
            int length = IterationLength(source);
            var view = ConstructTyped(ctor, length);
            for (int i = 0; i < length; i++) {
                object item = ReadProperty(source, i);
                view[i] = IsUndefined(mapper) ? item : CallFunction(mapper, thisArg, item, i);
            }
            return view;
        });
        DefineGetter(TypedArrayPrototype, "length", receiver => ThisTyped(receiver).Length);
        DefineGetter(TypedArrayPrototype, CLASSNAMEObject.Key(ReadProperty((object)GlobalValue("Symbol"), "toStringTag")),
            receiver => receiver is CLASSNAMETypedArray a ? (object)(a.Kind + "Array") : Undef);
        foreach (string name in new[] { "at", "entries", "every", "fill", "find", "findIndex", "findLast", "findLastIndex",
            "forEach", "includes", "indexOf", "join", "keys", "lastIndexOf", "reduce", "reduceRight", "reverse", "some", "toLocaleString", "values" }) {
            var method = (CLASSNAMEFunction)ArrayPrototype.ReadKey(name);
            DefineBuiltin(TypedArrayPrototype, name, method.length, (receiver, args) => CallFunction(method, ThisTyped(receiver), args));
        }
        TypedArrayPrototype.DefineHidden("toString", ArrayPrototype.ReadKey("toString"));
        TypedArrayPrototype.DefineHidden(CollectionIteratorKey, TypedArrayPrototype.ReadKey("values"));
        DefineBuiltin(TypedArrayPrototype, "sort", 1, (receiver, args) => {
            var comparer = Argument(args, 0);
            if (!IsUndefined(comparer)) RequireCallable(comparer);
            var view = ThisTyped(receiver);
            StableSort(view, comparer, true);
            return view;
        });
        DefineBuiltin(TypedArrayPrototype, "copyWithin", 2, (receiver, args) => {
            var view = ThisTyped(receiver);
            int target = ClampIndex(Argument(args, 0), view.Length, 0), start = ClampIndex(Argument(args, 1), view.Length, 0);
            int end = ClampIndex(Argument(args, 2), view.Length, view.Length);
            int count = System.Math.Min(end - start, view.Length - target);
            if (count > 0) System.Array.Copy(view.Bytes, view.Offset + start * view.Size, view.Bytes, view.Offset + target * view.Size, count * view.Size);
            return view;
        });
        DefineBuiltin(TypedArrayPrototype, "toReversed", 0, (receiver, args) => {
            var source = ThisTyped(receiver);
            var result = new CLASSNAMETypedArray(source.Kind, NewArrayBuffer(new byte[source.Length * source.Size]), 0, source.Length);
            for (int i = 0; i < source.Length; i++) System.Array.Copy(source.Bytes, source.Offset + i * source.Size,
                result.Bytes, (source.Length - i - 1) * source.Size, source.Size);
            return result;
        });
        DefineBuiltin(TypedArrayPrototype, "toSorted", 1, (receiver, args) => {
            object comparer = Argument(args, 0);
            if (!IsUndefined(comparer)) RequireCallable(comparer);
            var result = CopyTyped(ThisTyped(receiver));
            StableSort(result, comparer, true);
            return result;
        });
        DefineBuiltin(TypedArrayPrototype, "with", 2, (receiver, args) => {
            var source = ThisTyped(receiver);
            double index = ToInteger(Argument(args, 0));
            double value = ToNumber(Argument(args, 1));
            if (index < 0) index += source.Length;
            if (!(index >= 0 && index < source.Length)) throw ThrowError("RangeError", "Typed array index out of range");
            var result = CopyTyped(source);
            result[(int)index] = value;
            return result;
        });
        foreach (string name in new[] { "map", "filter" }) {
            object method = ArrayPrototype.ReadKey(name);
            DefineBuiltin(TypedArrayPrototype, name, 1, (receiver, args) => {
                var typed = ThisTyped(receiver);
                object result = CallFunction(method, typed, args);
                return Construct(typedArrayPrototypes[typed.Kind].ReadKey("constructor"), new[] { result });
            });
        }
        DefineGetter(TypedArrayPrototype, "buffer", receiver => ThisTyped(receiver).Buffer);
        DefineGetter(TypedArrayPrototype, "byteLength", receiver => ThisTyped(receiver).Length * ThisTyped(receiver).Size);
        DefineGetter(TypedArrayPrototype, "byteOffset", receiver => ThisTyped(receiver).Offset);
        DefineBuiltin(TypedArrayPrototype, "set", 1, (receiver, args) => {
            var typed = ThisTyped(receiver);
            double offset = ToInteger(Argument(args, 1));
            if (offset < 0) throw ThrowError("RangeError", "offset is out of bounds");
            var source = ListView(Argument(args, 0));
            if (offset > typed.Length - source.Count) throw ThrowError("RangeError", "offset is out of bounds");
            var values = new object[source.Count];
            source.CopyTo(values, 0);
            for (int i = 0; i < values.Length; i++) typed[(int)offset + i] = values[i];
            return Undef;
        });
        DefineBuiltin(TypedArrayPrototype, "subarray", 2, (receiver, args) => { var typed = ThisTyped(receiver); int start = ClampIndex(Argument(args, 0), typed.Length, 0), end = ClampIndex(Argument(args, 1), typed.Length, typed.Length); return new CLASSNAMETypedArray(typed.Kind, typed.Buffer, typed.Offset + start * typed.Size, System.Math.Max(0, end - start)); });
        DefineBuiltin(TypedArrayPrototype, "slice", 2, (receiver, args) => { var typed = ThisTyped(receiver); int start = ClampIndex(Argument(args, 0), typed.Length, 0), end = ClampIndex(Argument(args, 1), typed.Length, typed.Length); int count = System.Math.Max(0, end - start); var copy = new byte[count * typed.Size]; System.Array.Copy(typed.Bytes, typed.Offset + start * typed.Size, copy, 0, copy.Length); return new CLASSNAMETypedArray(typed.Kind, NewArrayBuffer(copy), 0, count); });
        foreach (string kind in new[] { "Int8", "Uint8", "Uint8Clamped", "Int16", "Uint16", "Int32", "Uint32", "Float32", "Float64" }) {
            string element = kind; int size = ElementSize(kind);
            var prototype = new CLASSNAMEObject(TypedArrayPrototype);
            typedArrayPrototypes[element] = prototype;
            prototype.DefineData("BYTES_PER_ELEMENT", size, false, false, false);
            var ctor = DefineConstructor(kind + "Array", 3, prototype, (receiver, args, self) => {
                if (Constructed(receiver, prototype) == null) throw ThrowError("TypeError", "Typed array constructor requires new");
                object first = Argument(args, 0);
                var record = first as CLASSNAMEObject;
                if (record != null && record.PrimitiveTag == "ArrayBuffer") {
                    var bytes = BufferBytes(first);
                    double byteOffset = ToInteger(Argument(args, 1));
                    if (byteOffset < 0 || byteOffset > bytes.Length || byteOffset % size != 0) throw ThrowError("RangeError", "Start offset is outside the bounds of the buffer");
                    int offset = (int)byteOffset;
                    if (IsUndefined(Argument(args, 2)) && (bytes.Length - offset) % size != 0) throw ThrowError("RangeError", "Unaligned buffer length");
                    double countElements = IsUndefined(Argument(args, 2)) ? (bytes.Length - offset) / size : ToInteger(args[2]);
                    if (countElements < 0 || countElements > (bytes.Length - offset) / size) throw ThrowError("RangeError", "Invalid typed array length");
                    int length = (int)countElements;
                    return new CLASSNAMETypedArray(element, record, offset, length);
                }
                if (IsObject(first)) {
                    object method = first is CLASSNAMETypedArray ? Undef : ReadProperty(first, CollectionIteratorKey);
                    var source = IsNullish(method) ? ListView(first) : new CLASSNAMEArray(IteratorValues(first, method));
                    if ((long)source.Count * size > 1073741824) throw ThrowError("RangeError", "Invalid typed array length");
                    var typed = new CLASSNAMETypedArray(element, NewArrayBuffer(new byte[source.Count * size]), 0, source.Count);
                    for (int i = 0; i < source.Count; i++) typed[i] = source[i];
                    return typed;
                }
                double count = IsUndefined(first) ? 0 : ToInteger(first); if (count < 0 || count * size > 1073741824) throw ThrowError("RangeError", "Invalid typed array length");
                return new CLASSNAMETypedArray(element, NewArrayBuffer(new byte[(int)count * size]), 0, (int)count);
            });
            ctor.PrototypeParent = intrinsic; ctor.PrototypeWasSet = true;
            ctor.Properties.DefineData("BYTES_PER_ELEMENT", size, false, false, false);
        }
        var viewPrototype = new CLASSNAMEObject();
        DefineConstructor("DataView", 3, viewPrototype, (receiver, args, self) => {
            var target = Constructed(receiver, viewPrototype); if (target == null) throw ThrowError("TypeError", "Constructor DataView requires 'new'");
            var bytes = BufferBytes(Argument(args, 0)); int offset = (int)ToInteger(Argument(args, 1));
            int length = IsUndefined(Argument(args, 2)) ? bytes.Length - offset : (int)ToInteger(args[2]);
            if (offset < 0 || length < 0 || offset + length > bytes.Length) throw ThrowError("RangeError", "Invalid DataView range");
            target.Slot = new CLASSNAMETypedArray("Uint8", (CLASSNAMEObject)args[0], offset, length); target.PrimitiveTag = "DataView"; return target;
        });
        System.Func<object, CLASSNAMETypedArray> view = receiver => { var record = receiver as CLASSNAMEObject; var slot = record == null || record.PrimitiveTag != "DataView" ? null : record.Slot as CLASSNAMETypedArray; if (slot == null) throw ThrowError("TypeError", "this is not a DataView"); return slot; };
        DefineGetter(viewPrototype, "buffer", receiver => view(receiver).Buffer);
        DefineGetter(viewPrototype, "byteLength", receiver => view(receiver).Length);
        DefineGetter(viewPrototype, "byteOffset", receiver => view(receiver).Offset);
        foreach (string kind in new[] { "Int8", "Uint8", "Int16", "Uint16", "Int32", "Uint32", "Float32", "Float64" }) {
            string element = kind; int size = ElementSize(kind);
            DefineBuiltin(viewPrototype, "get" + kind, 1, (receiver, args) => { var slot = view(receiver); int at = (int)ToInteger(Argument(args, 0)); if (at < 0 || at + size > slot.Length) throw ThrowError("RangeError", "Offset is outside the bounds of the DataView"); return ReadElement(slot.Bytes, slot.Offset + at, element, Truth(Argument(args, 1))); });
            DefineBuiltin(viewPrototype, "set" + kind, 2, (receiver, args) => { var slot = view(receiver); int at = (int)ToInteger(Argument(args, 0)); if (at < 0 || at + size > slot.Length) throw ThrowError("RangeError", "Offset is outside the bounds of the DataView"); WriteElement(slot.Bytes, slot.Offset + at, element, Argument(args, 1), Truth(Argument(args, 2))); return Undef; });
        }
    }

    // ---- regular expressions
    private static string TranslatePattern(string source, bool multiline) {
        var text = new System.Text.StringBuilder(); bool inClass = false;
        for (int i = 0; i < source.Length; i++) {
            char c = source[i];
            if (c == '\\' && i + 1 < source.Length) { text.Append(c).Append(source[++i]); continue; }
            if (inClass) { if (c == ']') inClass = false; text.Append(c); continue; }
            if (c == '[') {
                if (i + 2 < source.Length && source[i + 1] == '^' && source[i + 2] == ']') { text.Append(@"[\s\S]"); i += 2; continue; }
                if (i + 1 < source.Length && source[i + 1] == ']') { text.Append("(?!)"); i++; continue; }
                inClass = true; text.Append(c); continue;
            }
            if (c == '$' && !multiline) { text.Append(@"(?![\s\S])"); continue; }
            text.Append(c);
        }
        return text.ToString();
    }
    internal static CLASSNAMERegExp NewRegExp(string source, string flags) {
        foreach (char flag in flags) if ("dgimsuy".IndexOf(flag) < 0) throw ThrowError("SyntaxError", "Invalid regular expression flags");
        bool ignoreCase = flags.IndexOf('i') >= 0, multiline = flags.IndexOf('m') >= 0, dotAll = flags.IndexOf('s') >= 0;
        var options = System.Text.RegularExpressions.RegexOptions.CultureInvariant;
        if (ignoreCase) options |= System.Text.RegularExpressions.RegexOptions.IgnoreCase;
        if (multiline) options |= System.Text.RegularExpressions.RegexOptions.Multiline;
        if (dotAll) options |= System.Text.RegularExpressions.RegexOptions.Singleline;
        string pattern = TranslatePattern(source, multiline); System.Text.RegularExpressions.Regex regex;
        try {
            // ECMAScript mode keeps \d, \w and \s on the source ASCII classes when the pattern allows it.
            if (dotAll || pattern.IndexOf("(?<", System.StringComparison.Ordinal) >= 0 || pattern.IndexOf("\\p", System.StringComparison.Ordinal) >= 0) regex = new System.Text.RegularExpressions.Regex(pattern, options);
            else try { regex = new System.Text.RegularExpressions.Regex(pattern, (options & ~System.Text.RegularExpressions.RegexOptions.CultureInvariant) | System.Text.RegularExpressions.RegexOptions.ECMAScript); }
                catch (System.ArgumentException) { regex = new System.Text.RegularExpressions.Regex(pattern, options); }
        } catch (System.ArgumentException error) { throw ThrowError("SyntaxError", "Invalid regular expression: /" + source + "/: " + error.Message); }
        return new CLASSNAMERegExp { Regex = regex, Source = source, Flags = flags, Global = flags.IndexOf('g') >= 0, Sticky = flags.IndexOf('y') >= 0 };
    }
    public static dynamic RegExp(string source, string flags) {
        var record = new CLASSNAMEObject(regExpPrototype); record.Slot = NewRegExp(source, flags); record.PrimitiveTag = "RegExp";
        record.DefineData("lastIndex", 0, true, false, false); return record;
    }
    internal static CLASSNAMERegExp RegExpOf(object value) { var record = value as CLASSNAMEObject; return record == null ? null : record.Slot as CLASSNAMERegExp; }
    private static object MatchResult(System.Text.RegularExpressions.Match match, string input) {
        var result = new CLASSNAMEArray();
        for (int i = 0; i < match.Groups.Count; i++) result.Add(match.Groups[i].Success ? match.Groups[i].Value : (object)Undef);
        result.Extra = new CLASSNAMEObject(null); result.Extra.DefineData("index", match.Index, true, true, true); result.Extra.DefineData("input", input, true, true, true);
        return result;
    }
    private static object RegExpExec(CLASSNAMERegExp pattern, CLASSNAMEObject owner, string input) {
        bool tracked = owner != null && (pattern.Global || pattern.Sticky); int from = 0;
        if (tracked) { double last = ToInteger(owner.ReadKey("lastIndex")); if (last > input.Length) { owner.WriteKey("lastIndex", 0); return null; } from = (int)System.Math.Max(0, last); }
        var match = pattern.Regex.Match(input, from);
        if (!match.Success || pattern.Sticky && match.Index != from) { if (tracked) owner.WriteKey("lastIndex", 0); return null; }
        if (tracked) owner.WriteKey("lastIndex", match.Index + match.Length);
        return MatchResult(match, input);
    }
    private static string Expand(string template, System.Text.RegularExpressions.Match match, string input) {
        var text = new System.Text.StringBuilder();
        for (int i = 0; i < template.Length; i++) {
            char c = template[i];
            if (c != '$' || i + 1 >= template.Length) { text.Append(c); continue; }
            char next = template[i + 1];
            if (next == '$') { text.Append('$'); i++; }
            else if (next == '&') { text.Append(match.Value); i++; }
            else if (next == '`') { text.Append(input, 0, match.Index); i++; }
            else if (next == '\'') { text.Append(input, match.Index + match.Length, input.Length - match.Index - match.Length); i++; }
            else if (next >= '0' && next <= '9') {
                int group = next - '0', used = 1;
                if (i + 2 < template.Length && template[i + 2] >= '0' && template[i + 2] <= '9' && group * 10 + template[i + 2] - '0' < match.Groups.Count) { group = group * 10 + template[i + 2] - '0'; used = 2; }
                if (group >= 1 && group < match.Groups.Count) { text.Append(match.Groups[group].Value); i += used; } else text.Append(c);
            }
            else if (next == '<') { int close = template.IndexOf('>', i + 2); if (close < 0) { text.Append(c); continue; } text.Append(match.Groups[template.Substring(i + 2, close - i - 2)].Value); i = close; }
            else text.Append(c);
        }
        return text.ToString();
    }
    private static string ReplaceText(string input, object search, object replacement, bool all) {
        var pattern = RegExpOf(search); bool callable = IsCallable(replacement); string template = callable ? null : ToStringValue(replacement);
        if (pattern == null) {
            string find = ToStringValue(search); var text = new System.Text.StringBuilder(); int from = 0;
            while (true) {
                int at = input.IndexOf(find, from, System.StringComparison.Ordinal);
                if (at < 0 || find.Length == 0 && at > input.Length) break;
                text.Append(input, from, at - from);
                text.Append(callable ? ToStringValue(CallFunction(replacement, Undef, find, at, input)) : template.Replace("$$", "\u0001").Replace("$&", find).Replace("\u0001", "$"));
                from = at + find.Length;
                if (!all) break;
                if (find.Length == 0) { if (at >= input.Length) break; text.Append(input[at]); from = at + 1; }
            }
            return text.Append(input, System.Math.Min(from, input.Length), input.Length - System.Math.Min(from, input.Length)).ToString();
        }
        if (all && !pattern.Global) throw ThrowError("TypeError", "replaceAll must be called with a global RegExp");
        var owner = search as CLASSNAMEObject;
        if (pattern.Global) owner.WriteKey("lastIndex", 0);
        System.Text.RegularExpressions.MatchEvaluator evaluator = match => {
            if (!callable) return Expand(template, match, input);
            var args = new object[match.Groups.Count + 2];
            for (int i = 0; i < match.Groups.Count; i++) args[i] = match.Groups[i].Success ? match.Groups[i].Value : (object)Undef;
            args[match.Groups.Count] = match.Index; args[match.Groups.Count + 1] = input;
            return ToStringValue(CallFunction(replacement, Undef, args));
        };
        return pattern.Global ? pattern.Regex.Replace(input, evaluator) : pattern.Regex.Replace(input, evaluator, 1);
    }
    private static void InstallRegExp() {
        regExpPrototype = new CLASSNAMEObject();
        DefineConstructor("RegExp", 2, regExpPrototype, (receiver, args, self) => {
            var existing = RegExpOf(Argument(args, 0));
            string source = existing != null ? existing.Source : IsUndefined(Argument(args, 0)) ? "(?:)" : ToStringValue(args[0]);
            string flags = !IsUndefined(Argument(args, 1)) ? ToStringValue(args[1]) : existing != null ? existing.Flags : "";
            return RegExp(source, flags);
        });
        System.Func<object, CLASSNAMERegExp> self = receiver => { var pattern = RegExpOf(receiver); if (pattern == null) throw ThrowError("TypeError", "this is not a RegExp"); return pattern; };
        DefineBuiltin(regExpPrototype, "exec", 1, (receiver, args) => RegExpExec(self(receiver), (CLASSNAMEObject)receiver, ToStringValue(Argument(args, 0))));
        DefineBuiltin(regExpPrototype, "test", 1, (receiver, args) => RegExpExec(self(receiver), (CLASSNAMEObject)receiver, ToStringValue(Argument(args, 0))) != null);
        DefineBuiltin(regExpPrototype, "toString", 0, (receiver, args) => "/" + self(receiver).Source + "/" + self(receiver).Flags);
        DefineGetter(regExpPrototype, "source", receiver => self(receiver).Source);
        DefineGetter(regExpPrototype, "flags", receiver => self(receiver).Flags);
        DefineGetter(regExpPrototype, "global", receiver => self(receiver).Global);
        DefineGetter(regExpPrototype, "ignoreCase", receiver => self(receiver).Flags.IndexOf('i') >= 0);
        DefineGetter(regExpPrototype, "multiline", receiver => self(receiver).Flags.IndexOf('m') >= 0);
        DefineGetter(regExpPrototype, "sticky", receiver => self(receiver).Sticky);
    }

    // ---- console, Reflect and URI helpers
    public static string Inspect(object value) {
        if (value is string) return (string)value;
        if (value is CLASSNAMEFunction) return "[Function]";
        var record = value as CLASSNAMEObject;
        if (record != null && record.HasPrototype(ErrorPrototype)) { object stack = record.ReadKey("stack"); return IsUndefined(stack) ? DescribeThrown(value) : ToStringValue(stack); }
        if (record != null && record.Slot is CLASSNAMEDate || record != null && record.Slot is CLASSNAMERegExp) return ToStringValue(value);
        if (IsSourceValue(value)) { try { var text = Stringify(new CLASSNAMEObject(), "", value, Undef, null, "", "", new System.Collections.Generic.List<object>()); return text ?? "undefined"; } catch (System.Exception) { return value is System.Collections.IList ? "[Array]" : "[Object]"; } }
        if (value is CLASSNAMESymbol) return value.ToString();
        return ToStringValue(value);
    }
    public static void Report(string level, object[] values) {
        var parts = new string[values.Length]; for (int i = 0; i < values.Length; i++) parts[i] = Inspect(values[i]);
        LogSink(level, string.Join(" ", parts));
    }
    private static string Unreserved(string text, string keep) {
        var result = new System.Text.StringBuilder();
        foreach (byte b in System.Text.Encoding.UTF8.GetBytes(text)) {
            char c = (char)b;
            if (b < 0x80 && (char.IsLetterOrDigit(c) || keep.IndexOf(c) >= 0)) result.Append(c); else result.Append('%').Append(b.ToString("X2", System.Globalization.CultureInfo.InvariantCulture));
        }
        return result.ToString();
    }
    private static string Unescape(string text, string keepEncoded) {
        var bytes = new System.Collections.Generic.List<byte>(); var result = new System.Text.StringBuilder();
        System.Action flush = () => { if (bytes.Count > 0) { result.Append(new System.Text.UTF8Encoding(false, true).GetString(bytes.ToArray())); bytes.Clear(); } };
        try {
            for (int i = 0; i < text.Length; i++) {
                int code;
                if (text[i] == '%' && i + 2 < text.Length && int.TryParse(text.Substring(i + 1, 2), System.Globalization.NumberStyles.AllowHexSpecifier, System.Globalization.CultureInfo.InvariantCulture, out code)) {
                    if (code < 0x80 && keepEncoded.IndexOf((char)code) >= 0) { flush(); result.Append(text, i, 3); } else bytes.Add((byte)code);
                    i += 2; continue;
                }
                if (text[i] == '%') throw ThrowError("URIError", "URI malformed");
                flush(); result.Append(text[i]);
            }
            flush();
        } catch (System.ArgumentException) { throw ThrowError("URIError", "URI malformed"); }
        return result.ToString();
    }
    private static void InstallMisc() {
        var console = new CLASSNAMEObject(); GlobalObject.DefineData("console", console, true, false, true);
        foreach (string level in new[] { "log", "info", "debug", "warn", "error", "trace" }) { string sink = level == "trace" ? "debug" : level; DefineBuiltin(console, level, 0, (receiver, args) => { Report(sink, args); return Undef; }); }
        DefineBuiltin(console, "assert", 2, (receiver, args) => { if (!Truth(Argument(args, 0))) { var rest = new object[System.Math.Max(0, args.Length - 1)]; if (rest.Length > 0) System.Array.Copy(args, 1, rest, 0, rest.Length); LogSink("error", "Assertion failed" + (rest.Length > 0 ? ": " : "")); if (rest.Length > 0) Report("error", rest); } return Undef; });
        foreach (string name in new[] { "time", "timeEnd", "group", "groupEnd", "groupCollapsed", "table", "count", "dir" }) DefineBuiltin(console, name, 0, (receiver, args) => Undef);
        DefineBuiltin(GlobalObject, "encodeURIComponent", 1, (receiver, args) => Unreserved(ToStringValue(Argument(args, 0)), "-_.!~*'()"));
        DefineBuiltin(GlobalObject, "encodeURI", 1, (receiver, args) => Unreserved(ToStringValue(Argument(args, 0)), "-_.!~*'();/?:@&=+$,#"));
        DefineBuiltin(GlobalObject, "decodeURIComponent", 1, (receiver, args) => Unescape(ToStringValue(Argument(args, 0)), ""));
        DefineBuiltin(GlobalObject, "decodeURI", 1, (receiver, args) => Unescape(ToStringValue(Argument(args, 0)), ";/?:@&=+$,#"));
        var reflect = new CLASSNAMEObject(); GlobalObject.DefineData("Reflect", reflect, true, false, true);
        DefineBuiltin(reflect, "ownKeys", 1, (receiver, args) => new CLASSNAMEArray(AllOwnKeys(Argument(args, 0))));
        DefineBuiltin(reflect, "has", 2, (receiver, args) => HasProperty(Argument(args, 0), Argument(args, 1)));
        DefineBuiltin(reflect, "get", 2, (receiver, args) => ReadProperty(Argument(args, 0), Argument(args, 1)));
        DefineBuiltin(reflect, "set", 3, (receiver, args) => { WriteProperty(Argument(args, 0), Argument(args, 1), Argument(args, 2)); return true; });
        DefineBuiltin(reflect, "deleteProperty", 2, (receiver, args) => DeleteProperty(Argument(args, 0), Argument(args, 1)));
        DefineBuiltin(reflect, "getPrototypeOf", 1, (receiver, args) => PrototypeOf(Argument(args, 0)));
        DefineBuiltin(reflect, "apply", 3, (receiver, args) => { var list = ListView(Argument(args, 2)); var values = new object[list.Count]; list.CopyTo(values, 0); return CallFunction(Argument(args, 0), Argument(args, 1), values); });
        DefineBuiltin(reflect, "construct", 2, (receiver, args) => {
            object target = Argument(args, 0), newTarget = args.Length < 3 ? target : args[2];
            var fn = target as CLASSNAMEFunction;
            var constructor = newTarget as CLASSNAMEFunction;
            if (!(fn != null ? fn.CanConstruct : target is ICLASSNAMEConstructor) ||
                !(constructor != null ? constructor.CanConstruct : newTarget is ICLASSNAMEConstructor))
                throw ThrowError("TypeError", "Reflect.construct requires constructors");
            if (!IsObject(Argument(args, 1))) throw ThrowError("TypeError", "Reflect.construct requires an argument list");
            var list = ListView(args[1]); var values = new object[list.Count]; list.CopyTo(values, 0);
            if (ReferenceEquals(target, newTarget)) return Construct(target, values);
            if (fn != null && constructor != null) return fn.ConstructWith(values, constructor);
            throw new System.NotSupportedException("Unrelated native newTarget requires an instance adapter");
        });
    }
}
#if UNITY_5_3_OR_NEWER
// Add this component once to drive source timers and promise jobs from the Unity player loop.
public sealed class CLASSNAMEDriver : UnityEngine.MonoBehaviour {
    private void Awake() {
        CLASSNAME.LogSink = (level, text) => {
            if (level == "error") UnityEngine.Debug.LogError(text); else if (level == "warn") UnityEngine.Debug.LogWarning(text); else UnityEngine.Debug.Log(text);
        };
    }
    private void Update() { CLASSNAME.Tick(UnityEngine.Time.unscaledDeltaTime * 1000.0); }
}
#endif
'''
