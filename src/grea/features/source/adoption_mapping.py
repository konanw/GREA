"""Public read-only source/native mapping reconciliation."""
import argparse
from grea.kernel.io import safe, read, sha, load, new_output, write_json
from grea.kernel.errors import fail
from grea.recovery.adoption_mapping import reconcile


def run(args):
    path=safe(args.manifest);raw=read(path)
    if sha(raw)!=args.expected_manifest:
        fail('MAPPING_MANIFEST_CHANGED',str(path),'Exact mapping manifest hash required')
    spec=load(raw)
    if spec.get('schemaVersion')!=1 or not isinstance(spec.get('mappings'),list):
        fail('MAPPING_SCHEMA',str(path),'Expected schemaVersion 1 and mappings list')
    project=safe(args.project)
    try:
        report=reconcile(project,spec['mappings'])
    except ValueError as error:
        fail('MAPPING_INPUT',str(path),str(error))
    out=new_output(args.output,[path,project]);report.update(manifestSha256=args.expected_manifest,project=str(project))
    write_json(out/'mapping.json',report)
    return dict(status='partial' if any(r['status']!='same_bytes'for r in report['mappings'])else'reconciled',
                counts=report['counts'],report=str(out/'mapping.json'),native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for key in ['manifest','expected-manifest','project','output']:
        parser.add_argument('--'+key,required=True)
    return Command('source','reconcile-mappings',(),parser,dict(command='source',action='reconcile-mappings'),
                   'Resolve historical source IDs against current Unity GUIDs and hashes without name guesses.',
                   structured(lambda a:development_result(a,operation=run)))
