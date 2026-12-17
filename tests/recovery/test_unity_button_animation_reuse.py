"""Reused scale-button assets rename only their main object and point at their own clips."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from .source_declaration import declaration

SOURCE = Path(__file__).resolve().parents[2] / 'src/grea/recovery/targets/UnityButtonAnimations.cs'


def test_only_the_main_object_takes_the_new_file_name(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    source = SOURCE.read_text()
    members = declaration(source, 'static string RenamedAsset(')
    members += re.search(r'static readonly Regex PlainAssetName=.*;', source)[0]
    (tmp_path / 'Probe.cs').write_text('using System;using System.IO;using System.Text.RegularExpressions;class Probe{' + members + r'''
static void Require(bool ok,string what){if(!ok)throw new Exception(what);}
static void Main(){
    string yaml="--- !u!1102 &-5\nAnimatorState:\n  m_Name: Normal\n--- !u!91 &9100000\nAnimatorController:\n  m_Name: OkButton\n  serializedVersion: 5\n--- !u!1107 &7\n  m_Name: Base Layer\n";
    string renamed=RenamedAsset(yaml,91,"Assets/UI/BackButton_2.controller");
    Require(renamed==yaml.Replace("m_Name: OkButton","m_Name: BackButton_2"),renamed);
    bool refused=false;try{RenamedAsset(yaml,74,"Assets/UI/x.anim");}catch(InvalidDataException){refused=true;}
    Require(refused,"a file without the main object is refused");
    // Names YAML would read as something else take the ordinary Unity path.
    foreach(var name in new[]{"- a","1","a: b","'q'","a #b",""})Require(!PlainAssetName.IsMatch(name),name);
    Require(PlainAssetName.IsMatch("C2Button_f820e4_normal"),"ordinary name");
    Console.WriteLine("button reuse: pass");
}}''')
    (tmp_path / 'Probe.csproj').write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>')
    (tmp_path / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'run', '--project', str(tmp_path / 'Probe.csproj'),
                             '--property:RestoreConfigFile=' + str(tmp_path / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert 'button reuse: pass' in result.stdout, result.stdout + result.stderr
