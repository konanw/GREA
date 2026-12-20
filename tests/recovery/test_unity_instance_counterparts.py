"""Run the production Prefab instance component pairing offline.

The managed GameObject stub covers component lists only. Native serialization
and Prefab connections remain real Editor checks.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from .source_declaration import declaration

ROOT=Path(__file__).resolve().parents[2]


class UnityInstanceCounterpartTests(unittest.TestCase):
    def test_instance_components_pair_once_and_unknown_template_components_refuse(self):
        dotnet=shutil.which('dotnet')
        if not dotnet:self.skipTest('dotnet SDK unavailable')
        targets=ROOT/'src/grea/recovery/targets'
        members=declaration((targets/'UnityPrefabInstances.cs').read_text(),'static void PairNativeInstanceComponents(')
        runtime=re.sub(r'^using .*;\n','',(targets/'NativeStaticAnimationBinding.cs').read_text(),flags=re.M)
        stubs=r'''
namespace UnityEngine {
public class Object{}
public class Component:Object {public GameObject gameObject;}
public class Behaviour:Component {public bool enabled=true;} public class MonoBehaviour:Behaviour {}
public class Transform:Component{} public class CanvasGroup:Component{} public class Animator:Component{}
public class RecoveredSourceNode:Component{} public class Marker:Component{}
public class AnimationClip:Object{} public class TextAsset:Object{}
public class SerializeField:Attribute{} public class DisallowMultipleComponent:Attribute{}
public class GameObject:Object {
    readonly List<Component> components=new List<Component>();
    public T[] GetComponents<T>(){return components.OfType<T>().ToArray();}
    public Component[] GetComponents(Type t){return components.Where(t.IsInstanceOfType).ToArray();}
    public T AddComponent<T>()where T:Component,new(){var c=new T();c.gameObject=this;components.Add(c);return c;}
    public Component AddComponent(Type t){var c=(Component)Activator.CreateInstance(t);c.gameObject=this;components.Add(c);return c;}
}}
namespace UnityEngine.UI {public class ContentSizeFitter:Behaviour {}}
public class NativeTextLineBox:MonoBehaviour {}
static class PrefabUtility {public static int Recorded;public static void RecordPrefabInstancePropertyModifications(UnityEngine.Object o){Recorded++;}}
'''
        program=r'''
class Plan {} class NodeSpec {}
static void IdentifyOptionalSpineDerivedComponent(Component c,ref bool derived){}
static void ResolveOptionalStaticSpineInstanceCounterpart(Component c,GameObject target,ref Component destination){}
static void IsDeferredSourceRuntimeMarker(Component c,ref bool deferred){deferred=c is RecoveredSourceNode;}
static void IsDeferredSourceRuntimeComponent(Component c,Plan p,NodeSpec n,GameObject previous,ref bool deferred){}
static bool IsLabelOutlineEffect(Component c){return false;}
static string MissingCounterpart(Component c,GameObject t,Plan p,NodeSpec n){return "Native template component has no supported instance counterpart";}
static void Require(bool value,string message){if(!value)throw new Exception(message);}
static void Animation(GameObject node,string id){
    node.AddComponent<Animator>();var c=node.AddComponent<NativeStaticAnimationBinding>();
    c.Configure(id,id+"-node",null,false,true,true,true,true,true,Array.Empty<string>(),null,Array.Empty<NativeStaticAnimationBinding.ClipSlot>());
}
static Dictionary<UnityEngine.Object,UnityEngine.Object> Pair(GameObject old,GameObject target,List<KeyValuePair<Component,Component>> pairs){
    var map=new Dictionary<UnityEngine.Object,UnityEngine.Object>();PairNativeInstanceComponents(old,target,map,pairs,null,null);return map;}
static void Main(){
    var old=new GameObject();var target=new GameObject();Animation(old,"instance");Animation(target,"template");
    var pairs=new List<KeyValuePair<Component,Component>>();var map=Pair(old,target,pairs);
    Require(pairs.Count==2&&map.Values.Distinct().Count()==2,"one-to-one component replacement");
    Require(map[old.GetComponents<NativeStaticAnimationBinding>()[0]]==target.GetComponents<NativeStaticAnimationBinding>()[0],"exact Animation reference replacement");

    old=new GameObject();target=new GameObject();for(int i=0;i<2;i++){old.AddComponent<Marker>();target.AddComponent<Marker>();}
    map=Pair(old,target,new List<KeyValuePair<Component,Component>>());
    for(int i=0;i<2;i++)Require(map[old.GetComponents<Marker>()[i]]==target.GetComponents<Marker>()[i],"same-type components keep their order");

    target=new GameObject();pairs.Clear();map=Pair(old,target,pairs);
    Require(pairs.Count==2&&target.GetComponents<Marker>().Length==2,"components absent from the template are added");

    var unsupported=new GameObject();unsupported.AddComponent<Marker>();bool refused=false;
    try{Pair(new GameObject(),unsupported,new List<KeyValuePair<Component,Component>>());}
    catch(InvalidOperationException e){refused=e.Message.Contains("no supported instance counterpart");}
    Require(refused,"missing source counterpart is refused");

    var withMarker=new GameObject();var marker=withMarker.AddComponent<RecoveredSourceNode>();pairs.Clear();Pair(new GameObject(),withMarker,pairs);
    Require(pairs.Count==0&&withMarker.GetComponents<RecoveredSourceNode>()[0]==marker,"template runtime marker is deferred for instance rebinding");

    var clipped=new GameObject();var box=clipped.AddComponent<NativeTextLineBox>();var fitter=clipped.AddComponent<UnityEngine.UI.ContentSizeFitter>();
    pairs.Clear();Pair(new GameObject(),clipped,pairs);
    Require(pairs.Count==0&&!box.enabled&&!fitter.enabled&&PrefabUtility.Recorded==2,"text fitting of the template is switched off where the instance overrides the overflow");
    Console.WriteLine("production instance counterparts: pass");
}'''
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp).resolve();(out/'Probe.cs').write_text('using System;using System.Linq;using System.Collections.Generic;using UnityEngine;'+stubs+runtime+'class Probe{'+members+program+'}')
            (out/'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable><NoWarn>CS0649</NoWarn></PropertyGroup></Project>')
            (out/'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
            result=subprocess.run([dotnet,'run','--project',str(out/'Probe.csproj'),'--property:RestoreConfigFile='+str(out/'NuGet.Config')],capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('production instance counterparts: pass',result.stdout)
