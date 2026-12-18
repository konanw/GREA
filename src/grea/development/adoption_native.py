# Derived from the original recovery tool's frozen source; MIT notice in licenses/RECOVERY-ORIGIN-MIT.txt.
"""Bounded, owned Editor child for adoption; only the Editor mutates assets."""
from pathlib import Path
from datetime import datetime,timezone,timedelta
import os
import subprocess
import signal
import time
import threading
import plistlib
from grea.kernel.io import safe, inside, read, load, sha, encoded, write_json
from grea.kernel.errors import fail
from grea.kernel.output_limits import digest_file
from .adoption import prepare,commit_state,project_files,checked_plan,STATE,native_lock,compile_operation
from grea.kernel.unity_version import UNITY_EDITOR, require_project

HELPER_ROOT = 'Assets/GreaDevelopmentAdoption'
HELPER = HELPER_ROOT+'/Editor/GreaDevelopmentAdoption.cs'


def helper(target):
    source=Path(__file__).parent/'targets/GreaDevelopmentAdoption.cs';dest=inside(target,HELPER)
    if inside(target,HELPER_ROOT).exists() or inside(target,HELPER_ROOT+'.meta').exists():
        fail('ADOPT_HELPER_CONFLICT',str(dest),'Temporary helper directory already exists')
    dest.parent.mkdir(parents=True);dest.write_bytes(source.read_bytes());return sha(source.read_bytes())


def cleanup(target,identity):
    dest=inside(target,HELPER)
    if not dest.exists():
        if inside(target,HELPER_ROOT).exists():fail('ADOPT_HELPER_DRIFT',HELPER_ROOT,'Temporary helper disappeared but its directory remains')
        return
    if digest_file(dest)!=identity:fail('ADOPT_HELPER_DRIFT',str(dest),'Temporary helper changed; retained for inspection')
    directory=inside(target,HELPER_ROOT)
    allowed={HELPER,HELPER+'.meta',HELPER_ROOT+'/Editor.meta'}
    if any(p.is_file() and p.relative_to(target).as_posix() not in allowed for p in directory.rglob('*')):
        fail('ADOPT_HELPER_DRIFT',str(directory),'Unknown helper directory content')
    for p in sorted(directory.rglob('*'),key=lambda p:len(p.parts),reverse=True):
        if p.is_file():p.unlink()
        elif p.is_dir():p.rmdir()
    directory.rmdir();meta=inside(target,HELPER_ROOT+'.meta')
    if meta.exists():meta.unlink()


def job_spec(stage,plan,journal,mode,budget):
    operations=[]
    for op in plan['operations']:
        before=op.get('before') or {};after=op['after']
        operations.append(dict(action=op['action'],source=op['source'],target=op['target'],guid=op['guid'],
            compileStage=compile_operation(op),
            beforeFileHash=(before.get('file') or {}).get('sha256'),beforeMetaHash=(before.get('meta') or {}).get('sha256'),
            afterFileHash=after['file']['sha256'],afterMetaHash=(after.get('meta') or {}).get('sha256'),
            preserveLocalIds=op['action']=='move' and before['file']['sha256']==after['file']['sha256']))
    changed={p for op in plan['operations'] for p in (op['source'],op['target'])}
    watch=sorted(p for p in plan['targetFiles'] if p.endswith(('.prefab','.unity')) and p not in changed)[:128]
    sdk_migration=plan.get('managedAssemblyMigration')
    return dict(targetRoot=plan['targetRoot'],stage=str(stage),mode=mode,planSha256=journal['planSha256'],operations=operations,watch=watch,intakeNewScripts=plan.get('intakeNewScripts',[]),intakeEngineObjects=plan.get('intakeEngineObjects',[]),intakeRetainedAssemblies=plan.get('intakeRetainedAssemblies',[]),watcherBeforeSha256=journal.get('watcherBeforeSha256'),watcherCompiledSha256=journal.get('watcherCompiledSha256'),codeRestored=journal.get('codeRestored',False),sdkMigrationEnabled=sdk_migration is not None,sdkMigration=sdk_migration,
                budgetSeconds=budget,deadlineUtc=(datetime.now(timezone.utc)+timedelta(seconds=budget)).isoformat())


def run_child(stage,plan,journal,editor,mode,budget):
    if threading.current_thread() is not threading.main_thread():raise ValueError('Adoption child requires main-thread signal ownership')
    target=safe(plan['targetRoot']);native_lock(target)
    spec=job_spec(stage,plan,journal,mode,budget);path=stage/('job-'+mode+'.json');write_json(path,spec)
    from .native_environment import editor_environment
    require_project(target)
    env=editor_environment('GREA_DEVELOPMENT_ADOPT_JOB',path);args=[str(editor),'-batchmode','-nographics','-projectPath',str(target),'-executeMethod','GreaDevelopmentAdoption.Run','-logFile',str(stage/(mode+'.log'))]
    interrupted=[];handlers={};process=None;end=time.monotonic()+budget+90
    try:
        with (stage/(mode+'-console.log')).open('w', newline="\n") as stream:
            process=subprocess.Popen(args,env=env,cwd=target,stdout=stream,stderr=subprocess.STDOUT)
            journal.update(state='native-'+mode,pid=process.pid,processExited=False);write_json(stage/'journal.json',journal)
            for number in (signal.SIGINT,signal.SIGTERM):handlers[number]=signal.signal(number,lambda n,f:interrupted.append(n))
            while process.poll() is None and time.monotonic()<end and not interrupted:time.sleep(.25)
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=30)
                except subprocess.TimeoutExpired:pass
            journal.update(processExited=process.poll() is not None,exitCode=process.poll());write_json(stage/'journal.json',journal)
    finally:
        for number,handler in handlers.items():signal.signal(number,handler)
    if not journal['processExited']:fail('ADOPT_EXIT_PENDING',str(stage),'Owned Editor has not exited; inspect before recovery')
    output=stage/('native-'+mode+'.json')
    result=load(read(output)) if output.exists() else {}
    accepted=('staged',) if mode=='code' else ('verified','rolled-back')
    if journal.get('exitCode')!=0 or result.get('status') not in accepted or result.get('planSha256')!=journal['planSha256']:
        journal['state']='recovery-required';write_json(stage/'journal.json',journal)
        fail('ADOPT_NATIVE_FAILED',str(stage),'Native step failed; inspect native logs and use grea-development adopt rollback for recorded writes')
    return result


def execute(plan_path,output,editor,budget=1200,expected=None):
    from .native_environment import editor_environment
    editor_environment('GREA_DEVELOPMENT_ADOPT_JOB', output)
    if type(budget)is not int or not 1<=budget<=1200:fail('ADOPT_BUDGET',str(budget),'Expected 1..1200 seconds per Editor step')
    plan,_=checked_plan(plan_path,expected)
    if not plan['targetProfile'].startswith('unity-'):fail('ADOPT_NATIVE_UNSUPPORTED',plan['targetProfile'],'Creator execution requires its asset-db adapter; preview is available')
    editor=safe(editor)
    if editor.name not in ('Unity','Unity.exe') or not editor.is_file():fail('ADOPT_EDITOR',str(editor),'Expected existing Unity Editor executable')
    if os.name=='posix' and editor.parent.name=='MacOS':
        metadata=editor.parent.parent/'Info.plist'
        if not metadata.is_file() or plistlib.loads(metadata.read_bytes()).get('CFBundleVersion')!=UNITY_EDITOR:
            fail('ADOPT_EDITOR_VERSION',str(editor),f'Expected installed Unity {UNITY_EDITOR}; no project upgrade is performed')
    stage,plan,journal=prepare(plan_path,output,expected);target=safe(plan['targetRoot'])
    from .transaction_fs import lock
    with lock(target):
        fingerprint=helper(target);journal['helperSha256']=fingerprint;write_json(stage/'journal.json',journal)
        try:
            if any(compile_operation(op) for op in plan['operations']):
                run_child(stage,plan,journal,editor,'code',budget)
            applied=run_child(stage,plan,journal,editor,'apply',budget)
            reopened=run_child(stage,plan,journal,editor,'verify',budget)
            cleanup(target,fingerprint)
            return commit_state(stage,plan,journal,native_summary(stage,plan,applied,reopened))
        except BaseException:
            journal['state']='recovery-required';write_json(stage/'journal.json',journal)
            if journal.get('processExited'):
                try:cleanup(target,fingerprint)
                except Exception as error:
                    journal['cleanupError']=str(error);write_json(stage/'journal.json',journal)
            raise


def native_summary(stage,plan,applied,reopened):
    sdk_after=reopened.get('sdkAfterMonoScripts',[])
    sdk_inactive_configured=bool((plan.get('managedAssemblyMigration') or {}).get('retainedInactiveAssemblies'))
    return dict(status='verified',saveReopen=True,assets=len(reopened['assets']),referencesPreserved=reopened['referencesPreserved'],compilerInputs=sum(compile_operation(op) for op in plan['operations']),compilationBoundary='separate-editor-start' if (stage/'native-code.json').exists() else 'no-compiler-input-changes',sdkAssembliesVerified=reopened.get('sdkAssembliesVerified',False),sdkReferencesVerified=reopened.get('sdkReferencesVerified',False),sdkBeforeMonoScripts=len(reopened.get('sdkBeforeMonoScripts',[])),sdkAfterMonoScripts=len(sdk_after),sdkAssemblyModuleBindingsVerified=sum(x.get('moduleLoadStatus')=='verified' for x in sdk_after),sdkAssemblyModuleBindingsNotObserved=sum(x.get('moduleLoadStatus')=='notObserved' for x in sdk_after),sdkInactiveAssembliesConfigured=sdk_inactive_configured,sdkInactiveAssembliesVerified=reopened.get('sdkInactiveAssembliesVerified',False) if sdk_inactive_configured else None,sdkBeforeInactiveAssemblies=len(reopened.get('sdkBeforeInactiveAssemblies',[])),sdkAfterInactiveAssemblies=len(reopened.get('sdkAfterInactiveAssemblies',[])),sdkReferenceMappingsApplied=len(applied.get('sdkReferenceMappingsApplied',[])),scope='changed assets and up to 128 untouched prefab/scene direct dependencies')


def finalize(transaction,editor,budget=1200,canonicalize_parent_case=False):
    """Reopen a fully applied transaction whose final state commit failed."""
    from .native_environment import editor_environment
    from grea.kernel.candidate_snapshot import snapshot, verify
    from .transaction_fs import lock
    editor_environment('GREA_DEVELOPMENT_ADOPT_JOB',transaction)
    stage=safe(transaction);plan,digest=checked_plan(stage/'adoption-plan.json')
    journal=load(read(stage/'journal.json',max_bytes=128*1024**2),max_nodes=8_000_000)
    if journal.get('state')!='recovery-required' or not journal.get('processExited') or journal.get('planSha256')!=digest:
        fail('ADOPT_FINALIZE_STATE',str(stage),'Expected an exited transaction awaiting final state commit')
    if type(budget)is not int or not 1<=budget<=1200:fail('ADOPT_BUDGET',str(budget),'Expected 1..1200 seconds')
    target=safe(plan['targetRoot']);native_lock(target);editor=safe(editor)
    if editor.name not in ('Unity','Unity.exe') or not editor.is_file():fail('ADOPT_EDITOR',str(editor),'Expected an existing Unity Editor executable')
    if not plan['targetProfile'].startswith('unity-'):fail('ADOPT_NATIVE_UNSUPPORTED',plan['targetProfile'],'Unity target required')
    if os.name=='posix' and editor.parent.name=='MacOS':
        metadata=editor.parent.parent/'Info.plist'
        if not metadata.is_file() or plistlib.loads(metadata.read_bytes()).get('CFBundleVersion')!=UNITY_EDITOR:
            fail('ADOPT_EDITOR_VERSION',str(editor),f'Expected installed Unity {UNITY_EDITOR}')
    applied=load(read(stage/'native-apply.json',max_bytes=128*1024**2),max_nodes=8_000_000)
    previous=load(read(stage/'native-verify.json',max_bytes=128*1024**2),max_nodes=8_000_000)
    if any(r.get('status')!='verified' or r.get('planSha256')!=digest or len(r.get('assets',[]))!=len(plan['operations']) for r in (applied,previous)):
        fail('ADOPT_FINALIZE_STATE',str(stage),'Both apply and independent reopen must have verified every operation')
    source=Path(__file__).parent/'targets/GreaDevelopmentAdoption.cs'
    if digest_file(source)!=journal.get('helperSha256'):
        fail('ADOPT_FINALIZE_HELPER',str(stage),'Native helper differs from the executed transaction')
    incoming,manifest,files,identity=snapshot(plan['candidateRoot'])
    if identity!=plan['incomingManifestSha256']:fail('ADOPT_SOURCE_CHANGED',str(incoming),'Frozen candidate manifest changed')
    verify(incoming,files)
    state=inside(target,STATE)
    if (digest_file(state) if state.exists() else None)!=plan['targetStateSha256']:
        fail('ADOPT_BASELINE_STALE',str(target),'A different adoption state exists')
    with lock(target):
        fingerprint=helper(target)
        try:
            reopened=run_child(stage,plan,journal,editor,'verify',budget)
            cleanup(target,fingerprint)
            return commit_state(stage,plan,journal,native_summary(stage,plan,applied,reopened),canonicalize_existing_parents=canonicalize_parent_case)
        except BaseException:
            journal['state']='recovery-required';write_json(stage/'journal.json',journal)
            if journal.get('processExited'):cleanup(target,fingerprint)
            raise


def recover(transaction,editor,budget=1200):
    from .native_environment import editor_environment
    editor_environment('GREA_DEVELOPMENT_ADOPT_JOB', transaction)
    stage=safe(transaction);plan,digest=checked_plan(stage/'adoption-plan.json');journal=load(read(stage/'journal.json',max_bytes=128*1024**2),max_nodes=8_000_000)
    if journal.get('planSha256')!=digest or not journal.get('processExited') or journal.get('state') not in ('complete','prepared','recovery-required'):
        fail('ADOPT_RECOVERY_STATE',str(stage),'Expected an exited complete or recoverable transaction')
    if type(budget)is not int or not 1<=budget<=1200:fail('ADOPT_BUDGET',str(budget),'Expected 1..1200 seconds')
    target=safe(plan['targetRoot']);native_lock(target)
    if journal['state'] in ('prepared','recovery-required') and not (stage/'native-apply.json').exists() and not (stage/'native-code.json').exists():
        if inside(target,HELPER_ROOT).exists():fail('ADOPT_RECOVERY_HELPER_UNKNOWN',str(target),'Inspect retained helper ownership before recovery')
        # Compilation failed before our method entered. Confirm every affected
        # path is still at its exact before-image before declaring no writes.
        current=project_files(target,plan['targetProfile'])
        for op in plan['operations']:
            for kind,suffix in (('file',''),('meta','.meta')):
                expected=(op.get('before') or {}).get(kind)
                path=(op['source'] or op['target'])+suffix
                observed=current.get(path)
                if (observed or {}).get('sha256')!=(expected or {}).get('sha256'):
                    fail('ADOPT_RECOVERY_CONFLICT',path,'No native journal and target differs from before-image')
                if op['source'] and op['target']!=op['source'] and op['target']+suffix in current:
                    fail('ADOPT_RECOVERY_CONFLICT',op['target'],'Move destination exists without native journal')
        journal.update(state='rolled-back',recovery='no-native-method-entry; affected paths unchanged')
        write_json(stage/'journal.json',journal)
        return dict(status='rolled-back',restored=0,report=str(stage/'journal.json'))
    from .transaction_fs import lock,atomic
    with lock(target):
        # Post-completion rollback must not overwrite any later development.
        if journal['state']=='complete' and project_files(target,plan['targetProfile'])!=journal.get('targetFilesAfter'):
            fail('ADOPT_ROLLBACK_CONFLICT',str(target),'Target changed after adoption')
        state=inside(target,STATE)
        if journal.get('afterStateSha256') and (not state.exists() or digest_file(state)!=journal['afterStateSha256']):
            fail('ADOPT_ROLLBACK_CONFLICT',str(state),'Later adoption state exists')
        if (stage/'native-code.json').exists():
            restore_code(stage,plan,journal)
        fingerprint=helper(target)
        try:
            result=run_child(stage,plan,journal,safe(editor),'rollback',budget);cleanup(target,fingerprint)
            before=stage/'before-state.json'
            if before.exists():atomic(state,read(before,max_bytes=128*1024**2))
            elif state.exists():state.unlink()
            journal['state']='rolled-back';write_json(stage/'journal.json',journal)
            return dict(status='rolled-back',restored=len(result['restored']),report=str(stage/'journal.json'))
        except BaseException:
            if journal.get('processExited'):cleanup(target,fingerprint)
            journal['state']='recovery-required';write_json(stage/'journal.json',journal);raise


def restore_code(stage,plan,journal):
    """Restore only exact recorded compiler before-images while the Editor is closed.

    This deliberately precedes helper compilation. A broken new source cannot
    otherwise run its own native recovery method. All guards are checked before
    the first write; subsequent retries accept exact before-images as well.
    """
    from .transaction_fs import atomic
    target=safe(plan['targetRoot']);project_files(target,plan['targetProfile'])
    reports=[]
    for name in ('native-code.json','native-apply.json'):
        path=stage/name
        if path.exists():
            report=load(read(path,max_bytes=128*1024**2),max_nodes=8_000_000)
            if report.get('planSha256')!=journal['planSha256']:fail('ADOPT_RECOVERY_STATE',name,'Native checkpoint belongs to another plan')
            reports.append(report)
    written=set(i for report in reports for i in report.get('written',[]))
    actions=[]
    for i in sorted(written,reverse=True):
        if type(i)is not int or not 0<=i<len(plan['operations']):fail('ADOPT_RECOVERY_STATE',str(i),'Invalid native operation index')
        op=plan['operations'][i]
        if not compile_operation(op):continue
        for kind,suffix in (('file',''),('meta','.meta')):
            before=(op.get('before') or {}).get(kind);after=op['after'].get(kind)
            b=(before or {}).get('sha256');a=(after or {}).get('sha256')
            source=inside(target,op['source']+suffix) if op['source'] else None
            dest=inside(target,op['target']+suffix)
            h=lambda p:digest_file(p) if p is not None and p.is_file() else None
            if source is not None and source!=dest:
                if h(source) not in (None,b) or h(dest) not in (None,a) or source.exists() and dest.exists() or b is not None and not source.exists() and not dest.exists():
                    fail('ADOPT_ROLLBACK_CONFLICT',op['target']+suffix,'Compiler input has later or ambiguous changes')
            elif h(dest) not in (b,a):
                fail('ADOPT_ROLLBACK_CONFLICT',op['target']+suffix,'Compiler input changed after recorded staging')
            backup=stage/f'before/{i}/{kind}'
            if b is not None and (not backup.is_file() or digest_file(backup)!=b):
                fail('ADOPT_RECOVERY_BEFORE_IMAGE',str(backup),'Compiler before-image changed')
            actions.append((source,dest,backup,b))
    journal['codeRestoreState']='guarded';write_json(stage/'journal.json',journal)
    for source,dest,backup,b in actions:
        if source is not None and b is not None:atomic(source,read(backup,max_bytes=128*1024**2))
        elif source is not None and source.exists():source.unlink()
        if source!=dest and dest.exists():dest.unlink()
        if source==dest and b is None and dest.exists():dest.unlink()
    journal.update(codeRestored=True,codeRestoreState='restored');write_json(stage/'journal.json',journal)
