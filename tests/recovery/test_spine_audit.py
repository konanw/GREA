from pathlib import Path

import pytest

from grea.recovery import spine_audit
from grea.recovery.evidence.diagnostics import diagnose
from grea.recovery.io import load, sha, write_json
from grea.recovery.sources.compiled import ParseError


def _entry(root, path):
    raw = (root/path).read_bytes()
    return dict(path=path, bytes=len(raw), sha256=sha(raw))


def test_audit_checks_owned_inputs_and_diagnostics_report_only_gaps(tmp_path, monkeypatch):
    root = tmp_path/'candidate'
    closures = 'Analysis/Evidence/spine-closures.json'
    skeletons, owned = [], []
    for name in ('parsed', 'blocked'):
        folder = root/name
        folder.mkdir(parents=True)
        (folder/'input.bytes').write_bytes(name.encode())
        (folder/'source.atlas').write_text('atlas')
        rows = [_entry(root, f'{name}/{member}') for member in ('input.bytes', 'source.atlas')]
        owned.extend(rows)
        skeletons.append(dict(sourceId=name, status='closure_recovered', skeletonVersion='3.8.80',
                              skeletonSource='native-binary', files=rows,
                              skeletonPath=rows[0]['path'], atlasPath=rows[1]['path']))
    write_json(root/closures, dict(skeletons=skeletons))
    write_json(root/'manifest.json', dict(files=owned + [_entry(root, closures)]))
    manifest_pin = _entry(root, 'manifest.json')['sha256']
    provider = tmp_path/'runtime'
    provider.mkdir()
    (provider/spine_audit.PARSER).write_bytes(b'parser')
    write_json(provider/'manifest.json', dict(sourceVersion='3.8.99', files={spine_audit.PARSER: sha(b'parser')}))
    provider_pin = _entry(provider, 'manifest.json')['sha256']

    def parse(work, parser, count):
        assert count == 2
        assert parser == b'parser'
        assert (work/'inputs/1/skeleton.bytes').read_bytes() == b'blocked'
        return [dict(code=spine_audit.OK, version='3.8.80'),
                dict(code='SPINE_ATLAS_REGION_MISSING', region='region-a', attachment='attachment-a')]

    monkeypatch.setattr(spine_audit, '_run_parser', parse)
    output = tmp_path/'audit'
    result = spine_audit.audit(root, manifest_pin, provider, provider_pin, output)
    assert result['status'] == 'partial'
    assert result['counts'] == dict(parsed=1, blocked=1)
    assert load(Path(result['report']).read_bytes())['nativeValidation'] == 'not_run'

    diagnostics = diagnose(output, tmp_path/'diagnostics')
    report = load(Path(diagnostics['report']).read_bytes())
    (gap,) = report['issues']
    assert (gap['source']['sourceId'], gap['code'], gap['details']['region']) == (
        'blocked', 'SPINE_ATLAS_REGION_MISSING', 'region-a')
    assert report['coverage']['nativeExecuted'] is False

    (root/'blocked/input.bytes').write_bytes(b'drifted')
    rejected = tmp_path/'changed'
    with pytest.raises(ParseError) as error:
        spine_audit.audit(root, manifest_pin, provider, provider_pin, rejected)
    assert error.value.code == 'SPINE_AUDIT_IDENTITY'
    assert not rejected.exists()
