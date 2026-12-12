"""Small CLR expression adapters. No parser, source evaluator or JS engine."""


def source(namespace, class_name):
    from grea.recovery.code.js.code_draft_objects import template
    from grea.recovery.code.js.code_draft_globals import template as globals_template
    return ('''// GREA generated expression adapters; not recovered game methods.
namespace NAMESPACE {
public static partial class CLASSNAME {
    public sealed class UndefinedValue { internal UndefinedValue() {} public override string ToString() { return "undefined"; } }
    public static readonly dynamic Undefined = new UndefinedValue();
    public static bool IsUndefined(object value) { return value is UndefinedValue; }
    public static bool IsNullish(object value) { return object.ReferenceEquals(value,null) || IsUndefined(value); }
    public static bool Truth(object value) {
        if (IsNullish(value)) return false;
        if (value is bool) return (bool)value;
        if (value is string) return ((string)value).Length != 0;
        if (value is double) { double n = (double)value; return n != 0 && !double.IsNaN(n); }
        if (value is float) { float n = (float)value; return n != 0 && !float.IsNaN(n); }
        if (value is sbyte) return (sbyte)value != 0;
        if (value is byte) return (byte)value != 0;
        if (value is short) return (short)value != 0;
        if (value is ushort) return (ushort)value != 0;
        if (value is int) return (int)value != 0;
        if (value is uint) return (uint)value != 0;
        if (value is long) return (long)value != 0;
        if (value is ulong) return (ulong)value != 0;
        if (value is decimal) return (decimal)value != 0;
        // JS objects are truthy, including empty collections. Do not call user
        // equality/bool operators (notably UnityEngine.Object's fake-null).
        return true;
    }
    private static bool IsNumber(object value) {
        return value is sbyte || value is byte || value is short || value is ushort || value is int || value is uint
            || value is long || value is ulong || value is float || value is double || value is decimal;
    }
    public static bool StrictEqual(object left,object right) {
        if(IsUndefined(left))return IsUndefined(right);
        if(IsNumber(left) && IsNumber(right)) return System.Convert.ToDouble(left)==System.Convert.ToDouble(right);
        if(left is string && right is string) return string.Equals((string)left,(string)right,System.StringComparison.Ordinal);
        if(left is bool && right is bool) return (bool)left==(bool)right;
        return object.ReferenceEquals(left,right);
    }
    public static string TypeOf(object value) {
        if(IsUndefined(value))return "undefined";
        if(value is bool)return "boolean";
        if(value is string)return "string";
        if(IsNumber(value))return "number";
        if(value is CLASSNAMEFunction || value is System.Delegate)return "function";
        if(value is CLASSNAMESymbol)return "symbol";
        return "object";
    }
    public static bool LooseEqual(object left,object right) {
        if(IsNullish(left) && IsNullish(right))return true;
        if(IsNullish(left) || IsNullish(right))return false;
        if(left is bool)return LooseEqual((bool)left?1:0,right);
        if(right is bool)return LooseEqual(left,(bool)right?1:0);
        if(IsNumber(left) && right is string)return System.Convert.ToDouble(left)==StringNumber((string)right);
        if(left is string && IsNumber(right))return StringNumber((string)left)==System.Convert.ToDouble(right);
        if(IsObject(left) != IsObject(right)) {
            if(!IsSourceValue(IsObject(left)?left:right))return false;
            return IsObject(left)?LooseEqual(ToPrimitive(left,"default"),right):LooseEqual(left,ToPrimitive(right,"default"));
        }
        return StrictEqual(left,right);
    }
    private static bool IsSourceSpace(char c) {
        return (c>=9 && c<=13) || c==32 || c==160 || c==0x1680 || (c>=0x2000 && c<=0x200a)
            || c==0x2028 || c==0x2029 || c==0x202f || c==0x205f || c==0x3000 || c==0xfeff;
    }
    public static double PrimitiveNumber(object value) {
        if(IsUndefined(value))return double.NaN;
        if(object.ReferenceEquals(value,null))return 0;
        if(value is bool)return (bool)value?1:0;
        if(IsNumber(value))return System.Convert.ToDouble(value);
        if(value is string)return StringNumber((string)value);
        if(value is char)return StringNumber(value.ToString());
        if(IsSourceValue(value))return PrimitiveNumber(ToPrimitive(value,"number"));
        if(value is CLASSNAMESymbol)throw ThrowError("TypeError","Cannot convert a Symbol value to a number");
        throw new System.NotSupportedException("Source numeric object-to-primitive conversion requires a recovered contract");
    }
    public static uint UInt32(object value) {
        double n=PrimitiveNumber(value);
        if(n==0 || double.IsNaN(n) || double.IsInfinity(n))return 0;
        n=System.Math.Truncate(n)%4294967296.0;
        if(n<0)n+=4294967296.0;
        return (uint)n;
    }
    public static int BitwiseNot(object value) {return ~unchecked((int)UInt32(value));}
    public static dynamic Bitwise(object left,object right,string operation) {
        uint a=UInt32(left),b=UInt32(right);int shift=(int)(b&31);
        switch(operation){
            case "&":return unchecked((int)(a&b));
            case "|":return unchecked((int)(a|b));
            case "^":return unchecked((int)(a^b));
            case "<<":return unchecked((int)a<<shift);
            case ">>":return unchecked((int)a)>>shift;
            case ">>>":return a>>shift;
            default:throw new System.NotSupportedException("Unknown source bitwise operation");
        }
    }
    private static double StringNumber(string text) {
        int start=0,end=text.Length;
        while(start<end && IsSourceSpace(text[start]))start++;
        while(end>start && IsSourceSpace(text[end-1]))end--;
        text=text.Substring(start,end-start);if(text.Length==0)return 0;
        if(text=="Infinity" || text=="+Infinity")return double.PositiveInfinity;
        if(text=="-Infinity")return double.NegativeInfinity;
        if(text.StartsWith("0x",System.StringComparison.OrdinalIgnoreCase)||text.StartsWith("0b",System.StringComparison.OrdinalIgnoreCase)||text.StartsWith("0o",System.StringComparison.OrdinalIgnoreCase))
            throw new System.NotSupportedException("Source radix string coercion contract is unresolved");
        if(!System.Text.RegularExpressions.Regex.IsMatch(text,@"\\A[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?\\z"))return double.NaN;
        double number;
        if(double.TryParse(text,System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out number))
            return number==0 && text.StartsWith("-",System.StringComparison.Ordinal)?System.BitConverter.Int64BitsToDouble(long.MinValue):number;
        throw new System.NotSupportedException("Source decimal overflow requires a verified target numeric contract");
    }
    public static dynamic Length(object value) {
        if(value is string) return ((string)value).Length;
        var record=value as CLASSNAMEObject;if(record != null)return record.ReadKey("length");
        var function=value as CLASSNAMEFunction;if(function != null)return function.length;
        var list=value as System.Collections.IList;if(list != null)return list.Count;
        if(IsNullish(value))throw ThrowError("TypeError","Cannot read properties of "+ToStringValue(value)+" (reading 'length')");
        if(value is bool || IsNumber(value) || value is CLASSNAMESymbol)return Undefined;
        return ((dynamic)value).length;
    }
    public static dynamic And(object left, System.Func<object> right) {
        return Truth(left) ? right() : left;
    }
    public static dynamic Or(object left, System.Func<object> right) {
        return Truth(left) ? left : right();
    }
    public static dynamic Coalesce(object left, System.Func<object> right) {
        return IsNullish(left) ? right() : left;
    }
    public static System.Collections.ICollection OwnKeys(object value) {
        var result=new System.Collections.ArrayList();foreach(object key in AllOwnKeys(value)){var d=OwnDescriptor(value,key);if(d!=null&&d.Enumerable)result.Add(key);}return result;
    }
    public static bool HasOwn(object value,object key) { return OwnDescriptor(value,key)!=null; }
    public static bool HasProperty(object value,object key) {
        if(value is CLASSNAMEObject||value is CLASSNAMEFunction){for(object current=value;current!=null;current=PrototypeOf(current))if(PropertyStore(current).Contains(key))return true;return false;}
        if(value is CLASSNAMETypedArray typed) {
            string name = CLASSNAMEObject.Key(key);
            if (TypedNumericKey(name)) return ArrayIndex(name, out int index) && index < typed.Length;
            return HasOwn(typed,key) || ((CLASSNAMEObject)PrimitivePrototype(typed)).HasProperty(key);
        }
        if(value is CLASSNAMEArray)return HasOwn(value,key) || ArrayPrototype.HasProperty(key);
        return HasOwn(value,key);
    }
    public static System.Collections.ICollection EnumerableKeys(object value) {
        if (IsNullish(value)) return System.Array.Empty<object>();
        var record=value as CLASSNAMEObject;
        return record != null ? record.EnumerableKeys() : OwnKeys(value);
    }
    public static System.Collections.Generic.IEnumerable<object> ForInKeys(object value) {
        var candidates = EnumerableKeys(value);
        foreach (object key in candidates)
            if (HasProperty(value, key)) yield return key;
    }
    public static bool InstanceOf(object value,object constructor) {
        var function=constructor as CLASSNAMEFunction;
        if(function != null) return function.HasInstance(value);
        var host=constructor as ICLASSNAMEConstructor;
        if(host != null) return host.HasInstance(value);
        throw new System.NotSupportedException("Source instanceof requires a recovered constructor contract");
    }
    public static CLASSNAMEObject Arguments(object[] arguments) {
        var result = new CLASSNAMEObject();
        for(int i=0;i<arguments.Length;i++) result.Add(i,arguments[i]);
        result.DefineHidden("length",arguments.Length);
        return result;
    }
    public static dynamic Construct(object value, object[] arguments) {
        var function = value as CLASSNAMEFunction;
        if (function != null) return function.Construct(arguments);
        var host = value as ICLASSNAMEConstructor;
        if (host != null) return host.Construct(arguments);
        throw new System.NotSupportedException("Source constructor has no recovered callable contract");
    }
    public static bool IsObject(object value) {
        return !IsNullish(value) && !(value is string) && !(value is bool) && !value.GetType().IsValueType;
    }
    public static dynamic InvokeKey(object receiver, object key, object[] arguments) {
        string name = CLASSNAMEObject.Key(key);
        if (receiver is System.Collections.IDictionary || receiver is System.Collections.IList)
            return CallFunction((object)Index(receiver, key), receiver, arguments);
        return InvokeMember(receiver, name, arguments);
    }
}
// Source functions with ordinary this, call/apply and exact argument arrays.
// This adapter executes generated CLR delegates; it never evaluates JS source.
public sealed class CLASSNAMEFunction : System.Dynamic.DynamicObject {
    private readonly System.Func<dynamic, object[], CLASSNAMEFunction, dynamic> body;
    private readonly CLASSNAMEObject properties = new CLASSNAMEObject(null);
    internal CLASSNAMEObject Properties { get { return properties; } }
    internal object PrototypeParent;
    internal bool PrototypeWasSet;
    private readonly bool constructible;
    private CLASSNAMEFunction boundTarget;
    private object[] boundPrefix;
    public int length { get; private set; }
    public CLASSNAMEFunction(int arity, System.Func<dynamic, object[], CLASSNAMEFunction, dynamic> body, bool constructible = true) {
        length = arity; this.body = body; this.constructible = constructible;
        properties.DefineData("length",arity,false,false,true);
        if (constructible) {
            var prototype = new CLASSNAMEObject();
            prototype.DefineHidden("constructor",this);
            properties.DefineData("prototype",prototype,true,false,false);
        }
    }
    private System.Func<object, object[], object> nativeCallback;
    public readonly struct CallbackBinding {
        public readonly object Identity;
        readonly CLASSNAMEFunction function;
        public CallbackBinding(object callback) {
            Identity = callback;
            function = callback as CLASSNAMEFunction;
        }
        public object Invoke(object receiver, params object[] args) {
            return function != null ? function.InvokeArray(receiver, args) : CLASSNAME.CallFunction(Identity, receiver, args);
        }
    }
    public bool IsNativeCallback => nativeCallback != null;
    public static CLASSNAMEFunction FromNative(int arity, System.Func<object, object[], object> callback, bool constructible) {
        if (callback == null) throw new System.ArgumentNullException(nameof(callback));
        var function = new CLASSNAMEFunction(arity, (receiver, arguments, self) => callback((object)receiver, arguments), constructible);
        function.nativeCallback = callback;
        return function;
    }
    internal bool CanConstruct => boundTarget != null ? boundTarget.CanConstruct : constructible;
    public object Construct(object[] arguments) { return ConstructWith(arguments, this); }
    internal object ConstructWith(object[] arguments, CLASSNAMEFunction newTarget) {
        if (boundTarget != null) return boundTarget.ConstructWith(Join(boundPrefix,arguments),
            ReferenceEquals(newTarget, this) ? boundTarget : newTarget);
        if (!constructible) throw CLASSNAME.ThrowError("TypeError", "Source function is not constructible");
        object proto=newTarget.ReadProperty("prototype");
        var instance = new CLASSNAMEObject(CLASSNAME.IsObject(proto)?proto:CLASSNAME.ObjectPrototype);
        object result = body(instance,arguments,this);
        return CLASSNAME.IsObject(result) ? result : instance;
    }
    public bool HasInstance(object value) {
        if(boundTarget != null) return boundTarget.HasInstance(value);
        if(!CLASSNAME.IsSourceValue(value))return false;
        object prototype=ReadProperty("prototype");
        if(!CLASSNAME.IsObject(prototype)) throw new System.InvalidOperationException("Source instanceof prototype is not an object");
        if(value is System.Collections.IList && object.ReferenceEquals(prototype,CLASSNAME.ObjectPrototype))return true;
        for(object current=CLASSNAME.PrototypeOf(value);current!=null;current=CLASSNAME.PrototypeOf(current))
            if(object.ReferenceEquals(current,prototype))return true;
        return false;
    }
    private static object[] Join(object[] prefix,object[] suffix) {
        var arguments=new object[prefix.Length+suffix.Length];
        System.Array.Copy(prefix,arguments,prefix.Length);
        System.Array.Copy(suffix,0,arguments,prefix.Length,suffix.Length);
        return arguments;
    }
    public dynamic InvokeArray(object receiver, object[] arguments) {
        return nativeCallback != null ? nativeCallback(receiver, arguments) : body(receiver, arguments, this);
    }
    public override bool TryInvoke(System.Dynamic.InvokeBinder binder, object[] arguments, out object result) {
        result = body(CLASSNAME.Undefined, arguments, this); return true;
    }
    public dynamic call(object receiver, params object[] arguments) {
        return body(receiver, arguments, this);
    }
    public dynamic apply(object receiver, object arguments) {
        if (CLASSNAME.IsNullish(arguments)) return body(receiver, new object[0], this);
        var record = arguments as CLASSNAMEObject;
        if(record != null) {
            object rawLength=record.ReadKey("length");
            double length=CLASSNAME.ToNumber(rawLength);
            if(double.IsNaN(length) || length<0)length=0;
            length=System.Math.Floor(length);
            if(length>int.MaxValue)throw CLASSNAME.ThrowError("RangeError","Too many arguments");
            var array=new object[(int)length];
            for(int i=0;i<array.Length;i++)array[i]=record.ReadKey(i);
            return body(receiver,array,this);
        }
        var list = arguments as System.Collections.IList;
        if (list == null) throw new System.NotSupportedException("Source apply requires a recovered array-like contract");
        var values = new object[list.Count]; list.CopyTo(values, 0);
        return body(receiver, values, this);
    }
    public CLASSNAMEFunction bind(object receiver, params object[] prefix) {
        var result=new CLASSNAMEFunction(System.Math.Max(0, length-prefix.Length),
            (ignored,suffix,self) => body(receiver,Join(prefix,suffix),this), false);
        result.boundTarget=this;result.boundPrefix=prefix;return result;
    }
    public object InvokeUnbound(object[] arguments) { return body(CLASSNAME.Undefined,arguments,this); }
    public object InvokeProperty(string name, object[] arguments) {
        return CLASSNAME.InvokeMemberValue(this,name,arguments);
    }
    public object ReadProperty(string name) { return CLASSNAME.ReadProperty(this,name); }
    public object WriteProperty(string name,object value) { return properties.WriteWithReceiver(name,value,this); }
    public object ReadKey(object key) { return CLASSNAME.ReadProperty(this,key); }
    public object WriteKey(object key, object value) { return properties.WriteWithReceiver(key,value,this); }
    public override System.Dynamic.DynamicMetaObject GetMetaObject(System.Linq.Expressions.Expression expression) {
        return new FunctionMetaObject(expression,this);
    }
    private sealed class FunctionMetaObject : System.Dynamic.DynamicMetaObject {
        public FunctionMetaObject(System.Linq.Expressions.Expression expression, CLASSNAMEFunction value)
            : base(expression,System.Dynamic.BindingRestrictions.Empty,value) { }
        private System.Dynamic.DynamicMetaObject Call(string method, params System.Linq.Expressions.Expression[] arguments) {
            return new System.Dynamic.DynamicMetaObject(System.Linq.Expressions.Expression.Call(
                System.Linq.Expressions.Expression.Convert(Expression,typeof(CLASSNAMEFunction)),
                typeof(CLASSNAMEFunction).GetMethod(method),arguments),
                System.Dynamic.BindingRestrictions.GetTypeRestriction(Expression,typeof(CLASSNAMEFunction)));
        }
        private static System.Linq.Expressions.Expression Arguments(System.Dynamic.DynamicMetaObject[] arguments) {
            var expressions = new System.Linq.Expressions.Expression[arguments.Length];
            for(int i=0;i<arguments.Length;i++) expressions[i]=System.Linq.Expressions.Expression.Convert(arguments[i].Expression,typeof(object));
            return System.Linq.Expressions.Expression.NewArrayInit(typeof(object),expressions);
        }
        public override System.Dynamic.DynamicMetaObject BindGetIndex(System.Dynamic.GetIndexBinder binder, System.Dynamic.DynamicMetaObject[] indices) {
            if (indices.Length != 1) return binder.FallbackGetIndex(this,indices);
            return Call("ReadKey", System.Linq.Expressions.Expression.Convert(indices[0].Expression,typeof(object)));
        }
        public override System.Dynamic.DynamicMetaObject BindSetIndex(System.Dynamic.SetIndexBinder binder, System.Dynamic.DynamicMetaObject[] indices, System.Dynamic.DynamicMetaObject value) {
            if (indices.Length != 1) return binder.FallbackSetIndex(this,indices,value);
            return Call("WriteKey", System.Linq.Expressions.Expression.Convert(indices[0].Expression,typeof(object)),
                System.Linq.Expressions.Expression.Convert(value.Expression,typeof(object)));
        }
        public override System.Dynamic.DynamicMetaObject BindInvoke(System.Dynamic.InvokeBinder binder,System.Dynamic.DynamicMetaObject[] arguments) {
            return Call("InvokeUnbound",Arguments(arguments));
        }
        public override System.Dynamic.DynamicMetaObject BindInvokeMember(System.Dynamic.InvokeMemberBinder binder,System.Dynamic.DynamicMetaObject[] arguments) {
            return Call("InvokeProperty",System.Linq.Expressions.Expression.Constant(binder.Name),Arguments(arguments));
        }
        public override System.Dynamic.DynamicMetaObject BindGetMember(System.Dynamic.GetMemberBinder binder) {
            return Call("ReadProperty",System.Linq.Expressions.Expression.Constant(binder.Name));
        }
        public override System.Dynamic.DynamicMetaObject BindSetMember(System.Dynamic.SetMemberBinder binder,System.Dynamic.DynamicMetaObject value) {
            return Call("WriteProperty",System.Linq.Expressions.Expression.Constant(binder.Name),System.Linq.Expressions.Expression.Convert(value.Expression,typeof(object)));
        }
    }
}
OBJECT_ADAPTERS
GLOBAL_ADAPTERS
}
'''.replace('OBJECT_ADAPTERS',template()).replace('GLOBAL_ADAPTERS',globals_template()).replace('NAMESPACE', namespace).replace('CLASSNAME', class_name)).encode('utf-8')
