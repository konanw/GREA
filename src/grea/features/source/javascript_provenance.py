"""Explicit read-only JavaScript configuration export provenance command."""
import argparse
from grea.kernel.io import safe, read, sha, new_output, write_json
from grea.kernel.errors import fail
from grea.recovery.evidence.javascript_provenance import index_source


def run(args):
    source = safe(args.source)
    raw = read(source, 32 * 1024 * 1024)
    if sha(raw) != args.expected_source:
        fail('SOURCE_CHANGED', str(source), 'Expected exact JavaScript source SHA256')
    try:
        report = index_source(raw, config_getters=args.config_getter)
    except ValueError as error:
        fail('JAVASCRIPT_PROVENANCE_INPUT', str(source), str(error))
    out = new_output(args.output, [source])
    report['sourcePath'] = str(source)
    write_json(out / 'javascript-provenance.json', report)
    return dict(status='partial' if report['issues'] else 'indexed_syntax',
                classes=len(report['classes']), tableDecoders=len(report['tableDecoders']),
                modules=len(report['modules']), constructorScopes=len(report['constructorScopes']), functionScopes=len(report['functionScopes']),
                **({'configAccesses': len(report['configAccesses'])} if args.config_getter else {}),
                report=str(out / 'javascript-provenance.json'), native='not_run', implementation='not_verified')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for key in ['source', 'expected-source', 'output']:
        parser.add_argument('--' + key, required=True)
    parser.add_argument('--config-getter', action='append', default=[],
                        help='Index calls to this explicit member name and its literal table and partition arguments')
    return Command('source', 'index-config-code', (), parser,
                   dict(command='source', action='index-config-code'),
                   'Index literal namespace class exports and config dispatch by exact JavaScript byte identity.',
                   structured(lambda args: development_result(args, operation=run)))
