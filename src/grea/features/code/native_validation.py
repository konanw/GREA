"""Pinned Unity validation fixtures and process receipts for recovered code."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from grea.kernel.io import safe, new_output, write_json
from grea.development.adoption import native_lock
from grea.recovery.code.wasm.unity_method_overlay import pinned
from grea.kernel.unity_version import require_project


def run(args):
    manifest=safe(args.manifest);raw=pinned(manifest,args.expected_manifest)
    if len(raw)>4*1024**2:raise ValueError('Native validation request exceeds budget')
    spec=json.loads(raw);project=safe(args.project);base=manifest.parent
    if spec.get('schemaVersion')!=1:raise ValueError('Expected native validation schemaVersion1')
    editor=safe(spec['editor']['path']);pinned(editor,spec['editor']['sha256'])
    method=spec['executeMethod'];timeout=spec.get('timeoutSeconds',900)
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+',method)or type(timeout)is not int or not 10<=timeout<=1800:raise ValueError('Bounded native execution method/timeout required')
    if not(project/'ProjectSettings/ProjectVersion.txt').is_file():raise ValueError('Unity project identity missing')
    fixtures=spec.get('fixtures',[]);inputs=spec.get('inputs',[]);expected=spec.get('expectedResult',{})
    if not isinstance(fixtures,list)or not 1<=len(fixtures)<=64 or not isinstance(inputs,list)or len(inputs)>64:raise ValueError('Bounded validation files required')
    if not isinstance(expected,dict)or expected.get('passed')is not True or expected.get('playMode')is not True:raise ValueError('Actual Play Mode pass receipt required')
    prepared={};input_files={}
    for row in fixtures:
        rel=Path(row['asset']);target=project/rel
        if rel.is_absolute()or '..'in rel.parts or '\\'in row['asset']or not rel.as_posix().startswith('Assets/Game/')or target.suffix!='.cs'or any(p.is_symlink()for p in [target,*target.parents])or not target.parent.is_dir()or target in prepared or target.exists()or Path(str(target)+'.meta').exists():raise ValueError('Validation fixture must use an unoccupied existing asset directory')
        data=pinned(safe(base/row['source']['path']),row['source']['sha256'])
        if len(data)>2*1024**2:raise ValueError('Validation fixture exceeds budget')
        prepared[target]=data
    for row in inputs:
        name=row['name']
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',name) or name in input_files or name in {'process.json','guard.json','result.json','validation.json','before.json','request.json','unity.log','process.log','fixtures'}:raise ValueError('Invalid validation input name')
        input_files[name]=pinned(safe(base/row['source']['path']),row['source']['sha256'])
    for row in spec.get('protectedFiles',[]):
        rel=Path(row['asset'])
        if rel.is_absolute() or '..' in rel.parts or '\\' in row['asset'] or not rel.as_posix().startswith(('Assets/','Packages/','ProjectSettings/')):raise ValueError('Invalid protected source path')
        pinned(safe(project/rel),row['sha256'])
    native_lock(project)
    out=new_output(args.output,[manifest]);digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    before={p.relative_to(project).as_posix():digest(p)for folder in ['Assets/Game/Scripts','Assets/Game/Editor','Packages','ProjectSettings']for p in(project/folder).rglob('*')if p.is_file()}
    write_json(out/'before.json',before);write_json(out/'request.json',spec)
    for name,data in input_files.items():(out/name).write_bytes(data)
    (out/'fixtures').mkdir()
    for i,(target,data) in enumerate(prepared.items()):(out/'fixtures'/f'{i:02d}-{target.name}').write_bytes(data)
    process=None;started=time.monotonic();receipt={};installed=[]
    try:
        for target,data in prepared.items():target.write_bytes(data);installed.append(target)
        env=dict(os.environ,GREA_VALIDATION_OUTPUT=str(out),GREA_VALIDATION_INPUT=str(out),GREA_PLATFORM_OUTPUT=str(out),GREA_PLATFORM_INPUT=str(out))
        with(out/'process.log').open('w', newline="\n")as log:
            require_project(project)
            process=subprocess.Popen([str(editor),'-batchmode','-nographics','-projectPath',str(project),'-executeMethod',method,'-logFile',str(out/'unity.log')],env=env,stdout=log,stderr=subprocess.STDOUT)
            try:exit_code=process.wait(timeout=timeout);timed_out=False
            except subprocess.TimeoutExpired:process.kill();exit_code=process.wait();timed_out=True
        receipt=dict(exitCode=exit_code,timedOut=timed_out,seconds=time.monotonic()-started,processExited=True);write_json(out/'process.json',receipt)
    finally:
        # Cleanup only after the actual process has exited, including timeouts.
        if process is not None and process.poll()is None:process.kill();process.wait()
        for target in installed:target.unlink(missing_ok=True);Path(str(target)+'.meta').unlink(missing_ok=True)
        changed=[rel for rel,h in before.items()if not(project/rel).is_file()or digest(project/rel)!=h]
        after={p.relative_to(project).as_posix() for folder in ['Assets/Game/Scripts','Assets/Game/Editor','Packages','ProjectSettings'] for p in (project/folder).rglob('*') if p.is_file()}
        added=sorted(after-set(before))
        unexpected=[rel for rel in added if not (rel.endswith('.meta') and (project/rel[:-5]).is_dir())]
        guard=dict(checked=len(before),changed=changed,addedFiles=added,unexpectedAddedFiles=unexpected,helpersRemoved=all(not p.exists()and not Path(str(p)+'.meta').exists()for p in installed));write_json(out/'guard.json',guard)
    try:result=json.loads((out/'result.json').read_text()) if(out/'result.json').is_file()else{}
    except (ValueError,UnicodeError):result=dict(parseError='Malformed native result')
    if not isinstance(result,dict):result=dict(parseError='Native result is not an object')
    passed=receipt.get('exitCode')==0 and not receipt.get('timedOut')and not changed and not unexpected and guard['helpersRemoved']and all(result.get(k)==v for k,v in expected.items())
    summary=dict(status='passed'if passed else'failed',passed=passed,nativeResult=result,process=receipt,guard=guard,originalSourceExecuted=False,request=dict(path=str(manifest),sha256=args.expected_manifest),project=str(project),report=str(out/'validation.json'))
    write_json(out/'validation.json',summary);return summary


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('project','manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    return Command('code','run-method-validation',(),parser,dict(command='code',action='run-method-validation'),'Run pinned project-specific behavior fixtures in Unity Play Mode with protected-source checks, actual process exit and cleanup; never imply untested method adoption.',structured(lambda args:development_result(args,operation=run)))
