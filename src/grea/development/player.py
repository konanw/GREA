"""Launch one hash-bound local macOS Unity artifact; never attach to other processes."""
from pathlib import Path
import os
import plistlib
import subprocess
from datetime import datetime,timezone
from grea.kernel.io import safe, inside, read, load, new_output, write_json, sha
from grea.kernel.errors import fail, DevelopmentError
from .payload import verify_manifest


def run(manifest_path,output,duration=10,expected=None,*,headless=False,smoke=None,attempts=1):
    if type(headless) is not bool:
        fail('PLAYER_MODE',str(headless),'headless must be an explicit boolean')
    if smoke not in (None, 'entry', 'windows') or (headless and smoke is not None):
        fail('PLAYER_MODE', str(smoke), 'Background UI smoke requires entry or windows and cannot use --headless')
    if type(attempts) is not int or not 1 <= attempts <= 10 or (smoke is None and attempts != 1):
        fail('PLAYER_ATTEMPTS', str(attempts), 'Choose 1..10 attempts for background UI smoke')
    maximum = 14400 if smoke else 60
    if type(duration) is not int or not 1 <= duration <= maximum:
        fail('PLAYER_DURATION', str(duration), f'Explicit 1..{maximum} second process budget')
    path=safe(manifest_path)
    raw=read(path,max_bytes=128*1024**2)
    if expected!=sha(raw):
        fail('PLAYER_MANIFEST_DRIFT',str(path),'Explicit --expected-manifest must equal the reviewed artifact manifest SHA256')
    doc=load(raw,max_nodes=8_000_000)
    if not isinstance(doc,dict) or doc.get('schemaVersion')!=1 or not doc.get('sourceSha256') or not isinstance(doc.get('files'),list):
        fail('PLAYER_MANIFEST',str(path),'Expected grea-development build artifact manifest')
    root=path.parent;files={row['path']:row for row in doc['files']}
    try:verification=verify_manifest(root,path,scope='player',allow_links=True,artifact=True)
    except DevelopmentError as error:
        mapping={'PAYLOAD_DRIFT':'PLAYER_ARTIFACT_DRIFT','PAYLOAD_UNLISTED':'PLAYER_UNKNOWN_FILE','PAYLOAD_SYMLINK':'PLAYER_ARTIFACT_DRIFT','PAYLOAD_COLLISION':'PLAYER_MANIFEST_PATH'}
        fail(mapping.get(error.code,error.code),error.location,error.message)
    apps=list((root/'player').glob('*.app'))
    if len(apps)!=1:
        fail('PLAYER_APP',str(root),'Expected one app in build output')
    app=apps[0]
    info=plistlib.loads(read(app/'Contents/Info.plist'))
    name=info.get('CFBundleExecutable')
    if not isinstance(name,str) or Path(name).name!=name:
        fail('PLAYER_EXECUTABLE',str(app),'Invalid app executable')
    executable=safe(app/'Contents/MacOS'/name)
    if not os.access(executable,os.X_OK) or executable.relative_to(root).as_posix() not in files:
        fail('PLAYER_EXECUTABLE',str(executable),'Executable not owned by artifact manifest')
    if smoke and info.get('LSBackgroundOnly') is not True:
        fail('PLAY_PROBE_PLAYER_FOREGROUND', str(app), 'The Player must be packaged as LSBackgroundOnly')
    if smoke:
        from .qa_smoke_player import run_background_smoke

        def verify():
            if sha(read(path,max_bytes=128*1024**2)) != expected:
                fail('PLAYER_MANIFEST_DRIFT',str(path),'Reviewed manifest changed during smoke')
            return verify_manifest(root,path,scope='player',allow_links=True,artifact=True)

        stage = new_output(output,[root])
        result = run_background_smoke(app, stage, smoke, duration, attempts, verify)
        result.update(sourceSha256=doc['sourceSha256'], artifactManifestSha256=expected, artifactManifest=str(path),
                      artifactVerificationBefore=verification, report=str(stage/'player-result.json'))
        try:
            result['artifactVerificationAfter'] = verify()
        except ValueError as error:
            result.update(status='failed', artifactVerificationAfter='failed', artifactDiagnostic=str(error))
        write_json(stage/'player-result.json',result)
        return result
    stage=new_output(output,[root]);stopped=False
    mode_args=['-batchmode','-nographics'] if headless else ['-screen-fullscreen','0','-screen-width','750','-screen-height','1334']
    args=[str(executable),*mode_args,'-logFile',str(stage/'player.log')]
    environment=dict(os.environ)
    removed=[name for name in ('GREA_DEVELOPMENT_NATIVE_JOB','GREA_DEVELOPMENT_ADOPT_JOB','GREA_RECOVERY_ADOPT_JOB',
                               'GREA_QA_SMOKE_MODE') if name in environment]
    for name in removed:environment.pop(name)
    started=datetime.now(timezone.utc).isoformat()
    launch=dict(executable=str(executable),executableSha256=files[executable.relative_to(root).as_posix()]['sha256'],
                appRoot=str(app),artifactManifest=str(path),artifactManifestSha256=expected,sourceSha256=doc['sourceSha256'],
                startedUtc=started,budgetSeconds=duration,runDirectory=str(stage),removedStaleControlVariables=removed,
                headless=headless,arguments=args,requestedViewport=None if headless else dict(width=750,height=1334),
                saveIsolation='not_claimed; project-specific save adapter required',isolation='fresh evidence directory and own bounded process')
    with (stage/'console.log').open('w', newline="\n") as log:
        process=subprocess.Popen(args,cwd=app,env=environment,stdout=log,stderr=subprocess.STDOUT)
        write_json(stage/'process.json',dict(launch,pid=process.pid,owned=True,exited=False))
        try:code=process.wait(timeout=duration)
        except subprocess.TimeoutExpired:
            stopped=True;process.terminate()
            try:code=process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill();code=process.wait(timeout=10)
        except BaseException:
            process.terminate()
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=10)
            raise
    result=dict(status='ok' if stopped or code==0 else 'failed',pid=process.pid,exitCode=code,
                stoppedByBudget=stopped,sourceSha256=doc['sourceSha256'],artifactManifestSha256=sha(read(path)),
                player=('launched headless and bounded; graphics/input/gameplay not validated' if headless else 'launched and bounded; gameplay/physical input/visual verdicts require separate evidence'),
                report=str(stage/'player-result.json'))
    write_json(stage/'process.json',dict(launch,pid=process.pid,owned=True,exited=True,exitCode=code))
    try:
        post=verify_manifest(root,path,scope='player',allow_links=True,artifact=True)
        result.update(artifactVerificationBefore=verification,artifactVerificationAfter=post,launch=launch)
    except ValueError as error:
        result.update(status='failed',artifactVerificationAfter='failed',diagnostic=str(error),launch=launch)
    write_json(stage/'player-result.json',result)
    return result
