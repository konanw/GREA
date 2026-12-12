"""AST-only module/RF evidence. Requires Node and the separately pinned Acorn provider."""
from grea.host.provider_tools import acorn_file, node_executable
import argparse
import hashlib
import json
import os
from grea.host.paths import Path
import shutil
import subprocess
import sys
from grea.features.asset.cocos_assets import ParseError, fail, safe_path, error_report

from grea.common import package_root
ROOT=package_root()
ADAPTERS=('browserify-table-v1','define-browserify-v1','define-factory-candidates-v1','system-register-v1')


def index_source(raw,adapter):
    if adapter not in ADAPTERS: fail('UNSUPPORTED_ADAPTER','$','Choose a supported wrapper adapter')
    if len(raw)>32*1024*1024: fail('BUDGET_EXCEEDED','$','Source exceeds 32 MiB')
    node=node_executable()
    if not node: fail('DEPENDENCY_MISSING','$','Node is required for the optional AST provider')
    env={key:value for key,value in os.environ.items() if key not in ('NODE_OPTIONS','NODE_PATH')}
    env["GREA_ACORN_FILE"] = acorn_file()
    try:
        result=subprocess.run([node,'--max-old-space-size=256',str(ROOT/'tools/cocos/index-modules.cjs'),adapter],input=raw,
                              capture_output=True,timeout=30,env=env)
    except subprocess.TimeoutExpired: fail('BUDGET_EXCEEDED','$','AST subprocess timed out')
    try: report=json.loads(result.stdout)
    except (ValueError,UnicodeError): fail('AST_PROCESS_FAILED','$','AST provider failed without a valid report; install the pinned dependency')
    if 'error' in report:
        e=report['error'];raise ParseError(e['code'],e['location'],e['message'])
    if result.returncode: fail('AST_PROCESS_FAILED','$','AST provider exited unsuccessfully')
    for module in report['modules']:
        start,end=module['source_bytes']['start'],module['source_bytes']['end']
        if not 0<=start<end<=len(raw) or hashlib.sha256(raw[start:end]).hexdigest()!=module['sha256']: fail('SOURCE_IDENTITY_MISMATCH','$','AST byte-range mismatch')
    return report


def _scope_index(source, raw, expected_sha):
    from grea.recovery.io import sha
    from grea.recovery.sources import code
    from grea.recovery.sources.compiled import ParseError as RecoveryParseError

    if expected_sha and sha(raw) != expected_sha:
        fail('SOURCE_IDENTITY_MISMATCH', str(source), 'Published JavaScript differs from the expected SHA-256')
    try:
        return code.system_registration_scopes(raw)
    except RecoveryParseError as error:
        fail(error.code, error.location, error.message)


def export_index(source,output,adapter,*,scope_only=False,expected_sha=None):
    source,output=safe_path(source),safe_path(output)
    if output.exists(): fail('OUTPUT_EXISTS',str(output),'Candidate output must be a new directory')
    with source.open('rb') as stream: raw=stream.read(32*1024*1024+1)
    if scope_only:
        if adapter != 'system-register-v1':
            fail('UNSUPPORTED_ADAPTER', '$', 'Scope-only mode requires system-register-v1')
        if len(raw) > 32*1024*1024:
            fail('BUDGET_EXCEEDED', '$', 'Source exceeds 32 MiB')
        report = _scope_index(source, raw, expected_sha)
        report['source']['name'] = source.name
        output.mkdir(parents=True, exist_ok=False)
        (output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8', newline="\n")
        return report
    if expected_sha and hashlib.sha256(raw).hexdigest() != expected_sha:
        fail('SOURCE_IDENTITY_MISMATCH', str(source), 'Published JavaScript differs from the expected SHA-256')
    report=index_source(raw,adapter)
    report['source']['name']=source.name
    payloads=[]
    for module in report['modules']:
        data=module.pop('source').encode('utf-8');payloads.append((module['filename'],data))
    from grea.kernel.safe_paths import unique_paths
    try: unique_paths([name for name,_ in payloads])
    except ValueError: fail('OUTPUT_NAME_COLLISION','$','Module filenames conflict or are unsafe')
    report['outputs']=[dict(path=name,sha256=hashlib.sha256(data).hexdigest()) for name,data in payloads]
    output.mkdir(parents=True,exist_ok=False)
    for name,data in payloads: (output/name).write_bytes(data)
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n', encoding='utf-8', newline="\n")
    return report


def build_parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--adapter',choices=ADAPTERS,required=True)
    p.add_argument('--scope-only', action='store_true', help='Record lexical System.register and System.import sites without exporting code')
    p.add_argument('--expected-sha', help='Expected SHA-256 of the JavaScript input')
    return p


def main(argv=None):
    p = build_parser()
    a=p.parse_args(argv)
    try: report=export_index(a.input,a.output,a.adapter,scope_only=a.scope_only,expected_sha=a.expected_sha)
    except (ParseError,OSError) as error:
        report=error_report('cocos_modules',a.adapter,error)
        print(json.dumps(report,ensure_ascii=False));return 1 if report['status']=='unsupported' else 2
    if a.scope_only:
        report = dict(status=report['status'], report=str(safe_path(a.output)/'report.json'), source=report['source'],
                      registrations=len(report['modules']), imports=len(report['imports']),
                      runtime_validation=report['runtime_validation'])
    print(json.dumps(report,ensure_ascii=False));return 1 if report['status']=='partial' else 0

if __name__=='__main__':sys.exit(main())
