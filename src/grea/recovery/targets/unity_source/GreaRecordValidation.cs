// GREA bounded conformance harness. This is validation-only, never game runtime support.
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Collections.Generic;
using UnityEngine;
namespace Grea.Recovery.Validation {
public static class GreaRecordValidation {
 [Serializable] public class Buffer { public string type,assembly,position,seek; }
 [Serializable] public class Profile { public Buffer reader,writer; public int success,writeInsufficient,readInsufficient,nullArgument; }
 [Serializable] public class Field { public string name,kind; public int width; }
 [Serializable] public class Vector { public string[] bits; public string wire; }
 [Serializable] public class Record { public string type,assembly; public int typeIndex,methods,printResult; public int[] methodIndices; public Field[] fields; public Vector[] vectors; }
 [Serializable] public class Plan { public Profile profile; public Record[] types; }
 [Serializable] public class TypeResult { public string type,failure; public int typeIndex,methods,assertions; public bool passed; }
 [Serializable] public class Result { public bool passed,playMode,sourceWasmExecuted; public int types,methods,assertions,failedTypes; public TypeResult[] results; }
 static Type Find(string assembly,string name) { return AppDomain.CurrentDomain.GetAssemblies().Single(a=>a.GetName().Name==assembly).GetType(name,true); }
 static byte[] Hex(string s) { if(s.Length%2!=0)throw new Exception("Invalid vector bits");byte[] b=new byte[s.Length/2];for(int i=0;i<b.Length;i++)b[i]=Convert.ToByte(s.Substring(i*2,2),16);return b; }
 static object Decode(byte[] wire,int start,Field f) { byte[] a=wire.Skip(start).Take(f.width).ToArray();if(a.Length!=f.width)throw new Exception("Invalid vector width");if(BitConverter.IsLittleEndian)Array.Reverse(a);switch(f.kind){case "byte":return a[0];case "short":return BitConverter.ToInt16(a,0);case "ushort":return BitConverter.ToUInt16(a,0);case "int":return BitConverter.ToInt32(a,0);case "uint":return BitConverter.ToUInt32(a,0);case "long":return BitConverter.ToInt64(a,0);case "ulong":return BitConverter.ToUInt64(a,0);case "float":return BitConverter.ToSingle(a,0);default:throw new Exception("Unsupported field kind");} }
 static bool Equal(object a,object b) { if(a is float && b is float)return BitConverter.ToInt32(BitConverter.GetBytes((float)a),0)==BitConverter.ToInt32(BitConverter.GetBytes((float)b),0);return object.Equals(a,b); }
 static int Invoke(MethodInfo m,object o,params object[] args) { return Convert.ToInt32(m.Invoke(o,args)); }
 static object[] Values(Record r,Vector v) { return r.fields.Select((f,i)=>Decode(Hex(v.bits[i]),0,f)).ToArray(); }
 static void Set(object o,FieldInfo[] fields,object[] values) { for(int i=0;i<fields.Length;i++)fields[i].SetValue(o,values[i]); }
 static void FieldsEqual(object o,FieldInfo[] fields,object[] values,Action<bool,string> check,string label) { for(int i=0;i<fields.Length;i++)check(Equal(fields[i].GetValue(o),values[i]),label+":"+fields[i].Name); }
 static Type NumericType(string k) { switch(k){case "byte":return typeof(byte);case "short":return typeof(short);case "ushort":return typeof(ushort);case "int":return typeof(int);case "uint":return typeof(uint);case "long":return typeof(long);case "ulong":return typeof(ulong);case "float":return typeof(float);default:throw new Exception("Unsupported numeric type");} }
 public static TypeResult Validate(Record r,Profile p) {
  var result=new TypeResult{type=r.type,typeIndex=r.typeIndex,methods=r.methods};
  Action<bool,string> check=(value,label)=>{result.assertions++;if(!value)throw new Exception(label);};
  try {
   Type type=Find(r.assembly,r.type),readerType=Find(p.reader.assembly,p.reader.type),writerType=Find(p.writer.assembly,p.writer.type);
   FieldInfo[] fields=r.fields.Select(f=>type.GetField(f.name,BindingFlags.Public|BindingFlags.Instance|BindingFlags.DeclaredOnly)).ToArray();
   check(type.GetFields(BindingFlags.Public|BindingFlags.Instance|BindingFlags.DeclaredOnly).Length==fields.Length,"field count");
   for(int i=0;i<fields.Length;i++)check(fields[i]!=null&&fields[i].FieldType==NumericType(r.fields[i].kind),"field type:"+r.fields[i].name);
   MethodInfo pack=type.GetMethod("pack"),unpack=type.GetMethod("unpack"),create=type.GetMethod("create"),print=type.GetMethod("print");
   MethodInfo readPos=readerType.GetMethod(p.reader.position,Type.EmptyTypes),writePos=writerType.GetMethod(p.writer.position,Type.EmptyTypes);
   MethodInfo readSeek=readerType.GetMethod(p.reader.seek,new[]{typeof(int)}),writeSeek=writerType.GetMethod(p.writer.seek,new[]{typeof(int)});
   object empty=Activator.CreateInstance(type);object[] zero=fields.Select(f=>Activator.CreateInstance(f.FieldType)).ToArray();FieldsEqual(empty,fields,zero,check,"constructor defaults");
   uint[] versions={0,1,2,uint.MaxValue,0x7fffffff,0x80000000};
   for(int variant=0;variant<r.vectors.Length;variant++) {
    string label="vector "+variant;uint version=versions[variant%versions.Length];Vector vector=r.vectors[variant];byte[] expected=Convert.FromBase64String(vector.wire);object[] values=Values(r,vector),sentinel=Values(r,r.vectors[(variant+3)%r.vectors.Length]);
    check(expected.Length==r.fields.Sum(f=>f.width),label+" oracle length");
    object obj=Activator.CreateInstance(type);Set(obj,fields,values);create.Invoke(obj,null);FieldsEqual(obj,fields,values,check,label+" create preserves state");
    check(Invoke(print,obj,null,0,'|')==r.printResult,label+" print source constant");FieldsEqual(obj,fields,values,check,label+" print preserves state");
    byte[] bytes=Enumerable.Repeat((byte)0xa5,expected.Length+9).ToArray();object writer=Activator.CreateInstance(writerType,new object[]{bytes,bytes.Length});writeSeek.Invoke(writer,new object[]{3});
    check(Invoke(pack,obj,writer,version,null)==p.success,label+" pack result");check(bytes.Skip(3).Take(expected.Length).SequenceEqual(expected),label+" independent Python wire");check(Invoke(writePos,writer)==expected.Length+3,label+" pack position");check(bytes.Take(3).All(x=>x==0xa5)&&bytes.Skip(expected.Length+3).All(x=>x==0xa5),label+" write bounds");FieldsEqual(obj,fields,values,check,label+" pack preserves fields");
    // Read from the independently constructed wire, never from pack's output.
    byte[] input=new byte[expected.Length+9];Array.Copy(expected,0,input,3,expected.Length);byte[] inputBefore=(byte[])input.Clone();
    object reader=Activator.CreateInstance(readerType,new object[]{input,input.Length}),target=Activator.CreateInstance(type);Set(target,fields,sentinel);readSeek.Invoke(reader,new object[]{3});
    check(Invoke(unpack,target,reader,version,null)==p.success,label+" unpack result");check(Invoke(readPos,reader)==expected.Length+3,label+" unpack position");FieldsEqual(target,fields,values,check,label+" independent unpack fields");check(input.SequenceEqual(inputBefore),label+" read input unchanged");
    for(int capacity=0;capacity<expected.Length;capacity++) {
     string cut=label+" capacity "+capacity;byte[] limited=Enumerable.Repeat((byte)0xa5,capacity).ToArray();writer=Activator.CreateInstance(writerType,new object[]{limited,capacity});
     int used=0;foreach(Field f in r.fields){if(used+f.width>capacity)break;used+=f.width;}
     check(Invoke(pack,obj,writer,version,null)==p.writeInsufficient,cut+" write error");check(Invoke(writePos,writer)==used,cut+" write position");check(limited.Take(used).SequenceEqual(expected.Take(used))&&limited.Skip(used).All(x=>x==0xa5),cut+" partial bytes");FieldsEqual(obj,fields,values,check,cut+" pack state");
     byte[] fragment=expected.Take(capacity).ToArray(),fragmentBefore=(byte[])fragment.Clone();reader=Activator.CreateInstance(readerType,new object[]{fragment,capacity});target=Activator.CreateInstance(type);Set(target,fields,sentinel);
     object[] want=(object[])sentinel.Clone();used=0;int resultCode=p.success;
     for(int i=0;i<r.fields.Length;i++) {Field f=r.fields[i];if(used+f.width>capacity){want[i]=zero[i];resultCode=p.readInsufficient;if(resultCode!=p.success)break;}else{want[i]=Decode(fragment,used,f);used+=f.width;resultCode=p.success;}}
     check(Invoke(unpack,target,reader,version,null)==resultCode,cut+" read error");check(Invoke(readPos,reader)==used,cut+" read position");FieldsEqual(target,fields,want,check,cut+" partial fields");check(fragment.SequenceEqual(fragmentBefore),cut+" input unchanged");
    }
    reader=Activator.CreateInstance(readerType);target=Activator.CreateInstance(type);Set(target,fields,values);object[] nullWant=(object[])values.Clone();nullWant[0]=zero[0];
    check(Invoke(unpack,target,reader,version,null)==p.nullArgument,label+" null reader");check(Invoke(readPos,reader)==0,label+" null read position");FieldsEqual(target,fields,nullWant,check,label+" null read partial fields");
    writer=Activator.CreateInstance(writerType);check(Invoke(pack,obj,writer,version,null)==p.nullArgument,label+" null writer");check(Invoke(writePos,writer)==0,label+" null write position");FieldsEqual(obj,fields,values,check,label+" null write fields");
   }
   result.passed=true;
  } catch(Exception e) { result.failure=e.ToString(); }
  return result;
 }
 public static Result Run(string input,string output) {
  if(!Application.isPlaying)throw new InvalidOperationException("Record behavior validation requires Play Mode");
  Plan plan=JsonUtility.FromJson<Plan>(File.ReadAllText(Path.Combine(input,"vectors.json")));var result=new Result{playMode=true,sourceWasmExecuted=false,types=plan.types.Length};var results=new List<TypeResult>();
  foreach(Record record in plan.types){TypeResult row=Validate(record,plan.profile);results.Add(row);result.assertions+=row.assertions;if(row.passed)result.methods+=row.methods;else result.failedTypes++;}
  result.results=results.ToArray();result.passed=result.failedTypes==0;File.WriteAllText(Path.Combine(output,"record-native.json"),JsonUtility.ToJson(result,true));return result;
 }
}
}
