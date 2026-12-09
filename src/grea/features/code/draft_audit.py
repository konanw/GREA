"""Public complete JavaScript draft-corpus audit."""
import argparse


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.development.csharp import run_semantic
    from grea.recovery.code.js.code_draft_audit import audit
    parser=argparse.ArgumentParser()
    for key in ('manifest','expected-manifest','output'):parser.add_argument('--'+key,required=True)
    def run(args):return audit(args.manifest,args.expected_manifest,args.output,compile_runner=run_semantic)
    return Command('code','audit-drafts',(),parser,dict(command='code',action='audit-drafts'),
                   'Audit complete pinned JS-to-C# draft corpora and rank gaps by unique source methods.',
                   structured(lambda args:development_result(args,operation=run)))
