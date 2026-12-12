"""Forecast the recovery gaps an assembled Unity project will reach, before running it.

The recovered assemblies are compiled by Unity; their IL gives a call graph without executing anything. Roots are
what Unity itself calls: the constructors of every asset-referenced script type and of its serialized field types
(they run while assets load), lifecycle and engine callbacks of components, and per-frame updates; optional focus
roots name business entries. Every gap method (partial body, unrecovered body, declaration-only member) reachable
from a root is reported per phase with its shortest call path and the first other gap on that path.
"""
from collections import Counter
from importlib.resources import files
import json
from pathlib import Path
import re
import subprocess

from grea.development.csharp import build_roslyn_tool
from grea.kernel.io import new_output, safe, write_json
from grea.recovery.unity.unity_replay_sources import require

EVIDENCE = 'Analysis/Readback/unity-source-assembly.json'
SCRIPT_REF = re.compile(rb'm_Script: \{fileID: 11500000, guid: ([0-9a-f]{32}), type: 3\}')
META_GUID = re.compile(rb'^guid: ([0-9a-f]{32})\r?$', re.M)
# Unblocked gaps this close to a root are what a run meets first; deeper ones fan out through framework dispatch.
NEAR_DEPTH = 3
ASSETS = {'.prefab': 'prefab', '.unity': 'scene', '.asset': 'asset', '.controller': 'animator', '.anim': 'animation'}


def script_types(project, scripts_root, assemblies):
    """Asset-referenced scripts of recovered assemblies -> (assembly, full type name) with referencing asset kinds."""
    root = project/scripts_root
    by_guid = {}
    for meta in root.rglob('*.cs.meta'):
        rel = meta.relative_to(root).with_suffix('').with_suffix('')
        assembly, parts = rel.parts[0], rel.parts[1:]
        if assembly not in assemblies or not parts or parts[0] in ('Support', 'GreaRuntime', 'DeclarationClosure'):
            continue
        found = META_GUID.findall(meta.read_bytes())
        if len(found) == 1:
            by_guid[found[0].decode()] = (assembly, '.'.join(parts))
    used = {}
    for path in (project/'Assets').rglob('*'):
        kind = ASSETS.get(path.suffix.lower())
        if not kind or not path.is_file():
            continue
        for guid in set(SCRIPT_REF.findall(path.read_bytes())):
            if guid.decode() in by_guid:
                used.setdefault(by_guid[guid.decode()], Counter())[kind] += 1
    return used


def forecast(project, output, focus=None):
    project = safe(project)
    evidence = json.loads((project/EVIDENCE).read_bytes())
    require(evidence.get('operation') == 'assemble-unity-sources', 'An assemble-unity-sources project is required')
    assemblies = sorted(evidence['assemblies'])
    dlls = {name: project/'Library/ScriptAssemblies'/(name + '.dll') for name in assemblies}
    missing = [n for n, p in dlls.items() if not p.is_file()]
    require(not missing, 'Import the project in Unity first; compiled assemblies are missing: ' + ', '.join(missing))
    focus_rows = []
    if focus is not None:
        focus_rows = json.loads(safe(focus).read_bytes())
        require(isinstance(focus_rows, list) and all(isinstance(r, dict) and {'label', 'type', 'method'} <= set(r) for r in focus_rows),
                'Focus roots are [{label, type, method}]')
    used = script_types(project, evidence['scriptsRoot'], set(assemblies))
    out = new_output(output, [project] + ([safe(focus)] if focus else []))
    job = dict(assemblies=[dict(name=n, path=str(p)) for n, p in dlls.items()],
               rootTypes=[dict(assembly=a, type=t, source=','.join(sorted(k))) for (a, t), k in sorted(used.items())],
               focus=focus_rows, output=str(out/'gap-forecast.json'))
    write_json(out/'job.json', job)
    source = files('grea.features.project').joinpath('UnityGapForecast.cs').read_text(encoding='utf-8')
    temp, dll, identity = build_roslyn_tool(source, 'UnityGapForecast.cs')
    try:
        with (out/'forecast.log').open('w', newline="\n") as log:
            result = subprocess.run([identity['dotnet'], str(dll), str(out/'job.json')], stdout=log, stderr=subprocess.STDOUT, timeout=3600)
    finally:
        temp.cleanup()
    require(result.returncode == 0 and (out/'gap-forecast.json').is_file(), 'Gap forecast failed. See ' + str(out/'forecast.log'))
    report = json.loads((out/'gap-forecast.json').read_bytes())
    first, near = Counter(), {}
    for gap in report['gaps']:
        for phase, where in gap['reached'].items():
            if 'blockedBy' in where:
                continue
            first[phase] += 1
            if where['depth'] <= NEAR_DEPTH:
                near.setdefault(phase, []).append(dict(depth=where['depth'], kind=gap['kind'], method=gap['type'] + '.' + gap['method'],
                                                       reasons=gap['reasons'][:2], path=where['path']))
    for rows in near.values():
        rows.sort(key=lambda r: (r['depth'], r['method']))
    write_json(out/'near-gaps.json', near)
    summary = dict(status='forecast', report=str(out/'gap-forecast.json'), methods=report['methods'], gapMethods=report['gapMethods'],
                   rootTypes=report['rootTypes'], serializedTypes=report['serializedTypes'], instantiatedTypes=report['instantiatedTypes'],
                   reachedMethods=report['reachedMethods'], reachedGaps=report['reachedGaps'], firstGaps=dict(first),
                   nearGaps={phase: len(rows) for phase, rows in near.items()}, near=str(out/'near-gaps.json'),
                   topReasons={phase: dict(list(reasons.items())[:8]) for phase, reasons in report['byReason'].items()})
    write_json(out/'summary.json', summary)
    return summary
