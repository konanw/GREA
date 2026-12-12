"""CLR record operations for statically generated source object code.

No source evaluation or engine emulation. Algorithms follow ECMAScript Object
and ordinary property contracts; native/exotic objects remain explicit limits.
"""


def template():
    return r'''
public static partial class CLASSNAME {
    public static readonly CLASSNAMEObject ObjectPrototype;
    public static readonly CLASSNAMEFunction FunctionPrototype;
    public static readonly dynamic ObjectConstructor;
    static CLASSNAME() {
        ObjectPrototype=new CLASSNAMEObject(null);
        FunctionPrototype=new CLASSNAMEFunction(0,(receiver,args,self)=>Undefined,false);
        var ctor=new CLASSNAMEFunction(1,(receiver,args,self)=>IsNullish(Argument(args,0))?new CLASSNAMEObject():BoxObject(Argument(args,0)),true);
        ObjectConstructor=ctor;
        ctor.Properties.DefineData("prototype",ObjectPrototype,false,false,false);
        ObjectPrototype.DefineHidden("constructor",ctor);
        FunctionPrototype.Properties.DefineHidden("call",Builtin(1,(receiver,args)=>{
            var fn=RequireFunction(receiver);var tail=new object[System.Math.Max(0,args.Length-1)];
            if(tail.Length>0)System.Array.Copy(args,1,tail,0,tail.Length);return fn.InvokeArray(Argument(args,0),tail);
        }));
        FunctionPrototype.Properties.DefineHidden("apply",Builtin(2,(receiver,args)=>RequireFunction(receiver).apply(Argument(args,0),Argument(args,1))));
        FunctionPrototype.Properties.DefineHidden("bind",Builtin(1,(receiver,args)=>{
            var tail=new object[System.Math.Max(0,args.Length-1)];if(tail.Length>0)System.Array.Copy(args,1,tail,0,tail.Length);
            return RequireFunction(receiver).bind(Argument(args,0),tail);
        }));
        ObjectPrototype.DefineHidden("hasOwnProperty",Builtin(1,(receiver,args)=>HasOwn(BoxObject(receiver),Argument(args,0))));
        ObjectPrototype.DefineHidden("propertyIsEnumerable",Builtin(1,(receiver,args)=>{
            var desc=OwnDescriptor(BoxObject(receiver),Argument(args,0));return desc!=null&&desc.Enumerable;
        }));
        ObjectPrototype.DefineHidden("isPrototypeOf",Builtin(1,(receiver,args)=>{
            var target=Argument(args,0);var proto=BoxObject(receiver);if(!IsObject(target))return false;
            for(var current=PrototypeOf(target);current!=null;current=PrototypeOf(current))if(object.ReferenceEquals(current,proto))return true;
            return false;
        }));
        ObjectPrototype.DefineHidden("valueOf",Builtin(0,(receiver,args)=>BoxObject(receiver)));
        ObjectPrototype.DefineHidden("toString",Builtin(0,(receiver,args)=>{
            string tag=IsUndefined(receiver)?"Undefined":receiver==null?"Null":receiver is CLASSNAMEFunction?"Function":receiver is System.Collections.IList?"Array":receiver is string?"String":receiver is bool?"Boolean":IsNumber(receiver)?"Number":"Object";
            var box=receiver as CLASSNAMEObject;if(box!=null&&box.PrimitiveTag!=null)tag=box.PrimitiveTag;
            return "[object "+tag+"]";
        }));
        ObjectPrototype.DefineHidden("toLocaleString",Builtin(0,(receiver,args)=>InvokeMember(receiver,"toString",System.Array.Empty<object>())));
        ObjectPrototype.DefineAccessor("__proto__",Builtin(0,(receiver,args)=>{
            if(IsNullish(receiver))throw ThrowError("TypeError","Cannot read prototype of null or undefined");
            return PrototypeOf(receiver);
        }),Builtin(1,(receiver,args)=>{
            if(IsNullish(receiver))throw ThrowError("TypeError","Cannot set prototype of null or undefined");
            object proto=Argument(args,0);
            if(proto!=null&&!IsObject(proto))return Undefined;
            if(!IsObject(receiver))return Undefined;
            RequirePrototype(proto);
            if(object.ReferenceEquals(PrototypeOf(receiver),proto))return Undefined;
            if(object.ReferenceEquals(receiver,ObjectPrototype)||!PropertyStore(receiver).Extensible)
                throw ThrowError("TypeError","Prototype mutation is forbidden");
            for(object current=proto;current!=null;current=PrototypeOf(current))
                if(object.ReferenceEquals(current,receiver))throw ThrowError("TypeError","Cyclic source prototype");
            var fn=receiver as CLASSNAMEFunction;
            if(fn!=null){fn.PrototypeParent=proto;fn.PrototypeWasSet=true;}else PropertyStore(receiver).Prototype=proto;
            return Undefined;
        }));
        SetObjectBuiltin(ctor,"create",2,(receiver,args)=>{
            var proto=Argument(args,0);RequirePrototype(proto);var result=new CLASSNAMEObject(proto);
            if(!IsUndefined(Argument(args,1)))DefineProperties(result,Argument(args,1));return result;
        });
        SetObjectBuiltin(ctor,"defineProperty",3,(receiver,args)=>{
            var target=Argument(args,0);DefineOwn(target,Argument(args,1),DescriptorFrom(Argument(args,2)));return target;
        });
        SetObjectBuiltin(ctor,"defineProperties",2,(receiver,args)=>DefineProperties(Argument(args,0),Argument(args,1)));
        SetObjectBuiltin(ctor,"getOwnPropertyDescriptor",2,(receiver,args)=>DescriptorObject(OwnDescriptor(BoxObject(Argument(args,0)),Argument(args,1))));
        SetObjectBuiltin(ctor,"getOwnPropertyDescriptors",1,(receiver,args)=>{
            var value=BoxObject(Argument(args,0));var result=new CLASSNAMEObject();
            foreach(object key in AllOwnKeys(value))result.Add(key,DescriptorObject(OwnDescriptor(value,key)));return result;
        });
        SetObjectBuiltin(ctor,"getOwnPropertyNames",1,(receiver,args)=>new CLASSNAMEArray(KeyArray(AllOwnKeys(BoxObject(Argument(args,0))))));
        SetObjectBuiltin(ctor,"keys",1,(receiver,args)=>new CLASSNAMEArray(KeyArray(OwnKeys(BoxObject(Argument(args,0))))));
        SetObjectBuiltin(ctor,"values",1,(receiver,args)=>EnumerableValues(Argument(args,0),false));
        SetObjectBuiltin(ctor,"entries",1,(receiver,args)=>EnumerableValues(Argument(args,0),true));
        SetObjectBuiltin(ctor,"assign",2,(receiver,args)=>{
            var target=BoxObject(Argument(args,0));
            for(int i=1;i<args.Length;i++)if(!IsNullish(args[i])){
                var from=BoxObject(args[i]);var keys=KeyArray(AllOwnKeys(from));
                foreach(var key in keys){var descriptor=OwnDescriptor(from,key);if(descriptor!=null&&descriptor.Enumerable)PropertyStore(target).WriteWithReceiver(key,ReadProperty(from,key),target);}
            }
            return target;
        });
        SetObjectBuiltin(ctor,"getPrototypeOf",1,(receiver,args)=>PrototypeOf(BoxObject(Argument(args,0))));
        SetObjectBuiltin(ctor,"setPrototypeOf",2,(receiver,args)=>{
            var target=Argument(args,0);if(IsNullish(target))throw new System.InvalidOperationException("Nullish prototype target");
            var proto=Argument(args,1);RequirePrototype(proto);if(!IsObject(target))return target;
            if(object.ReferenceEquals(PrototypeOf(target),proto))return target;
            if(object.ReferenceEquals(target,ObjectPrototype)||!PropertyStore(target).Extensible)throw new System.InvalidOperationException("Prototype mutation is forbidden");
            for(var current=proto;current!=null;current=PrototypeOf(current))if(object.ReferenceEquals(current,target))throw new System.InvalidOperationException("Cyclic source prototype");
            var fn=target as CLASSNAMEFunction;if(fn!=null){fn.PrototypeParent=proto;fn.PrototypeWasSet=true;}else PropertyStore(target).Prototype=proto;
            return target;
        });
        SetObjectBuiltin(ctor,"is",2,(receiver,args)=>SameValue(Argument(args,0),Argument(args,1)));
        SetObjectBuiltin(ctor,"hasOwn",2,(receiver,args)=>HasOwn(BoxObject(Argument(args,0)),Argument(args,1)));
        SetObjectBuiltin(ctor,"preventExtensions",1,(receiver,args)=>{
            var target=Argument(args,0);if(target is CLASSNAMEArray array && array.Frozen)return target;
            if(IsObject(target))PropertyStore(target).Extensible=false;return target;
        });
        SetObjectBuiltin(ctor,"isExtensible",1,(receiver,args)=>{
            var target=Argument(args,0);if(target is CLASSNAMEArray array)return !array.Frozen;
            return IsObject(target)&&PropertyStore(target).Extensible;
        });
        foreach(string mode in new[]{"freeze","seal"}){
            string operation=mode;SetObjectBuiltin(ctor,mode,1,(receiver,args)=>{
                var target=Argument(args,0);if(!IsObject(target))return target;
                if(operation=="freeze" && target is CLASSNAMEArray array){
                    array.Frozen=true;
                    if(array.Extra!=null){array.Extra.Extensible=false;foreach(object key in array.Extra.AllKeys){var d=array.Extra.Own(key);d.Configurable=false;if(!d.Accessor)d.Writable=false;}}
                    return target;
                }
                if(target is CLASSNAMEArray sealedArray && sealedArray.Frozen)return target;
                var store=PropertyStore(target);store.Extensible=false;
                foreach(object key in store.AllKeys){var descriptor=store.Own(key);descriptor.Configurable=false;if(operation=="freeze"&&!descriptor.Accessor)descriptor.Writable=false;}
                return target;
            });
        }
        foreach(string mode in new[]{"isFrozen","isSealed"}){
            string operation=mode;SetObjectBuiltin(ctor,mode,1,(receiver,args)=>{
                var target=Argument(args,0);if(!IsObject(target))return true;
                if(target is CLASSNAMEArray array)return array.Frozen;
                var store=PropertyStore(target);if(store.Extensible)return false;
                foreach(object key in store.AllKeys){var d=store.Own(key);if(d.Configurable||operation=="isFrozen"&&!d.Accessor&&d.Writable)return false;}
                return true;
            });
        }
        InstallGlobals();
    }
    private static object Argument(object[] args,int index){return args.Length>index?args[index]:(object)Undefined;}
    private static CLASSNAMEFunction RequireFunction(object value){var fn=value as CLASSNAMEFunction;if(fn==null)throw new System.InvalidOperationException("Source receiver is not callable");return fn;}
    private static CLASSNAMEFunction Builtin(int arity,System.Func<object,object[],object> body){return new CLASSNAMEFunction(arity,(receiver,args,self)=>body((object)receiver,args),false);}
    private static void SetObjectBuiltin(CLASSNAMEFunction ctor,string name,int arity,System.Func<object,object[],object> body){ctor.Properties.DefineHidden(name,Builtin(arity,body));}
    internal static void RequirePrototype(object value){if(value!=null&&!(value is CLASSNAMEObject)&&!(value is CLASSNAMEFunction))throw new System.NotSupportedException("Native/exotic prototype requires a verified target contract");}
    internal static bool TypedNumericKey(string name) {
        return name == "-0" || double.TryParse(name, System.Globalization.NumberStyles.Float,
            System.Globalization.CultureInfo.InvariantCulture, out double number) && NumberToString(number) == name;
    }
    private static void DefineOwn(object target, object key, CLASSNAMEProperty descriptor) {
        string name = CLASSNAMEObject.Key(key);
        if (target is CLASSNAMETypedArray view && TypedNumericKey(name)) {
            if (!ArrayIndex(name, out int index) || index >= view.Length || descriptor.Accessor ||
                descriptor.Present.Contains("writable") && !descriptor.Writable ||
                descriptor.Present.Contains("enumerable") && !descriptor.Enumerable ||
                descriptor.Present.Contains("configurable") && !descriptor.Configurable)
                throw ThrowError("TypeError", "Invalid typed array index descriptor");
            if (descriptor.Present.Contains("value")) view[index] = descriptor.Value;
            return;
        }
        PropertyStore(target).Define(name,descriptor);
    }
    internal static CLASSNAMEObject PropertyStore(object value){
        if (value is CLASSNAMETypedArray typed) return typed.Properties;
        var record=value as CLASSNAMEObject;if(record!=null)return record;var fn=value as CLASSNAMEFunction;if(fn!=null)return fn.Properties;
        throw new System.NotSupportedException("Native/exotic property mutation requires a verified target contract");
    }
    internal static object PrototypeOf(object value){
        var record=value as CLASSNAMEObject;if(record!=null)return record.Prototype;var fn=value as CLASSNAMEFunction;
        if(fn!=null)return fn.PrototypeWasSet?fn.PrototypeParent:object.ReferenceEquals(fn,FunctionPrototype)?(object)ObjectPrototype:FunctionPrototype;
        var primitive=PrimitivePrototype(value);if(primitive!=null)return primitive;
        throw new System.NotSupportedException("Native/exotic prototype requires a verified target contract");
    }
    internal static object BoxObject(object value){
        if(IsNullish(value))throw new System.InvalidOperationException("Source ToObject rejects null and undefined");
        if(IsObject(value))return value;
        var result=new CLASSNAMEObject();
        if(value is string){result.PrimitiveTag="String";string text=(string)value;for(int i=0;i<text.Length;i++)result.DefineData(i.ToString(System.Globalization.CultureInfo.InvariantCulture),text[i].ToString(),false,true,false);result.DefineData("length",text.Length,false,false,false);return result;}
        if(value is bool||IsNumber(value)){result.PrimitiveTag=value is bool?"Boolean":"Number";return result;}
        throw new System.NotSupportedException("Source primitive boxing contract is unresolved");
    }
    internal static bool SameValue(object left,object right){
        if(IsNumber(left)&&IsNumber(right)){double a=System.Convert.ToDouble(left),b=System.Convert.ToDouble(right);if(double.IsNaN(a)&&double.IsNaN(b))return true;if(a==0&&b==0)return 1/a==1/b;return a==b;}
        return StrictEqual(left,right);
    }
    private static object[] KeyArray(System.Collections.ICollection keys){var result=new object[keys.Count];keys.CopyTo(result,0);return result;}
    internal static System.Collections.ICollection AllOwnKeys(object value){
        if(value is CLASSNAMEObject||value is CLASSNAMEFunction)return PropertyStore(value).AllKeys;
        var dict=value as System.Collections.IDictionary;if(dict!=null)return dict.Keys;
        var list=value as System.Collections.IList;if(list!=null){var keys=new System.Collections.ArrayList();for(int i=0;i<list.Count;i++)if(OwnIndex(list,i))keys.Add(i.ToString(System.Globalization.CultureInfo.InvariantCulture));if (value is CLASSNAMETypedArray typed) {
                if (typed.Extra != null) keys.AddRange(typed.Extra.AllKeys);
                return keys;
            }
            keys.Add("length");
            var array=value as CLASSNAMEArray;if(array!=null&&array.Extra!=null)keys.AddRange(array.Extra.AllKeys);return keys;}
        var text=value as string;if(text!=null){var keys=new System.Collections.ArrayList();for(int i=0;i<text.Length;i++)keys.Add(i.ToString(System.Globalization.CultureInfo.InvariantCulture));keys.Add("length");return keys;}
        if(value is bool||IsNumber(value)||value is CLASSNAMESymbol)return new System.Collections.ArrayList();
        throw new System.NotSupportedException("Native/exotic own properties require a verified target contract");
    }
    internal static CLASSNAMEProperty OwnDescriptor(object value,object key){
        string name=CLASSNAMEObject.Key(key);
        if(value is CLASSNAMEObject||value is CLASSNAMEFunction)return PropertyStore(value).Own(name);
        var dict=value as System.Collections.IDictionary;if(dict!=null)return dict.Contains(name)?new CLASSNAMEProperty{Value=dict[name],Writable=true,Enumerable=true,Configurable=true}:null;
        var list=value as System.Collections.IList;if(list!=null){int index;if(value is CLASSNAMETypedArray typed && !ArrayIndex(name,out index))return typed.Extra?.Own(name);
            bool frozen=value is CLASSNAMEArray frozenArray && frozenArray.Frozen;
            if(name=="length")return new CLASSNAMEProperty{Value=list.Count,Writable=!frozen};
            if(ArrayIndex(name,out index))return OwnIndex(list,index)?new CLASSNAMEProperty{Value=list[index],Writable=!frozen,Enumerable=true,Configurable=!frozen}:null;
            var array=value as CLASSNAMEArray;return array!=null&&array.Extra!=null?array.Extra.Own(name):null;}
        var text=value as string;if(text!=null){int index;if(name=="length")return new CLASSNAMEProperty{Value=text.Length};
            return ArrayIndex(name,out index)&&index<text.Length?new CLASSNAMEProperty{Value=text[index].ToString(),Enumerable=true}:null;}
        if(value is bool||IsNumber(value)||value is CLASSNAMESymbol)return null;
        throw new System.NotSupportedException("Native/exotic property descriptors require a verified target contract");
    }
    internal static object ReadProperty(object value,object key){
        string name=CLASSNAMEObject.Key(key);
        if(value is CLASSNAMEObject||value is CLASSNAMEFunction){
            for(object current=value;current!=null;current=PrototypeOf(current)){var descriptor=PropertyStore(current).Own(name);if(descriptor!=null)return descriptor.Read(value);}
            return Undefined;
        }
        var own=OwnDescriptor(value,name);if(own!=null)return own.Read(value);
        for(object current=PrimitivePrototype(value);current!=null;current=PrototypeOf(current)){var descriptor=PropertyStore(current).Own(name);if(descriptor!=null)return descriptor.Read(value);}
        return Undefined;
    }
    internal static object InvokeMemberValue(object receiver,string name,object[] arguments){
        var value=ReadProperty(receiver,name);var fn=value as CLASSNAMEFunction;
        if(fn!=null)return fn.InvokeArray(receiver,arguments);
        var callback=value as System.Delegate;
        if(callback!=null)return callback.DynamicInvoke(arguments);
        throw new System.InvalidOperationException("Source property is not a recovered callable: "+name);
    }
    private static object EnumerableValues(object input,bool pairs){
        var value=BoxObject(input);var result=new CLASSNAMEArray();
        foreach(object key in KeyArray(AllOwnKeys(value))){var d=OwnDescriptor(value,key);if(d!=null&&d.Enumerable){object v=ReadProperty(value,key);result.Add(pairs?(object)new CLASSNAMEArray{key,v}:v);}}
        return result;
    }
    private static object DescriptorObject(CLASSNAMEProperty property){
        if(property==null)return Undefined;var result=new CLASSNAMEObject();
        if(property.Accessor){result.Add("get",property.Getter);result.Add("set",property.Setter);}else{result.Add("value",property.Value);result.Add("writable",property.Writable);}
        result.Add("enumerable",property.Enumerable);result.Add("configurable",property.Configurable);return result;
    }
    private static CLASSNAMEProperty DescriptorFrom(object value){
        if(!IsObject(value))throw new System.InvalidOperationException("Descriptor must be an object");var result=new CLASSNAMEProperty();
        foreach(string key in new[]{"enumerable","configurable","value","writable","get","set"}){
            if(!HasProperty(value,key))continue;object v=ReadProperty(value,key);result.Present.Add(key);
            switch(key){case "enumerable":result.Enumerable=Truth(v);break;case "configurable":result.Configurable=Truth(v);break;
            case "value":result.Value=v;break;case "writable":result.Writable=Truth(v);break;case "get":result.Getter=v;break;case "set":result.Setter=v;break;}
        }
        result.Accessor=result.Present.Contains("get")||result.Present.Contains("set");
        if(result.Accessor&&(result.Present.Contains("value")||result.Present.Contains("writable")))throw new System.InvalidOperationException("Mixed source descriptor");
        if(!IsUndefined(result.Getter)&&!(result.Getter is CLASSNAMEFunction)||!IsUndefined(result.Setter)&&!(result.Setter is CLASSNAMEFunction))throw new System.InvalidOperationException("Accessor must be a source callable or undefined");
        return result;
    }
    private static object DefineProperties(object target,object properties){
        PropertyStore(target);var source=BoxObject(properties);var pending=new System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<object,CLASSNAMEProperty>>();
        foreach(object key in KeyArray(AllOwnKeys(source))){var d=OwnDescriptor(source,key);if(d!=null&&d.Enumerable)pending.Add(new System.Collections.Generic.KeyValuePair<object,CLASSNAMEProperty>(key,DescriptorFrom(ReadProperty(source,key))));}
        foreach(var item in pending)DefineOwn(target,item.Key,item.Value);return target;
    }
}
public enum CLASSNAMEMember { Get, Set, Spread }
internal sealed class CLASSNAMEProperty {
    internal object Value=CLASSNAME.Undefined,Getter=CLASSNAME.Undefined,Setter=CLASSNAME.Undefined;
    internal bool Writable,Enumerable,Configurable,Accessor;
    internal readonly System.Collections.Generic.HashSet<string> Present=new System.Collections.Generic.HashSet<string>();
    internal object Read(object receiver){return Accessor?(CLASSNAME.IsUndefined(Getter)?(object)CLASSNAME.Undefined:((CLASSNAMEFunction)Getter).InvokeArray(receiver,new object[0])):Value;}
    internal CLASSNAMEProperty Copy(){return new CLASSNAMEProperty{Value=Value,Getter=Getter,Setter=Setter,Writable=Writable,Enumerable=Enumerable,Configurable=Configurable,Accessor=Accessor};}
}
public sealed class CLASSNAMEObject : System.Dynamic.DynamicObject, System.Collections.IDictionary {
    private readonly System.Collections.Specialized.OrderedDictionary values=new System.Collections.Specialized.OrderedDictionary();
    internal object Prototype;
    internal bool Extensible=true;
    internal string PrimitiveTag;
    // Internal state of a library object (date, collection, promise, pattern, buffer or boxed primitive).
    internal object Slot;
    internal void DefineAccessor(string key,object getter){values[key]=new CLASSNAMEProperty{Accessor=true,Getter=getter,Configurable=true};}
    internal void DefineAccessor(string key,object getter,object setter){values[key]=new CLASSNAMEProperty{Accessor=true,Getter=getter,Setter=setter,Configurable=true};}
    public CLASSNAMEObject():this(CLASSNAME.ObjectPrototype){}
    public CLASSNAMEObject(object prototype){CLASSNAME.RequirePrototype(prototype);Prototype=prototype;}
    internal static string Key(object key){
        if(object.ReferenceEquals(key,null))return "null";if(CLASSNAME.IsUndefined(key))return "undefined";if(key is string)return (string)key;if(key is bool)return (bool)key?"true":"false";
        if(key is int||key is uint||key is long||key is ulong||key is short||key is ushort||key is byte||key is sbyte)return System.Convert.ToString(key,System.Globalization.CultureInfo.InvariantCulture);
        if(key is double||key is float||key is decimal)return CLASSNAME.NumberToString(System.Convert.ToDouble(key));
        if(key is char)return key.ToString();
        var symbol=key as CLASSNAMESymbol;if(symbol!=null)return symbol.PropertyKey;
        if(CLASSNAME.IsSourceValue(key))return CLASSNAME.ToStringValue(key);
        throw new System.NotSupportedException("Source property-key coercion requires a recovered primitive contract");
    }
    internal CLASSNAMEProperty Own(object key){return values[Key(key)] as CLASSNAMEProperty;}
    internal void DefineData(string key,object value,bool writable,bool enumerable,bool configurable){values[key]=new CLASSNAMEProperty{Value=value,Writable=writable,Enumerable=enumerable,Configurable=configurable};}
    public void DefineHidden(string key,object value){DefineData(key,value,true,false,true);}
    internal void Define(object key,CLASSNAMEProperty change){
        string name=Key(key);var old=Own(name);bool data=change.Present.Contains("value")||change.Present.Contains("writable");
        if(old==null){if(!Extensible)throw new System.InvalidOperationException("Source object is not extensible");old=new CLASSNAMEProperty{Accessor=change.Accessor};}
        else if(!old.Configurable){
            if(change.Configurable||change.Present.Contains("enumerable")&&change.Enumerable!=old.Enumerable||(change.Accessor||data)&&old.Accessor!=change.Accessor)throw new System.InvalidOperationException("Nonconfigurable source property");
            if(!old.Accessor&&!old.Writable&&(change.Writable||change.Present.Contains("value")&&!CLASSNAME.SameValue(change.Value,old.Value)))throw new System.InvalidOperationException("Nonwritable source property");
            if(old.Accessor&&(change.Present.Contains("get")&&!CLASSNAME.SameValue(change.Getter,old.Getter)||change.Present.Contains("set")&&!CLASSNAME.SameValue(change.Setter,old.Setter)))throw new System.InvalidOperationException("Nonconfigurable source accessor");
        }
        var next=old.Copy();
        if((change.Accessor||data)&&change.Accessor!=old.Accessor)next=new CLASSNAMEProperty{Accessor=change.Accessor,Configurable=old.Configurable,Enumerable=old.Enumerable};
        foreach(string field in change.Present)switch(field){case "value":next.Value=change.Value;break;case "get":next.Getter=change.Getter;break;case "set":next.Setter=change.Setter;break;case "writable":next.Writable=change.Writable;break;case "enumerable":next.Enumerable=change.Enumerable;break;case "configurable":next.Configurable=change.Configurable;break;}
        values[name]=next;
    }
    public object this[object key]{get{return ReadKey(key);}set{WriteKey(key,value);}}
    public object ReadKey(object key){return CLASSNAME.ReadProperty(this,key);}
    public object WriteKey(object key,object value){return WriteWithReceiver(key,value,this);}
    internal object WriteWithReceiver(object key,object value,object receiver){
        string name=Key(key);CLASSNAMEProperty found=null;
        for(object current=receiver;current!=null;current=CLASSNAME.PrototypeOf(current)){found=CLASSNAME.PropertyStore(current).Own(name);if(found!=null)break;}
        if(found!=null){
            if(found.Accessor){if(CLASSNAME.IsUndefined(found.Setter))throw new System.NotSupportedException("Assignment to getter-only property requires a strictness contract");((CLASSNAMEFunction)found.Setter).InvokeArray(receiver,new[]{value});return value;}
            if(!found.Writable)throw CLASSNAME.ThrowError("TypeError","Assignment to readonly property");
        }
        var store=CLASSNAME.PropertyStore(receiver);var own=store.Own(name);
        if(own!=null)own.Value=value;else{if(!store.Extensible)throw new System.NotSupportedException("Adding a property requires a source strictness contract");store.DefineData(name,value,true,true,true);}
        return value;
    }
    public void Add(object key,object value){DefineData(Key(key),value,true,true,true);}
    // Literal accessor entry: get and set for one key share a single own property.
    public void Add(CLASSNAMEMember kind,object key,object function){
        if(kind==CLASSNAMEMember.Spread)throw new System.ArgumentException("Spread takes one source value");
        string name=Key(key);var own=Own(name);
        var property=own!=null&&own.Accessor?own:new CLASSNAMEProperty{Accessor=true,Enumerable=true,Configurable=true};
        object callable=function is CLASSNAMEFunction?function:CLASSNAME.HostFunction(kind==CLASSNAMEMember.Set?1:0,(receiver,args)=>CLASSNAME.CallFunction(function,receiver,args));
        if(kind==CLASSNAMEMember.Get)property.Getter=callable;else property.Setter=callable;
        values[name]=property;
    }
    // Literal spread entry: copies the own enumerable properties of a source value.
    public void Add(CLASSNAMEMember kind,object source){
        if(kind!=CLASSNAMEMember.Spread)throw new System.ArgumentException("Accessor entries take a key and a function");
        if(CLASSNAME.IsNullish(source))return;
        foreach(object key in new System.Collections.ArrayList(CLASSNAME.OwnKeys(source)))DefineData(Key(key),CLASSNAME.ReadProperty(source,key),true,true,true);
    }
    public bool Contains(object key){return values.Contains(Key(key));}
    public bool ContainsKey(object key){return Contains(key);}
    public bool HasProperty(object key){for(object current=this;current!=null;current=CLASSNAME.PrototypeOf(current))if(CLASSNAME.PropertyStore(current).Contains(key))return true;return false;}
    public bool HasPrototype(object target){for(var current=Prototype;current!=null;current=CLASSNAME.PrototypeOf(current))if(object.ReferenceEquals(current,target))return true;return false;}
    public System.Collections.ICollection EnumerableKeys(){
        var seen=new System.Collections.Generic.HashSet<string>();var result=new System.Collections.ArrayList();
        for(object current=this;current!=null;current=CLASSNAME.PrototypeOf(current)){var store=CLASSNAME.PropertyStore(current);foreach(string key in store.AllKeys)if(seen.Add(key)&&store.Own(key).Enumerable)result.Add(key);}return result;
    }
    internal System.Collections.ICollection AllKeys {get{
        var indices=new System.Collections.Generic.List<uint>();var names=new System.Collections.ArrayList();
        foreach(string key in values.Keys){uint index;if(key.StartsWith("@@sym:",System.StringComparison.Ordinal))continue;if(uint.TryParse(key,out index)&&index!=uint.MaxValue&&index.ToString(System.Globalization.CultureInfo.InvariantCulture)==key)indices.Add(index);else names.Add(key);}
        indices.Sort();var result=new System.Collections.ArrayList();foreach(uint index in indices)result.Add(index.ToString(System.Globalization.CultureInfo.InvariantCulture));result.AddRange(names);return result;
    }}
    public System.Collections.ICollection Keys{get{var result=new System.Collections.ArrayList();foreach(string key in AllKeys)if(Own(key).Enumerable)result.Add(key);return result;}}
    public System.Collections.ICollection Values{get{var result=new System.Collections.ArrayList();foreach(string key in Keys)result.Add(ReadKey(key));return result;}}
    public int Count{get{return Keys.Count;}}public bool IsReadOnly{get{return false;}}public bool IsFixedSize{get{return false;}}public bool IsSynchronized{get{return false;}}public object SyncRoot{get{return this;}}
    public void Remove(object key){string name=Key(key);var d=Own(name);if(d!=null&&!d.Configurable)throw new System.NotSupportedException("Deleting nonconfigurable property requires a strictness contract");values.Remove(name);}
    public void Clear(){foreach(object key in CLASSNAME.OwnKeys(this))Remove(key);}
    private System.Collections.Specialized.OrderedDictionary Snapshot(){var result=new System.Collections.Specialized.OrderedDictionary();foreach(object key in Keys)result.Add(key,ReadKey(key));return result;}
    public void CopyTo(System.Array array,int index){Snapshot().CopyTo(array,index);}public System.Collections.IDictionaryEnumerator GetEnumerator(){return Snapshot().GetEnumerator();}System.Collections.IEnumerator System.Collections.IEnumerable.GetEnumerator(){return GetEnumerator();}
    public object InvokeKey(string name,object[] arguments){return InvokeWithReceiver(name,this,arguments);}
    public object InvokeWithReceiver(string name,object receiver,object[] arguments){return CLASSNAME.InvokeMemberValue(receiver,name,arguments);}
    public override System.Dynamic.DynamicMetaObject GetMetaObject(System.Linq.Expressions.Expression expression) {
        return new RecordMetaObject(expression, this);
    }
    private sealed class RecordMetaObject : System.Dynamic.DynamicMetaObject {
        public RecordMetaObject(System.Linq.Expressions.Expression expression, CLASSNAMEObject value)
            : base(expression, System.Dynamic.BindingRestrictions.Empty, value) { }
        private System.Dynamic.DynamicMetaObject Call(string method, params System.Linq.Expressions.Expression[] arguments) {
            var target = System.Linq.Expressions.Expression.Convert(Expression, typeof(CLASSNAMEObject));
            return new System.Dynamic.DynamicMetaObject(
                System.Linq.Expressions.Expression.Call(target, typeof(CLASSNAMEObject).GetMethod(method), arguments),
                System.Dynamic.BindingRestrictions.GetTypeRestriction(Expression, typeof(CLASSNAMEObject)));
        }
        private static System.Linq.Expressions.Expression Box(System.Dynamic.DynamicMetaObject value) {
            return System.Linq.Expressions.Expression.Convert(value.Expression, typeof(object));
        }
        public override System.Dynamic.DynamicMetaObject BindGetMember(System.Dynamic.GetMemberBinder binder) {
            return Call("ReadKey", System.Linq.Expressions.Expression.Constant(binder.Name,typeof(object)));
        }
        public override System.Dynamic.DynamicMetaObject BindSetMember(System.Dynamic.SetMemberBinder binder, System.Dynamic.DynamicMetaObject value) {
            return Call("WriteKey", System.Linq.Expressions.Expression.Constant(binder.Name,typeof(object)), Box(value));
        }
        public override System.Dynamic.DynamicMetaObject BindGetIndex(System.Dynamic.GetIndexBinder binder, System.Dynamic.DynamicMetaObject[] indices) {
            return indices.Length == 1 ? Call("ReadKey",Box(indices[0])) : binder.FallbackGetIndex(this,indices);
        }
        public override System.Dynamic.DynamicMetaObject BindSetIndex(System.Dynamic.SetIndexBinder binder, System.Dynamic.DynamicMetaObject[] indices, System.Dynamic.DynamicMetaObject value) {
            return indices.Length == 1 ? Call("WriteKey",Box(indices[0]),Box(value)) : binder.FallbackSetIndex(this,indices,value);
        }
        public override System.Dynamic.DynamicMetaObject BindInvokeMember(System.Dynamic.InvokeMemberBinder binder, System.Dynamic.DynamicMetaObject[] arguments) {
            var expressions = new System.Linq.Expressions.Expression[arguments.Length];
            for(int i=0;i<arguments.Length;i++) expressions[i]=Box(arguments[i]);
            return Call("InvokeKey", System.Linq.Expressions.Expression.Constant(binder.Name),
                System.Linq.Expressions.Expression.NewArrayInit(typeof(object),expressions));
        }
    }
}
'''
