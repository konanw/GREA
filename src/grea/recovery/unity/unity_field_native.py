"""Batch-mode save and independent cold reopen for verified release TypeTree exports."""
from pathlib import Path
import re
import shutil
import subprocess
import time

from grea.recovery.io import inside, new_output, safe, write_json
from grea.recovery.layout.standard import find_analysis
from grea.recovery.providers.assetripper import TARGET_VERSION, fingerprint
from grea.recovery.unity.recover_unity import CODE_SUFFIXES
from grea.recovery.unity.unity_export_object_map import source_plan
from grea.recovery.unity.unity_field_readback import editor_request, evaluate
from grea.recovery.unity.unity_field_scripts import CATALOG
from grea.recovery.unity.unity_native import document, owned, require
from grea.kernel.unity_version import require_project


def check_code(project):
    moves = document(find_analysis(project, 'unity-relocation.json'))['moves']
    paths = {r['source']: r['target'] for r in moves}
    quarantine = document(find_analysis(project, 'unity-code-quarantine.json'))
    known = {r['path']: r['sha256'] for r in quarantine['schemaApplied']}
    known.update(document(find_analysis(project, 'unity-field-scripts.json'))['generatedHashes'])
    scripts = {p.relative_to(project).as_posix(): fingerprint(p) for p in (project/'Assets').rglob('*')
               if p.is_file() and p.suffix.lower() in CODE_SUFFIXES}
    require(scripts == {paths.get(k, k): v for k, v in known.items()}, 'Unverified executable in native candidate')
    catalog = document(CATALOG)
    package = document(project/'Packages/manifest.json')
    require(set(package) == {'dependencies'} and all((k.startswith('com.unity.modules.') and v == '1.0.0') or
            (k == catalog['package'] and v == catalog['version']) for k, v in package['dependencies'].items()),
            'Unverified native package dependency')


def execute(project, output, editor, budget, exports):
    project, editor = safe(project), safe(editor)
    require(editor.is_file() and editor.name in ('Unity', 'Unity.exe'), 'Exact Unity executable required')
    seal, _ = owned(project)
    check_code(project)
    lookup, entries = source_plan(project, exports)
    request = editor_request(entries)
    require(bool(request['assets']), 'No native asset with a verified serialized object identity')
    out = new_output(output, [project, editor])
    work = out/'UnityProject'
    for name in ('Assets', 'Packages', 'ProjectSettings'):
        shutil.copytree(project/name, work/name)
    helper = Path(__file__).parents[1]/'targets/unity_source'
    for sub, name in [('Editor', 'UnitySerializedFieldReadback.cs'), ('', 'GreaOriginalSerializedFields.cs')]:
        dest = work/'Assets/GreaRecoverySerialization'/sub/name
        require(not dest.parent.is_file() and not dest.exists() and not dest.with_suffix('.cs.meta').exists(), 'Occupied native helper path')
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(helper/name, dest)
    write_json(work/'field-readback-request.json', request)
    result = dict(schemaVersion=1, profile='unity-serialized-field-save-reopen-v1', status='started',
                  candidateManifestSha256=seal, processExited=False, phases=[], visual='not_run', business='not_run')
    receipt = out/'execution-result.json'
    deadline = time.monotonic()+budget
    snapshots = {}
    write_json(receipt, result)
    try:
        for phase in ('save', 'reopen'):
            log = out/(phase+'.log')
            with (out/(phase+'-console.log')).open('w', newline="\n") as console:
                require_project(work)
                process = subprocess.run([str(editor), '-batchmode', '-nographics', '-quit', '-projectPath', str(work),
                    '-executeMethod', 'Grea.Recovery.SerializedFieldReadback.'+phase.title(), '-logFile', str(log)],
                    cwd=work, stdout=console, stderr=subprocess.STDOUT, timeout=max(.01, deadline-time.monotonic()))
            messages = set()
            if log.exists():
                with log.open(encoding='utf-8', errors='replace') as stream:
                    for line in stream:
                        if re.match(r'^(?:[A-Za-z.]+Exception:|.*\berror CS\d+:|Aborting batchmode)', line):
                            messages.add(line.strip()[:400])
            result['phases'].append(dict(phase=phase, exitCode=process.returncode, log=log.name, diagnostics=sorted(messages)))
            write_json(receipt, result)
            rb = work/('field-readback-'+phase+'.json')
            require(process.returncode == 0 and rb.is_file(), 'Native '+phase+' failed; see '+log.name)
            data = document(rb)
            require(data.get('version') == TARGET_VERSION and not data.get('error') and data.get('phase') == phase,
                    'Native version or readback failed: '+str(data.get('error', '')))
            require(phase != 'save' or data.get('saved') == request['assets'], 'Incomplete native asset save')
            snapshots[phase] = data
        details = evaluate(lookup, entries, snapshots['save'], snapshots['reopen'])
        require(owned(project)[0] == seal, 'Conversion candidate changed during native execution')
        write_json(out/'field-verification.json', details)
        complete = all(r['completeObjects'] == r['objects'] for r in details['byLayout'].values())
        result.update(status='serialized_fields_verified' if complete else 'serialized_fields_partially_verified',
                      byLayout=details['byLayout'], verification='field-verification.json', project='UnityProject')
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        result.update(status='failed', error=str(error)[:4096])
    finally:
        result['processExited'] = True
        write_json(receipt, result)
    return result
