#if UNITY_EDITOR
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Globalization;
using UnityEditor;
using UnityEngine;

public static class UnityRuntimeMethodHosts
{
    [Serializable] private class Manifest { public Host[] hosts; }
    [Serializable] private class Host {
        public string asset, sourceCab, sourceComponent, siblingPath, node, type, assembly, scriptGuid;
        public int componentIndex;
    }

    public static void Save() { Inspect(true); }
    public static void Cold() { Inspect(false); }

    // Source-bound signature verification is also usable by scoped Play Mode probes.
    // It writes only the caller's evidence directory, never a Prefab or script.
    public static void VerifyMethodSignatures(string directory) { CheckMethodSignatures(directory, true); }

    // Stable serialized leaf encoding shared by native before/after probes.
    // References use persistent identity; unsupported leaves fail explicitly.
    public static string SerializedLeafValue(SerializedProperty p) {
        var inv=CultureInfo.InvariantCulture;
        switch(p.propertyType){
            case SerializedPropertyType.Integer:case SerializedPropertyType.LayerMask:case SerializedPropertyType.Enum:case SerializedPropertyType.Character:case SerializedPropertyType.ArraySize:return p.longValue.ToString(inv);
            case SerializedPropertyType.Boolean:return p.boolValue?"1":"0";
            case SerializedPropertyType.Float:return p.doubleValue.ToString("R",inv);
            case SerializedPropertyType.String:return Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes(p.stringValue??""));
            case SerializedPropertyType.ObjectReference:
                if(!p.objectReferenceValue)return p.objectReferenceEntityIdValue==EntityId.None?"null":"missing";
                if(!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(p.objectReferenceValue,out string guid,out long id))throw new InvalidDataException("Nonpersistent serialized reference "+p.propertyPath);
                return guid+":"+id.ToString(inv);
            case SerializedPropertyType.Gradient:
                var gradient=p.gradientValue;
                var parts=new System.Collections.Generic.List<string>{((int)gradient.mode).ToString(inv)};
                var colorSpace=typeof(Gradient).GetProperty("colorSpace");
                parts.Add(colorSpace==null?"unavailable":Convert.ToInt32(colorSpace.GetValue(gradient)).ToString(inv));
                foreach(var key in gradient.colorKeys)parts.Add("c:"+string.Join(",",new[]{key.time,key.color.r,key.color.g,key.color.b,key.color.a}.Select(v=>v.ToString("R",inv))));
                foreach(var key in gradient.alphaKeys)parts.Add("a:"+key.time.ToString("R",inv)+","+key.alpha.ToString("R",inv));
                return string.Join(";",parts);
            case SerializedPropertyType.Generic:return "empty-generic";
            default:throw new InvalidDataException("Unsupported serialized leaf "+p.propertyPath+" "+p.propertyType);
        }
    }

    [Serializable] private class Signatures { public ExpectedMethod[] methods; }
    [Serializable] private class ExpectedMethod {
        public string scriptGuid, owner, name, result, preparation, reason, targetAssembly, genericConstraintReason;
        public int index, sourceFlags, genericArity;
        public bool isStatic, genericConstraintsKnown, sharedSource, checkAbstract;
        public string[] parameters;
        public GenericParameter[] genericParameters;
    }
    [Serializable] private class GenericParameter {
        public string name;
        public int position, flags;
        public string[] constraints;
    }
    [Serializable] private class ProviderResult {
        public int index, sourceFlags, targetFlags;
        public string owner, name, status, reason, assembly, assemblyPath, assemblySha256, targetOwner, targetSignature, genericConstraintStatus;
        public string[] sameNameCandidates, optionalTailDefaults;
        public GenericParameter[] targetGenericParameters;
    }
    [Serializable] private class ProviderResults {
        public ProviderResult[] methods;
        public string semantics="Source display-signature, selected flags and explicitly known generic constraints compared; unknown constraints retained separately; behavior parity not verified and no provider code was invoked.";
    }

    [Serializable] private class PlatformType {
        public string type,asset,guid,targetAssembly,kind,sourceParentNames,enumUnderlying;
        public bool isPublic;
        public int declaredMethods,sourceFields;
        public string[] enumNames;
        public long[] enumValues;
    }
    [Serializable] private class PlatformApi {public ExpectedMethod[] methods;public PlatformType[] types;}

    // Reads already compiled target types; no platform SDK/service method is invoked.
    public static void VerifyPlatformContracts(string directory) {
        var api=JsonUtility.FromJson<PlatformApi>(File.ReadAllText(Path.Combine(directory,"expected-platform-api.json")));
        if(api?.types==null||api.methods==null)throw new InvalidDataException("Missing platform contract");
        const BindingFlags flags=BindingFlags.DeclaredOnly|BindingFlags.Static|BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
        const int methodMask=0x7|0x10|0x20|0x40|0x100|0x400|0x800;
        var types=new System.Collections.Generic.Dictionary<string,Type>();
        var rows=new System.Collections.Generic.List<string>();
        foreach(var record in api.types){
            if(AssetDatabase.GUIDToAssetPath(record.guid)!=record.asset)throw new InvalidDataException("Platform source GUID identity "+record.type);
            string compiled=UnityEditor.Compilation.CompilationPipeline.GetAssemblyNameFromScriptPath(record.asset);
            if(Path.GetFileNameWithoutExtension(compiled)!=record.targetAssembly)throw new InvalidDataException("Platform source assembly mapping "+record.type);
            var assembly=AppDomain.CurrentDomain.GetAssemblies().Single(a=>a.GetName().Name==record.targetAssembly);
            var type=assembly.GetType(record.type,true);types.Add(record.type,type);
            if(type.IsPublic!=record.isPublic||type.IsInterface!=(record.kind=="interface")||type.IsEnum!=(record.kind=="enum"))throw new InvalidDataException("Platform source type flags "+record.type);
            if(record.kind=="class"&&type.BaseType!=typeof(object))throw new InvalidDataException("Platform base class "+record.type);
            var parents=string.IsNullOrEmpty(record.sourceParentNames)?new string[0]:record.sourceParentNames.Split(new[]{", "},StringSplitOptions.None);
            if(record.kind!="enum"&&!type.GetInterfaces().Select(t=>t.Name).OrderBy(n=>n).SequenceEqual(parents.OrderBy(n=>n)))throw new InvalidDataException("Platform interface closure "+record.type);
            if(record.kind=="enum"){
                if(Enum.GetUnderlyingType(type)!=(record.enumUnderlying=="byte"?typeof(byte):typeof(int)))throw new InvalidDataException("Platform enum underlying type");
                if(Enum.GetNames(type).Length!=record.enumNames.Length)throw new InvalidDataException("Platform enum member count");
                for(int i=0;i<record.enumNames.Length;i++)if(Convert.ToInt64(Enum.Parse(type,record.enumNames[i]))!=record.enumValues[i])throw new InvalidDataException("Platform enum value "+record.enumNames[i]);
            }else{
                if(type.GetFields(flags).Length!=record.sourceFields)throw new InvalidDataException("Platform source field count "+record.type);
                if(type.GetMembers(flags).OfType<MethodBase>().Count()!=record.declaredMethods)throw new InvalidDataException("Platform source declaration count "+record.type);
            }
        }
        var identities=new System.Collections.Generic.HashSet<string>();
        foreach(var record in api.methods){
            var type=types[record.owner];
            if(type.Assembly.GetName().Name!=record.targetAssembly||!identities.Add(record.owner+":"+record.index))throw new InvalidDataException("Platform method ownership");
            var method=type.GetMembers(flags).OfType<MethodBase>().SingleOrDefault(m=>Matches(record,m));
            if(method==null||((int)method.Attributes&methodMask)!=(record.sourceFlags&methodMask))throw new InvalidDataException("Platform signature/flags "+record.index+" "+record.owner+"."+record.name);
            if(record.genericConstraintsKnown&&!MatchesGenericConstraints(record,method))throw new InvalidDataException("Platform generic constraints "+record.index);
            rows.Add(record.index+"\t"+record.owner+"\t"+method);
        }
        File.WriteAllLines(Path.Combine(directory,"platform-api-saved.tsv"),rows);
    }

    // Audits every declaration, retaining missing/ambiguous/unsupported rows.
    // Reads only already-loaded target assemblies; never loads a source DLL.
    public static void AuditProviderApi(string directory) {
        var expected=JsonUtility.FromJson<Signatures>(File.ReadAllText(Path.Combine(directory,"expected-provider-api.json")));
        if(expected?.methods==null)throw new InvalidDataException("Missing provider API expectations");
        var seen=new System.Collections.Generic.HashSet<int>();
        var rows=new System.Collections.Generic.List<ProviderResult>();
        var assemblyHashes=new System.Collections.Generic.Dictionary<string,string>();
        const BindingFlags all=BindingFlags.Static|BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
        const int flagMask=0x7|0x10|0x20|0x40|0x100|0x400;
        foreach(var record in expected.methods){
            if(!seen.Add(record.index))throw new InvalidDataException("Duplicate provider metadata method");
            var row=new ProviderResult{index=record.index,owner=record.owner,name=record.name,sourceFlags=record.sourceFlags};rows.Add(row);
            row.genericConstraintStatus=record.genericArity==0?"not_generic":"not_compared";
            if(record.preparation!="ready"){row.status="unsupported_declaration";row.reason=record.reason;continue;}
            var types=AppDomain.CurrentDomain.GetAssemblies().Where(a=>string.IsNullOrEmpty(record.targetAssembly)||a.GetName().Name==record.targetAssembly).Select(a=>a.GetType(record.owner,false)).Where(t=>t!=null).ToArray();
            if(types.Length!=1){row.status=types.Length==0?"missing_type":"ambiguous_type";continue;}
            var type=types[0];row.assembly=type.Assembly.FullName;row.assemblyPath=type.Assembly.Location;
            if(!File.Exists(row.assemblyPath))throw new InvalidDataException("Provider assembly has no pinned file: "+row.assembly);
            if(!assemblyHashes.TryGetValue(row.assemblyPath,out row.assemblySha256)){
                using(var hash=System.Security.Cryptography.SHA256.Create())using(var input=File.OpenRead(row.assemblyPath))
                    row.assemblySha256=BitConverter.ToString(hash.ComputeHash(input)).Replace("-","").ToLowerInvariant();
                assemblyHashes.Add(row.assemblyPath,row.assemblySha256);
            }
            var members=type.GetMembers(all|BindingFlags.DeclaredOnly).OfType<MethodBase>().ToList();
            if(type.TypeInitializer!=null&&!members.Contains(type.TypeInitializer))members.Add(type.TypeInitializer);
            var matches=members.Where(m=>Matches(record,m)).ToArray();
            row.sameNameCandidates=members.Where(m=>m.Name==record.name).Select(m=>m.ToString()).ToArray();
            bool inherited=false;
            if(matches.Length==0){matches=type.GetMethods(all).Where(m=>m.DeclaringType!=type&&Matches(record,m)).Cast<MethodBase>().ToArray();inherited=matches.Length>0;}
            bool optional=false;
            if(matches.Length==0){matches=members.Where(m=>Matches(record,m,true)).ToArray();optional=matches.Length>0;}
            if(matches.Length!=1){row.status=matches.Length==0?"missing_signature":"ambiguous_signature";continue;}
            var method=matches[0];row.targetSignature=method.ToString();row.targetOwner=method.DeclaringType.FullName;row.targetFlags=(int)method.Attributes;
            row.status=inherited?"inherited_signature":optional?"signature_with_optional_tail":(row.sourceFlags&flagMask)==(row.targetFlags&flagMask)?"declared_signature_match":"signature_match_flags_changed";
            if(record.genericArity>0){
                row.targetGenericParameters=method.GetGenericArguments().Select(p=>new GenericParameter{name=p.Name,position=p.GenericParameterPosition,flags=(int)p.GenericParameterAttributes,constraints=p.GetGenericParameterConstraints().Select(t=>t.FullName??t.Name).ToArray()}).ToArray();
                row.genericConstraintStatus=!record.genericConstraintsKnown?"source_unknown":MatchesGenericConstraints(record,method)?"match":"mismatch";
                if(!record.genericConstraintsKnown)row.reason=record.genericConstraintReason;
                else if(row.genericConstraintStatus=="mismatch")row.reason="Generic parameter names, order, flags or type constraints differ; signature shape status alone is not compatibility.";
            }
            if(optional)row.optionalTailDefaults=method.GetParameters().Skip(record.parameters.Length).Select(p=>p.Name+"="+Convert.ToString(p.DefaultValue,CultureInfo.InvariantCulture)).ToArray();
        }
        File.WriteAllText(Path.Combine(directory,"provider-api.json"),JsonUtility.ToJson(new ProviderResults{methods=rows.ToArray()},true));
    }
    private static readonly System.Collections.Generic.Dictionary<Type,string> aliases =
        new System.Collections.Generic.Dictionary<Type,string>{
            {typeof(bool),"bool"},{typeof(string),"string"},{typeof(float),"float"},{typeof(double),"double"},
            {typeof(decimal),"decimal"},{typeof(char),"char"},{typeof(void),"void"},{typeof(object),"object"},
            {typeof(int),"int"},{typeof(uint),"uint"},{typeof(short),"short"},{typeof(ushort),"ushort"},
            {typeof(long),"long"},{typeof(ulong),"ulong"},{typeof(byte),"byte"},{typeof(sbyte),"sbyte"}
        };

    private static bool MatchesType(string source, Type actual) {
        source=source.Replace("global::","");
        if (actual.IsArray) {
            string suffix="["+new string(',',actual.GetArrayRank()-1)+"]";
            return source.EndsWith(suffix,StringComparison.Ordinal) &&
                MatchesType(source.Substring(0,source.Length-suffix.Length),actual.GetElementType());
        }
        if (actual.IsGenericType) {
            int start=source.IndexOf('<');
            if(start<0 || !source.EndsWith(">",StringComparison.Ordinal))return false;
            var args=actual.GetGenericArguments();
            int depth=0,position=start+1,index=0;
            for(int i=position;i<source.Length;i++){
                char ch=source[i];
                if(depth==0 && (ch==',' || i==source.Length-1)){
                    if(index>=args.Length || !MatchesType(source.Substring(position,i-position),args[index++]))return false;
                    position=i+1;
                } else if(ch=='<' || ch=='[')depth++;
                else if(ch=='>' || ch==']')depth--;
            }
            if(depth!=0 || index!=args.Length)return false;
            source=source.Substring(0,start);
            actual=actual.GetGenericTypeDefinition();
        }
        string full=(actual.FullName ?? actual.Name).Split('`')[0].Replace('+','.');
        return (aliases.TryGetValue(actual,out string alias) && source==alias) || source==full ||
            source==actual.Name.Split('`')[0] || (actual.IsNested && full.EndsWith("."+source,StringComparison.Ordinal));
    }
    private static bool Matches(ExpectedMethod source, MethodBase method, bool optionalTail=false) {
        if (method.Name!=source.name || method.IsStatic!=source.isStatic) return false;
        if((method.IsGenericMethod?method.GetGenericArguments().Length:0)!=source.genericArity)return false;
        var args=method.GetParameters();
        if(optionalTail){
            if(args.Length<=source.parameters.Length || args.Skip(source.parameters.Length).Any(p=>!p.IsOptional))return false;
        } else if (source.parameters.Length!=args.Length) return false;
        for(int i=0;i<source.parameters.Length;i++){
            var arg=args[i];
            string expected=source.parameters[i];
            if(arg.ParameterType.IsByRef){
                string prefix=arg.IsOut?"out ":arg.IsIn?"in ":"ref ";
                if(!expected.StartsWith(prefix,StringComparison.Ordinal))return false;
                expected=expected.Substring(prefix.Length);
            }
            if(!MatchesType(expected,arg.ParameterType.IsByRef?arg.ParameterType.GetElementType():arg.ParameterType))return false;
        }
        return MatchesType(source.result,(method as MethodInfo)?.ReturnType ?? typeof(void));
    }
    private static bool MatchesGenericConstraints(ExpectedMethod source, MethodBase method) {
        if(!source.genericConstraintsKnown||source.genericParameters==null||!method.IsGenericMethodDefinition)return false;
        var actual=method.GetGenericArguments();
        if(actual.Length!=source.genericArity||actual.Length!=source.genericParameters.Length)return false;
        for(int i=0;i<actual.Length;i++){
            var expected=source.genericParameters[i];var parameter=actual[i];
            if(expected==null||expected.position!=i||parameter.GenericParameterPosition!=i||expected.name!=parameter.Name||expected.flags!=(int)parameter.GenericParameterAttributes||expected.constraints==null)return false;
            var constraints=parameter.GetGenericParameterConstraints();
            if(constraints.Length!=expected.constraints.Length||expected.constraints.Distinct(StringComparer.Ordinal).Count()!=constraints.Length)return false;
            if(expected.constraints.Any(name=>constraints.Count(t=>MatchesType(name,t))!=1))return false;
        }
        return true;
    }
    private static void CheckMethodSignatures(string directory,bool save) {
        string path=Path.Combine(directory,"expected-method-signatures.json");
        string additions=Path.Combine(directory,"expected-method-signatures.d");
        var extra=Directory.Exists(additions)?Directory.GetFiles(additions,"*.json"):Array.Empty<string>();
        if(!File.Exists(path)){
            if(extra.Length!=0)throw new InvalidDataException("Missing native signature baseline: "+path);
            return;
        }
        var catalogs=new System.Collections.Generic.List<string>{path};
        catalogs.AddRange(extra.OrderBy(f=>f,StringComparer.Ordinal));
        var records=new System.Collections.Generic.List<ExpectedMethod>();
        var known=new System.Collections.Generic.Dictionary<string,string>();
        foreach(var catalog in catalogs){
            var expected=JsonUtility.FromJson<Signatures>(File.ReadAllText(catalog));
            if(expected?.methods==null || expected.methods.Length==0)throw new InvalidDataException(catalog);
            foreach(var record in expected.methods){
                string key=record.scriptGuid+"-"+record.index.ToString(CultureInfo.InvariantCulture);
                if(catalog!=path && (expected.methods.Length!=1 || Path.GetFileNameWithoutExtension(catalog)!=key))
                    throw new InvalidDataException("Unexpected signature catalog identity: "+catalog);
                string signature=JsonUtility.ToJson(record);
                if(known.TryGetValue(key,out string previous)){
                    if(signature!=previous)throw new InvalidDataException("Conflicting compiled overload "+key);
                    continue;
                }
                known.Add(key,signature);records.Add(record);
            }
        }
        var rows=new System.Collections.Generic.List<string>();
        const BindingFlags flags=BindingFlags.DeclaredOnly|BindingFlags.Static|BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
        foreach(var record in records){
            string scriptPath=AssetDatabase.GUIDToAssetPath(record.scriptGuid);
            var script=AssetDatabase.LoadAssetAtPath<MonoScript>(scriptPath);
            Type component=script?script.GetClass():null;
            // MonoScript.GetClass may return null for interfaces, structs or open generic classes.
            // Resolve only inside the assembly Unity actually compiled this file
            // into, retaining the original GUID/file/TypeDef identity checks.
            if(script && (record.sharedSource || component==null)){
                string compiled=UnityEditor.Compilation.CompilationPipeline.GetAssemblyNameFromScriptPath(scriptPath);
                string assemblyName=Path.GetFileNameWithoutExtension(compiled??"");
                var matches=AppDomain.CurrentDomain.GetAssemblies().Where(a=>a.GetName().Name==assemblyName)
                    .Select(a=>a.GetType(record.owner,false)).Where(t=>t!=null).ToArray();
                if(matches.Length==1 && (record.sharedSource ||
                    Path.GetFileNameWithoutExtension(scriptPath)==matches[0].Name.Split('`')[0]))component=matches[0];
            }
            if(component==null)throw new InvalidDataException("Missing compiled script "+record.scriptGuid);
            var owner=component;
            if(owner.FullName!=record.owner){
                if(!record.owner.StartsWith(component.FullName+".",StringComparison.Ordinal))throw new InvalidDataException(record.owner);
                foreach(var nested in record.owner.Substring(component.FullName.Length+1).Split('.'))
                    owner=owner?.GetNestedType(nested,BindingFlags.Public|BindingFlags.NonPublic);
            }
            var method=owner?.GetMembers(flags).OfType<MethodBase>().SingleOrDefault(m=>Matches(record,m));
            if(method==null)throw new InvalidDataException("Missing compiled overload "+record.index+" "+record.owner+"."+record.name+"("+string.Join(",",record.parameters)+")");
            if(record.checkAbstract&&!method.IsAbstract)throw new InvalidDataException("Source abstract method became concrete "+record.index);
            rows.Add(string.Join("\t",record.index.ToString(CultureInfo.InvariantCulture),record.scriptGuid,record.owner,method.ToString()));
        }
        string saved=Path.Combine(directory,"method-signatures-saved.tsv");
        if(!save && !File.ReadAllLines(saved).SequenceEqual(rows))throw new InvalidDataException("Compiled overloads changed after reopening");
        File.WriteAllLines(save?saved:Path.Combine(directory,"method-signatures-cold.tsv"),rows);
    }

    private static void Inspect(bool save)
    {
        string directory = Directory.GetParent(Application.dataPath).FullName;
        CheckMethodSignatures(directory,save);
        var manifest = JsonUtility.FromJson<Manifest>(File.ReadAllText(Path.Combine(directory,"expected-hosts.json")));
        if (manifest?.hosts == null || manifest.hosts.Length == 0)
            throw new InvalidDataException("Expected original script hosts");
        var rows = new System.Collections.Generic.List<string>();
        foreach (var group in manifest.hosts.GroupBy(h => h.asset)) {
            if (save) {
                var contents = PrefabUtility.LoadPrefabContents(group.Key);
                try {
                    PrefabUtility.SaveAsPrefabAsset(contents, group.Key, out bool saved);
                    if (!saved) throw new IOException(group.Key);
                } finally { PrefabUtility.UnloadPrefabContents(contents); }
            }
            var asset = AssetDatabase.LoadAssetAtPath<GameObject>(group.Key);
            if (!asset) throw new InvalidDataException(group.Key);
            foreach (var h in group) {
                var indices = h.siblingPath.Split('/');
                if (indices[0] != "0") throw new InvalidDataException(h.siblingPath);
                Transform node = asset.transform;
                foreach (var part in indices.Skip(1)) node = node.GetChild(int.Parse(part,CultureInfo.InvariantCulture));
                var component = node.GetComponents<Component>()[h.componentIndex] as MonoBehaviour;
                if (!component || node.name != h.node || component.GetType().FullName != h.type ||
                    component.GetType().Assembly.GetName().Name != h.assembly)
                    throw new InvalidDataException(group.Key+" "+h.siblingPath+" "+h.type);
                var script = MonoScript.FromMonoBehaviour(component);
                if (!script || script.GetClass()!=component.GetType() ||
                    AssetDatabase.AssetPathToGUID(AssetDatabase.GetAssetPath(script))!=h.scriptGuid ||
                    !AssetDatabase.TryGetGUIDAndLocalFileIdentifier(component,out string prefabGuid,out long localId) ||
                    localId==0 || prefabGuid!=AssetDatabase.AssetPathToGUID(group.Key))
                    throw new InvalidDataException("Changed component identity on "+group.Key+" "+h.siblingPath);
                rows.Add(string.Join("\t", group.Key,h.sourceCab,h.sourceComponent,h.siblingPath,h.type,
                                     h.scriptGuid,prefabGuid,localId.ToString(CultureInfo.InvariantCulture)));
            }
        }
        string path=Path.Combine(directory,save?"method-hosts-saved.tsv":"method-hosts-cold.tsv");
        File.WriteAllLines(path,rows);
        if (!save && !File.ReadAllLines(Path.Combine(directory,"method-hosts-saved.tsv")).SequenceEqual(rows))
            throw new InvalidDataException("Component bindings changed after a fresh Unity import");
    }
}
#endif
