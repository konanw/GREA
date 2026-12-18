"""Exercise the exported sampler against the real Spine 4.3 runtime provider (spine-csharp source)."""
import os
from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree as ET

import pytest

from grea.recovery.pipeline.creator_spine43 import provider


def test_native_spine43_pose_cache(tmp_path):
    root = Path(__file__).resolve().parents[2]
    runtime = provider()
    editor = Path(os.environ.get('UNITY_EDITOR_CONTENTS', '/Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents'))
    core = editor / 'Resources/Scripting/Managed/UnityEngine/UnityEngine.CoreModule.dll'
    dotnet = shutil.which('dotnet')
    if not (dotnet and core.is_file() and runtime and (runtime / 'spine-csharp').is_dir()):
        pytest.skip('Requires .NET, Unity CoreModule and the Spine 4.3 runtime provider')

    project = ET.Element('Project', Sdk='Microsoft.NET.Sdk')
    properties = ET.SubElement(project, 'PropertyGroup')
    for key, value in {'OutputType': 'Exe', 'TargetFramework': 'net8.0', 'NuGetAudit': 'false', 'Nullable': 'disable',
                       'EnableDefaultCompileItems': 'false', 'DefineConstants': 'UNITY_5_3_OR_NEWER;UNITY_2019_3_OR_NEWER',
                       'NoWarn': 'CS0162;CS0168;CS0219;CS0414;CS0649;CS1717'}.items():
        ET.SubElement(properties, key).text = value
    inputs = ET.SubElement(project, 'ItemGroup')
    reference = ET.SubElement(inputs, 'Reference', Include=core.stem)
    ET.SubElement(reference, 'HintPath').text = str(core)
    for source in sorted((runtime / 'spine-csharp').rglob('*.cs')):
        ET.SubElement(inputs, 'Compile', Include=str(source))
    for source in (root / 'src/grea/recovery/targets/CreatorSpine43FrameCache.cs',
                   root / 'tests/recovery/native/CreatorSpine43FrameCacheProbe.cs'):
        ET.SubElement(inputs, 'Compile', Include=str(source))
    ET.ElementTree(project).write(tmp_path / 'Probe.csproj', encoding='utf-8')
    run = subprocess.run([dotnet, 'run', '--project', str(tmp_path / 'Probe.csproj')],
                         capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stdout[-4000:] + run.stderr[-4000:]
