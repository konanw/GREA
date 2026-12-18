"""Native validation of saved references, typed JSON loading and edit/reimport."""
import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from grea.kernel.io import safe, new_output
from grea.kernel.unity_version import require_project


def verify(args):
    project,plan,editor=safe(args.project),safe(args.plan),safe(args.unity_editor)
    if (project/'Temp/UnityLockfile').exists():raise ValueError('Close the candidate before verification')
    if not (project/'ProjectSettings/ProjectVersion.txt').is_file() or not editor.is_file():raise ValueError('Unity project and Editor required')
    if not 30<=args.budget_seconds<=7200:raise ValueError('Editor budget must be 30..7200 seconds')
    raw=plan.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=args.expected_plan:raise ValueError('Runtime plan changed')
    doc=json.loads(raw)
    if not 1<=len(doc['records'])<=50000:raise ValueError('Bounded runtime plan required')
    checked={}
    for row in doc['records']:
        path=safe(project/row['target'])
        if not row['target'].startswith('Assets/Game/Content/Config/') or not path.is_relative_to(project):raise ValueError('Invalid configuration path')
        if path not in checked:checked[path]=hashlib.sha256(path.read_bytes()).hexdigest()
        if checked[path]!=row['sha256']:raise ValueError('Configuration payload changed')
    probe=project/'Assets/Game/Editor/Validators/TableReadback.cs'
    if probe.exists() or Path(str(probe)+'.meta').exists():raise ValueError('Temporary probe path occupied')
    name=doc.get('catalogName','ConfigurationCatalog');namespace=doc.get('catalogNamespace','Game.Configuration');asset=doc.get('catalogAsset','Assets/Game/Content/Config/Common/TableCatalog.asset')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',name) or not re.fullmatch(r'Game\.Configuration(?:\.[A-Za-z_][A-Za-z0-9_]*)*',namespace) or not re.fullmatch(r'Assets/Game/Content/Config/(?:[A-Za-z0-9_]+/)+[A-Za-z0-9_]+\.asset',asset):raise ValueError('Invalid catalog verification identity')
    template=Path(__file__).with_name('TableReadback.cs.txt').read_text().replace('using Game.Configuration;', 'using ConfigurationCatalog = '+namespace+'.'+name+';\nusing ConfigurationEntry = '+namespace+'.ConfigurationEntry;').replace('Assets/Game/Content/Config/Common/TableCatalog.asset',asset).encode()
    out=new_output(args.output,[project,plan,editor]);(out/'runtime-plan.json').write_bytes(raw)
    created=[];parent=probe.parent
    while not parent.exists():
        if Path(str(parent)+'.meta').exists():raise ValueError('Orphan metadata occupies probe path')
        created.append(parent);parent=parent.parent
    try:
        for folder in reversed(created):folder.mkdir()
        probe.write_bytes(template)
        with (out/'process.log').open('wb') as log:
            require_project(project)
            result=subprocess.run([str(editor),'-batchmode','-nographics','-projectPath',str(project),'-executeMethod',
                'Grea.ConfigurationVerification.TableReadback.Run','-logFile',str(out/'unity.log')],
                env=dict(os.environ,GREA_TABLE_OUT=str(out),GREA_TABLE_PLAN=str(out/'runtime-plan.json'),GREA_TABLE_PHASE=args.phase),
                stdout=log,stderr=subprocess.STDOUT,timeout=args.budget_seconds)
        if result.returncode:raise ValueError('Native table verification failed; inspect '+str(out))
        report=json.loads((out/'result.json').read_bytes())
        if report['failures'] or report['tables']!=len(doc['records']) or not all(report[k] for k in ('editReload','invalidRejected','unknownKeyRejected')):raise ValueError('Incomplete native table verification')
        return dict(status='ok',report=str(out/'result.json'),tables=report['tables'],rows=report['rows'],
            nativeReadback='typed-json-play-mode-and-edit-reimport',business='not_verified')
    except subprocess.TimeoutExpired as error:raise ValueError('Table verification timed out; inspect '+str(out)) from error
    finally:
        if probe.exists() and probe.read_bytes()==template:
            probe.unlink();Path(str(probe)+'.meta').unlink(missing_ok=True)
        for folder in created:
            if folder.is_dir() and not any(folder.iterdir()):folder.rmdir();Path(str(folder)+'.meta').unlink(missing_ok=True)


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    p=argparse.ArgumentParser()
    for f in ('project','plan','expected-plan','unity-editor','output'):p.add_argument('--'+f,required=True)
    p.add_argument('--phase',choices=('import','cold'),required=True);p.add_argument('--budget-seconds',type=int,default=3600)
    return Command('config','verify-table-runtime',(),p,{'command':'config','action':'verify-table-runtime'},
        'Verify persisted configuration keys and typed JSON values in Play Mode, including edit/reimport and rejection.',
        structured(lambda a:development_result(a,operation=verify)))
