import argparse,hashlib,json
from pathlib import Path
import pytest
from features.code.test_owner_overlay import make
from grea.features.code import owner_compilation as mod


def test_compilation_keeps_all_rendered_sources_and_pins_reference_inputs(tmp_path,monkeypatch):
    project,root,overlay,p,sha=make(tmp_path);ref=tmp_path/'target.dll';ref.write_bytes(b'pinned metadata-only reference');spec=dict(schemaVersion=1,ownerReport=overlay['ownerReport'],references=[dict(path=str(ref),sha256=sha(ref))]);p=tmp_path/'compile.json';p.write_text(json.dumps(spec));args=argparse.Namespace(manifest=str(p),expected_manifest=sha(p),output=str(tmp_path/'compile'))
    def inspect(src,out,toolchain):
        files=toolchain['assemblies'][0]['sourceFiles'];assert len(files)==1 and 'Node' in Path(files[0]).read_text();assert len(toolchain['assemblies'][0]['references'])==1 and Path(toolchain['assemblies'][0]['references'][0]).read_bytes()==ref.read_bytes();return dict(status='ok',diagnostics=[])
    monkeypatch.setattr(mod,'inspect',inspect);r=mod.check(args);assert not r['projectChanged'];inputs=json.loads(Path(r['inputs']).read_text());assert inputs['sourceFiles'][0]['typeIndex']==0 and not inputs['providerReplacements']
    ref.write_bytes(b'drift');args.output=str(tmp_path/'wrong')
    with pytest.raises(ValueError,match='fingerprint'):mod.check(args)
    assert not(tmp_path/'wrong').exists()
