// Native accessor checks against independent backing-field observations.
// Temporary verification support: install in the owner's assembly, remove after Editor exits.
using System;
using System.Reflection;
using System.Collections.Generic;
using UnityEngine;
namespace Grea.Recovery.Validation {
public static class GreaStateValidation {
    const BindingFlags Flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    sealed class Observation { public object Owner, Value; public FieldInfo Field; }
    public sealed class DelegateBinding { public object Target; public MethodInfo Method; }
    // Expectations are caller-authored observations, not replay of generated stores.
    // Snapshot both the owner and explicitly selected nested references before invoking.
    public static void CheckMutation(object owner, MethodInfo method, object[] arguments, IDictionary<string,object> expected, object expectedReturn, Type expectedException, string[] nestedFields, Action<bool,string> check) {
        if(owner==null || method==null || expected==null || check==null || method.IsStatic || !method.DeclaringType.IsInstanceOfType(owner))throw new ArgumentException("Bound instance method and independent observations required");
        var observations=new Dictionary<string,Observation>();
        Action<object,string> add=(instance,prefix)=>{foreach(var field in instance.GetType().GetFields(Flags))observations.Add(prefix+field.Name,new Observation{Owner=instance,Field=field,Value=field.GetValue(instance)});};
        add(owner,"");
        foreach(var name in nestedFields??new string[0]) {if(!observations.ContainsKey(name) || observations[name].Field.FieldType.IsValueType)throw new ArgumentException("Explicit nested reference field required");var child=observations[name].Value;if(child!=null)add(child,name+".");}
        foreach(var pair in expected)if(!observations.ContainsKey(pair.Key))throw new ArgumentException("Unknown expected field: "+pair.Key);
        try {
            object result=null;Exception error=null;
            try {result=method.Invoke(owner,arguments);}catch(TargetInvocationException e){error=e.InnerException;}
            check(expectedException==null?error==null:error!=null&&error.GetType()==expectedException,method.Name+": exact exception contract");
            if(error==null && method.ReturnType!=typeof(void))check(Same(method.ReturnType,expectedReturn,result),method.Name+": return value/identity");
            foreach(var pair in observations){var o=pair.Value;object wanted;if(!expected.TryGetValue(pair.Key,out wanted))wanted=o.Value;var actual=o.Field.GetValue(o.Owner);var binding=wanted as DelegateBinding;var callback=actual as Delegate;check(binding==null?Same(o.Field.FieldType,wanted,actual):callback!=null&&callback.GetInvocationList().Length==1&&object.ReferenceEquals(callback.Target,binding.Target)&&callback.Method==binding.Method,method.Name+": observed "+pair.Key);}
        } finally {foreach(var o in observations.Values)if(!o.Field.IsInitOnly)o.Field.SetValue(o.Owner,o.Value);}
    }
    public static bool Same(Type type, object a, object b) {
        if (!type.IsValueType) return object.ReferenceEquals(a,b);
        if (type == typeof(float)) return BitConverter.ToInt32(BitConverter.GetBytes((float)a),0) == BitConverter.ToInt32(BitConverter.GetBytes((float)b),0);
        if (type.IsPrimitive || type.IsEnum) return a.Equals(b);
        if (type != typeof(Vector2) && type != typeof(Vector3) && type != typeof(Vector4) && type != typeof(Quaternion) && type != typeof(Color)) throw new NotSupportedException("Unreviewed value comparison: " + type);
        foreach (var f in type.GetFields(BindingFlags.Instance | BindingFlags.Public)) if (!Same(f.FieldType,f.GetValue(a),f.GetValue(b))) return false;
        return true;
    }
    public static void CheckAccessor(object owner, string propertyName, string fieldName, object[] values, bool getter, bool setter, Action<bool,string> check) {
        if (owner == null || values == null || values.Length < 2 || check == null || (!getter && !setter)) throw new ArgumentException("Bound owner, independent values and observer required");
        var type=owner.GetType();var property=type.GetProperty(propertyName,Flags);var field=type.GetField(fieldName,Flags);
        if (property == null || field == null || property.PropertyType != field.FieldType || property.GetIndexParameters().Length != 0) throw new ArgumentException("Accessor/field signature differs");
        var all=type.GetFields(Flags);var initial=new object[all.Length];for(int i=0;i<all.Length;i++)initial[i]=all[i].GetValue(owner);
        try {
            foreach(var value in values) {
                if(value != null && !field.FieldType.IsInstanceOfType(value))throw new ArgumentException("Typed probe value required");
                field.SetValue(owner,value);
                if(getter) {check(Same(field.FieldType,value,property.GetValue(owner,null)),propertyName+": getter matches independently seeded field");check(Same(field.FieldType,value,field.GetValue(owner)),propertyName+": getter leaves backing field unchanged");}
                if(setter) {var other=values[0];if(Same(field.FieldType,other,value))other=values[1];field.SetValue(owner,other);property.SetValue(owner,value,null);check(Same(field.FieldType,value,field.GetValue(owner)),propertyName+": setter writes independently observed field");}
                for(int i=0;i<all.Length;i++) if(all[i]!=field)check(Same(all[i].FieldType,initial[i],all[i].GetValue(owner)),propertyName+": preserves "+all[i].Name);
            }
        } finally {for(int i=0;i<all.Length;i++)all[i].SetValue(owner,initial[i]);}
    }
}
}
