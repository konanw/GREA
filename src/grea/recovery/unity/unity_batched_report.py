"""The verification report of a project that is checked owner by owner.

The judgement is the one of a small project. What differs is the form: findings that fail the check are listed, and the
row of every component goes to a compressed file with one JSON document per line, so neither writing nor reading the
report needs the whole project in memory.
"""
import gzip
import json
from collections import Counter

from grea.recovery.io import finish, inside, write_json
from grea.recovery.sources.containers import fingerprint

from .unity_aggregate_readback import saved_prefab_files
from .unity_diagnostic_resolution import reconcile
from .unity_verification_contract import deduplicate_diagnostics, unresolved_diagnostics

ROWS = 'components.jsonl.gz'
KEPT = ('sourceId', 'sourceType', 'disposition', 'nativeStatus', 'staticFieldStatus', 'retentionStatus',
        'staticPresentationStatus', 'sourceVisible', 'disabledReason')


def _compact(row):
    native = row.get('nativeComponentReadback') or row.get('retainedComponentReadback') or {}
    return {**{key: row.get(key) for key in KEPT},
            **{key: native.get(key) for key in ('nativeType', 'representation', 'componentUuid', 'evidenceGap') if native.get(key)}}


def write_batched_report(out, root, manifest, instruction, plan_sha, project_findings, readback, parts, editor):
    from grea.recovery import __version__
    from grea.recovery.editor.native_outcome import not_failed

    proof = list(saved_prefab_files(root, instruction, plan_sha)) if instruction.get('sourcePrefabs') else []
    write_json(out / 'prefab-files.json', dict(importPlanSha256=plan_sha, sourceManifestSha256=instruction['sourceManifestSha256'], prefabs=proof))
    dispositions, states, source_gaps, resolved, dynamic, count = Counter(), Counter(), Counter(), Counter(), Counter(), 0
    blocking = []

    def settle(found, coverage, proofs):
        judged = unresolved_diagnostics(reconcile(deduplicate_diagnostics(found), coverage, family_proofs=proofs)['diagnostics'], coverage)
        for row in judged['blocking']:
            if row.get('origins') == ['source']:
                source_gaps[str(row.get('code'))] += 1
            else:
                blocking.append({key: value for key, value in row.items() if key not in ('sourceEvidence', 'nativeDiagnosticIndexes')})
        resolved.update(str(row.get('code')) for row in judged['resolved'])
        dynamic.update(str(row.get('code')) for row in judged['remainingDynamic'])

    settle(project_findings, {}, {})
    with (out / ROWS).open('xb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', compresslevel=6, mtime=0) as packed:
        for found, coverage, proofs in parts:
            settle(found, coverage, proofs)
            count += 1
            for row in coverage.get('components', []):
                dispositions[row.get('disposition')] += 1
                states[row.get('nativeStatus')] += 1
                packed.write(json.dumps(_compact(row), ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode() + b'\n')
    failed = [row for row in blocking if not not_failed(row)]
    state = 'partial' if failed else 'pass'
    result = dict(
        schemaVersion=1, toolVersion=__version__, targetProfile=manifest['targetProfile'], level='editor',
        candidateManifestSha256=fingerprint(inside(root, 'manifest.json')), editorValidation=state, staticValidation=state,
        nativeStaticValidation=state, staticPresentationValidation=state, verificationScope='saved-owners-in-batches',
        aggregateValidation='in-batches', visualValidation='not_run', businessValidation='not_run',
        blockingDiagnostics=blocking, diagnostics=blocking, sourceGaps=dict(source_gaps.most_common()),
        currentDiagnosticCounts=dict(blocking=len(blocking), resolved=sum(resolved.values()), remainingDynamic=sum(dynamic.values())),
        remainingDynamicCodes=dict(dynamic.most_common()),
        componentCoverage=dict(rows=ROWS, sha256=fingerprint(out / ROWS), sourceComponentCount=sum(dispositions.values()),
                               dispositionCounts=dict(dispositions), nativeStatusCounts=dict(states)),
        batches=count, readbackBytes=readback.bytes,
        verifiedPrefabSet=dict(count=len(proof), nodes=sum(row['nodes'] for row in proof),
                               referencesVerified=sum(row['referencesVerified'] for row in proof), report='prefab-files.json'))
    if sum(dispositions.values()) != len(instruction['components']):
        raise ValueError('The batches did not cover every planned component')
    write_json(out / 'verification.json', result)
    return finish(out, result, blocking_diagnostics=failed)
