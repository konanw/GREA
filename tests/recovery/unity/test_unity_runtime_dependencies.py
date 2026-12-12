import shutil
import subprocess

import pytest

from grea.features.project.runtime_assembly import template


def test_compiled_generic_component_initializers_and_implicit_base(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('The compiled dependency fixture requires .NET')
    (tmp_path/'Example.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        '<OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework>'
        '</PropertyGroup></Project>')
    (tmp_path/'Inspector.cs').write_text(template('UnityRuntimeDependencies.cs'))
    (tmp_path/'Program.cs').write_text('''
using System;
using System.IO;
using System.Linq;
using Grea.Recovery;
namespace UnityEngine { public class GameObject { public T AddComponent<T>() where T:new() => throw new Exception(); } }
class FieldDependency { public FieldDependency() { throw new NotSupportedException("Declaration closure: this member is outside the recovered scope"); } }
class Component { public FieldDependency dependency = new FieldDependency(); }
class Generic<T> where T:new() { public void Attach() { new UnityEngine.GameObject().AddComponent<T>(); } }
class Parent { public Parent() { throw new NotSupportedException("GREA unrecovered source method 7"); } }
class Derived : Parent { }
class Program {
    public static void Root() { new Generic<Component>().Attach(); new Derived(); }
    public static void Root(int other) { throw new NotSupportedException("ordinary game error"); }
    public static void Main() {
        var assemblies = new[] {typeof(Program).Assembly.GetName().Name};
        var root = new RuntimeDependencies.Root { assembly=assemblies[0],type="Program",method="Root",
                                                  matchParameters=true,parameters=Array.Empty<string>() };
        var report = RuntimeDependencies.Inspect(new[]{root},assemblies);
        if (report.status!="known_gaps" || report.findings.Length!=2) throw new Exception("Expected both implicit dependencies");
        var field = report.findings.Single(f=>f.methods.Last().Contains("::FieldDependency..ctor"));
        var parent = report.findings.Single(f=>f.methods.Last().Contains("::Parent..ctor"));
        if (!field.edges.Contains("AddComponent<T> constructor") || field.edges.Last()!="newobj" ||
            !parent.edges.SequenceEqual(new[]{"newobj","call"})) throw new Exception("Incorrect reachability path");
        root.parameters=new[]{"System.Int32"};
        if (RuntimeDependencies.Inspect(new[]{root},assemblies).status!="no_known_gaps") throw new Exception("Ordinary throw flagged");
        root.matchParameters=false;
        try { RuntimeDependencies.Inspect(new[]{root},assemblies); } catch(InvalidDataException) { return; }
        throw new Exception("Ambiguous overload accepted");
    }
}
''')
    run = subprocess.run([dotnet,'run','--project',str(tmp_path/'Example.csproj'),'-c','Release'],
                         capture_output=True,text=True,timeout=90)
    assert run.returncode == 0, run.stdout + run.stderr
