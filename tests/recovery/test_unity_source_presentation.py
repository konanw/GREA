"""Exercise production source-presentation classification without a Unity Editor."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from .source_declaration import declaration

ROOT=Path(__file__).resolve().parents[2]


class UnitySourcePresentationTests(unittest.TestCase):
    def test_only_source_bound_generated_graphics_are_excluded(self):
        dotnet=shutil.which('dotnet')
        if not dotnet:self.skipTest('dotnet SDK unavailable')
        targets=ROOT/'src/grea/recovery/targets'
        source=(targets/'SourceComponentImporter.cs').read_text()
        runtime=declaration(source,'static partial void IdentifySourceRuntimePresentation(').replace('static partial void','static void')
        importer=(targets/'UnityImporter.cs').read_text()
        runtime+=declaration(importer,'static bool IsSourceRuntimePresentation(')
        runtime+=declaration(importer,'static bool IsWithinSourceRuntimePresentation(')
        stubs=r'''
namespace UnityEngine {
public class Object {public static implicit operator bool(Object value)=>value!=null;}
public class GameObject:Object {
 public string name;public Transform transform;readonly List<Component> components=new List<Component>();
 public GameObject(string name){this.name=name;transform=AddComponent<Transform>();}
 public T AddComponent<T>() where T:Component,new(){var c=new T{gameObject=this};components.Add(c);return c;}
 public T GetComponent<T>() where T:Component=>components.OfType<T>().FirstOrDefault();
}
public class Component:Object {public GameObject gameObject;public Transform transform=>gameObject.transform;public string name=>gameObject.name;
 public T GetComponent<T>() where T:Component=>gameObject.GetComponent<T>();}
public class Transform:Component {public Transform parent;}
}
namespace UnityEngine.UI {public class Graphic:UnityEngine.Component{} public class Image:Graphic{} public class Text:Graphic{}}
namespace Grea {public class CreatorText:UnityEngine.UI.Text{}}
class RecoveredSourceNode:UnityEngine.Component {public Binding[] components;public class Binding {public UnityEngine.Object native;}}
'''
        program=r'''
static void Require(bool value,string message){if(!value)throw new Exception(message);}
static void Main(){
 var owner=new GameObject("source");var marker=owner.AddComponent<RecoveredSourceNode>();
 var presentation=new GameObject("Image");presentation.transform.parent=owner.transform;var graphic=presentation.AddComponent<Image>();
 marker.components=new[]{new RecoveredSourceNode.Binding{native=graphic}};
 Require(IsSourceRuntimePresentation(presentation.transform),"bound native graphic must be recognized");
 var nested=new GameObject("descendant");nested.transform.parent=presentation.transform;
 Require(IsWithinSourceRuntimePresentation(nested.transform),"generated descendants must be excluded");
 var unrelated=new GameObject("Image");unrelated.transform.parent=owner.transform;unrelated.AddComponent<Image>();
 Require(!IsSourceRuntimePresentation(unrelated.transform),"unbound child must remain visible");
 presentation.AddComponent<RecoveredSourceNode>();
 Require(!IsSourceRuntimePresentation(presentation.transform),"a source node must never be hidden");
 var renamed=new GameObject("custom");renamed.transform.parent=owner.transform;var other=renamed.AddComponent<Image>();
 marker.components=new[]{new RecoveredSourceNode.Binding{native=other}};
 Require(!IsSourceRuntimePresentation(renamed.transform),"renamed child must not be guessed");
 var words=new GameObject("Text");words.transform.parent=owner.transform;var label=words.AddComponent<Grea.CreatorText>();
 Require(!IsSourceRuntimePresentation(words.transform),"an unbound text child must remain visible");
 marker.components=new[]{new RecoveredSourceNode.Binding{native=label}};
 Require(IsSourceRuntimePresentation(words.transform),"a converted label keeps the child name Text");
 Console.WriteLine("source presentation identity: pass");
}
'''
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp);(out/'Probe.cs').write_text('using System;using System.Linq;using System.Collections.Generic;using UnityEngine;using UnityEngine.UI;'+stubs+'class Probe{'+runtime+program+'}')
            (out/'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable><NoWarn>CS0649</NoWarn></PropertyGroup></Project>')
            (out/'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
            result=subprocess.run([dotnet,'run','--project',str(out/'Probe.csproj'),'--property:RestoreConfigFile='+str(out/'NuGet.Config')],capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('source presentation identity: pass',result.stdout)
