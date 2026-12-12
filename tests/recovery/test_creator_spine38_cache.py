"""Exercise the exported sampler against the real optional Spine 3.8 provider."""
import os
from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree as ET

import pytest


def test_native_spine38_pose_cache(tmp_path):
    root = Path(__file__).resolve().parents[2]
    provider = Path(os.environ.get('GREA_SPINE38_RUNTIME', root / '.private/providers/spine/Spine38/UnityRuntime'))
    editor = Path(os.environ.get('UNITY_EDITOR_CONTENTS', '/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents'))
    core = editor / 'Resources/Scripting/Managed/UnityEngine/UnityEngine.CoreModule.dll'
    spine = provider / 'spine-csharp.dll'
    dotnet = shutil.which('dotnet')
    if not (dotnet and core.is_file() and spine.is_file()):
        pytest.skip('Requires .NET, Unity CoreModule and the optional Spine 3.8 provider')

    project = ET.Element('Project', Sdk='Microsoft.NET.Sdk')
    properties = ET.SubElement(project, 'PropertyGroup')
    for key, value in {'OutputType': 'Exe', 'TargetFramework': 'net8.0', 'NuGetAudit': 'false'}.items():
        ET.SubElement(properties, key).text = value
    inputs = ET.SubElement(project, 'ItemGroup')
    for assembly in (core, spine):
        reference = ET.SubElement(inputs, 'Reference', Include=assembly.stem)
        ET.SubElement(reference, 'HintPath').text = str(assembly)
    for source in (root / 'src/grea/recovery/targets/CreatorSpine38FrameCache.cs',
                   root / 'tests/recovery/native/CreatorSpine38FrameCacheProbe.cs'):
        ET.SubElement(inputs, 'Compile', Include=str(source))
    ET.ElementTree(project).write(tmp_path / 'Probe.csproj', encoding='utf-8')
    run = subprocess.run([dotnet, 'run', '--project', str(tmp_path / 'Probe.csproj')],
                         capture_output=True, text=True, timeout=90)
    assert run.returncode == 0, run.stdout + run.stderr
