"""Prepare the complete pinned draft corpus in an isolated Unity diagnostic project."""
from pathlib import Path, PurePosixPath
import re
import json
from grea.recovery.io import safe, read, load, sha, write_json, new_output
from grea.recovery.sources.compiled import fail


GATE = b'''using System.IO;
using UnityEditor;
namespace Grea.Validation {
public static class DraftCompilationGate {
 public static void Run() {
  File.WriteAllText(Path.GetFullPath("native-result.json"),
   "{\\"status\\":\\"compiled\\",\\"behavior\\":\\"not_run\\",\\"adoptedMethods\\":0}");
  EditorApplication.Exit(0);
 }
}}
'''


def prepare(audit_path, expected_audit, template_project, output, *, dynamic_binder=False, assembly_references=None):
    references=[] if assembly_references is None else assembly_references
    if (type(dynamic_binder) is not bool or not isinstance(references,list) or len(references)>64
        or any(not isinstance(name,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,159}',name) or name=='Grea.Recovery.Candidates' for name in references)
        or len(set(references))!=len(references) or (references and not dynamic_binder)):
        fail('DRAFT_VALIDATION_REFERENCES','assembly_references','Expected unique explicit assembly names with dynamic-binder enabled')
    audit_path=safe(audit_path);raw=read(audit_path, max_bytes=128*1024**2)
    if sha(raw)!=expected_audit:fail('DRAFT_VALIDATION_IDENTITY',str(audit_path),'Audit report SHA differs')
    report=load(raw)
    if report.get('status')!='audited_candidates_not_adopted':
        fail('DRAFT_VALIDATION_INPUT',str(audit_path),'Complete draft audit required')
    sources=report.get('sources',[])
    if not isinstance(sources,list) or not 1<=len(sources)<=64:
        fail('DRAFT_VALIDATION_INPUT','sources','Expected 1..64 audited source candidates')
    template=safe(template_project)
    files={};pins=[];origins=[];seen=set();source_count=0
    for source in sources:
        root=safe(source['path']);manifest_raw=read(root/'manifest.json',max_bytes=128*1024**2)
        if sha(manifest_raw)!=source['manifestSha256']:
            fail('DRAFT_VALIDATION_IDENTITY',str(root),'Candidate manifest differs from audit')
        manifest=load(manifest_raw)
        if manifest.get('candidateKind')!='full-source-csharp-drafts':
            fail('DRAFT_VALIDATION_INPUT',str(root),'Expected a whole-source draft candidate')
        identity=source['sourceSha256']
        if not isinstance(identity,str) or not re.fullmatch(r'[0-9a-f]{64}',identity):
            fail('DRAFT_VALIDATION_IDENTITY',str(identity),'Expected a source SHA256 identity')
        if identity in seen:fail('DRAFT_VALIDATION_DUPLICATE',identity,'Source included twice')
        seen.add(identity)
        for row in manifest['files']:
            relative=row['path'];parts=PurePosixPath(relative).parts
            if not parts or PurePosixPath(relative).is_absolute() or '..' in parts or str(PurePosixPath(relative))!=relative or '\\' in relative:
                fail('DRAFT_VALIDATION_PATH',relative,'Unsafe candidate path')
            if not relative.endswith('.cs'):continue
            path=safe(root/relative);data=read(path)
            if len(data)!=row['bytes'] or sha(data)!=row['sha256']:
                fail('DRAFT_VALIDATION_IDENTITY',str(path),'Candidate source changed')
            target='Assets/Game/Scripts/Domain/RecoveredCandidates/'+identity+'/'+relative
            if target in files:fail('DRAFT_VALIDATION_DUPLICATE',relative,'Duplicate source path')
            files[target]=data;source_count+=1
            pins.append((path,sha(data)))
            origins.append(dict(sourcePath=str(path),sourceSha256=sha(data),targetPath=target))
    if not source_count or source_count!=report['totals']['csharpFiles']:
        fail('DRAFT_VALIDATION_COVERAGE','sources','All audited C# files must be staged exactly once')
    for directory in ('Packages','ProjectSettings'):
        base=safe(template/directory)
        if not base.is_dir():fail('DRAFT_VALIDATION_TEMPLATE',str(base),'Unity template directory missing')
        for path in sorted(base.rglob('*')):
            safe(path)
            if not path.is_file():continue
            # Never copy a package cache or embedded executable from a template.
            if directory=='Packages' and path.name not in ('manifest.json','packages-lock.json'):
                fail('DRAFT_VALIDATION_TEMPLATE',str(path),'Embedded packages require an explicit dependency intake')
            data=read(path);files[path.relative_to(template).as_posix()]=data;pins.append((path,sha(data)))
    if 'ProjectSettings/ProjectVersion.txt' not in files or 'Packages/manifest.json' not in files:
        fail('DRAFT_VALIDATION_TEMPLATE',str(template),'Unity version and package manifest required')
    dependencies=load(files['Packages/manifest.json']).get('dependencies',{})
    if any(str(value).startswith('file:') for value in dependencies.values()):
        fail('DRAFT_VALIDATION_TEMPLATE','Packages/manifest.json','Local package references need an explicit relocation contract')
    files['Assets/Game/Editor/Validation/DraftCompilationGate.cs']=GATE
    if dynamic_binder:
        assembly_root='Assets/Game/Scripts/Domain/RecoveredCandidates/'
        files[assembly_root+'Grea.Recovery.Candidates.asmdef']=(json.dumps(dict(name='Grea.Recovery.Candidates',references=references,autoReferenced=True),indent=2)+'\n').encode()
        # A global rsp also reaches package/Editor assemblies and can import two
        # different Unity profile copies of Microsoft.CSharp (CS1703).
        files[assembly_root+'csc.rsp']=b'-r:Microsoft.CSharp.dll\n'
    if len(files)>100_000 or sum(map(len,files.values()))>2*1024**3:
        fail('DRAFT_VALIDATION_BUDGET','files','Diagnostic project exceeds 100,000 files or 2 GiB')
    for path,expected in pins:
        if sha(read(path))!=expected:fail('DRAFT_VALIDATION_DRIFT',str(path),'Input changed during preparation')
    out=new_output(output,[audit_path,template,*[safe(s['path']) for s in sources]])
    project=out/'UnityProject'
    for relative,data in sorted(files.items()):
        target=project/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
    result=dict(schemaVersion=1,status='prepared_diagnostic_project',project=str(project),
                auditSha256=expected_audit,templateProject=str(template),csharpSourceFiles=source_count,
                sourceMethods=report['totals']['indexedMethodsExported'],sources=origins,
                files=[dict(path=k,sha256=sha(v),bytes=len(v))for k,v in sorted(files.items())],
                native=dict(status='not_run',executeMethod='Grea.Validation.DraftCompilationGate.Run',
                            resultPath=str(project/'native-result.json')),
                compilerConfiguration=dict(dynamicBinder=dynamic_binder,
                    assembly='Grea.Recovery.Candidates'if dynamic_binder else 'Unity default assemblies',
                    assemblyReferences=references,globalResponseFile=False,
                    boundary='Scoped standard-library reference only; no binary copied or API profile changed. Package assembly dependencies must be explicit. Editor compilation/runtime and Player/AOT support require separate verification.'),
                mainProjectModified=False,adoptedMethods=0,
                boundary='Diagnostic Unity project only: every audited C# candidate is compiled, no defines exclude candidates and no missing APIs are stubbed. Successful compilation does not validate game behavior or adoption.')
    write_json(out/'validation-project.json',result)
    return dict(status=result['status'],project=str(project),report=str(out/'validation-project.json'),
                csharpSourceFiles=source_count,mainProjectModified=False,native='not_run')
