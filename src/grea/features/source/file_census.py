"""Source inventory verification, shared by CLI and structured requests."""
import argparse
from collections import Counter
from grea.kernel.io import safe, read, load, sha, new_output, write_json
from grea.kernel.errors import fail
from grea.recovery.evidence.file_census import verify_files


def run(args):
    manifest = safe(args.manifest)
    raw = read(manifest)
    if sha(raw) != args.expected_manifest:
        fail('MANIFEST_CHANGED', str(manifest), 'Expected exact inventory SHA256')
    spec = load(raw)
    if spec.get('schemaVersion') != 1 or not isinstance(spec.get('files'), list):
        fail('FILE_CENSUS_SCHEMA', str(manifest), 'Expected schemaVersion 1 and files array')
    root = safe(args.root)
    if not root.is_dir():
        fail('FILE_CENSUS_ROOT', str(root), 'Expected existing source directory')
    try:
        rows = verify_files(root, spec['files'])
    except ValueError as error:
        fail('FILE_CENSUS_INPUT', str(manifest), str(error))
    out = new_output(args.output, [root, manifest])
    counts = dict(Counter(r['state'] for r in rows))
    report = out/'file-census.json'
    write_json(report, dict(schemaVersion=1, root=str(root), manifestSha256=args.expected_manifest,
                           counts=counts, files=rows, native='not_run', semantic='not_verified'))
    return dict(status='not_checked' if not rows else 'partial' if any(r['state'] != 'matched' for r in rows) else 'verified_bytes',
                counts=counts, report=str(report), native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for field in ['manifest', 'expected-manifest', 'root', 'output']:
        parser.add_argument('--'+field, required=True)
    return Command('source', 'verify-files', (), parser, dict(command='source', action='verify-files'),
                   'Verify every historical source file by SHA256, preserving missing and changed entries.',
                   structured(lambda args: development_result(args, operation=run)))
