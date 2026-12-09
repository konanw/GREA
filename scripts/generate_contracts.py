#!/usr/bin/env python3
"""Generate portable operation contracts from the shared source; --check never writes."""
import argparse,json,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root/'src'))
from grea.contracts import catalog,ENVELOPE_SCHEMA,unity_documents,capability_matrix
from grea.common import digest
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');a=p.parse_args()
value={'schema_version':1,'operations':catalog()};value['sha256']=digest(value)
outputs={'operations.json':value,'result.schema.json':dict(ENVELOPE_SCHEMA,**{'$schema':'https://json-schema.org/draft/2020-12/schema'})}
outputs.update(unity_documents())
# The legacy intake documents retain their existing structures. Their shared
# official-package declaration fragment has one canonical data definition.
from grea.contracts.intake_packages import package_script_schema
for version in (2, 3, 4, 5):
 name=f'development/additive-intake-{version}.schema.json'
 document=json.loads((root/'schemas'/name).read_text(encoding='utf-8'))
 document['$defs']['packageScript']=package_script_schema()
 outputs[name]=document
from grea.contracts.cocos import documents as cocos_documents
outputs.update(cocos_documents())
from grea.contracts.native_exit import documents as native_exit_documents
outputs.update(native_exit_documents())
from grea.contracts.change import documents as change_documents, theme_documents
outputs.update(change_documents())
outputs.update(theme_documents())
from grea.contracts.research import documents as research_documents
outputs.update(research_documents())
from grea.contracts.authoring import documents as authoring_documents
outputs.update(authoring_documents())
from grea.contracts.evidence import documents as evidence_documents
outputs.update(evidence_documents())
from grea.contracts.lifecycle_data import documents as lifecycle_data_documents
outputs.update(lifecycle_data_documents())
outputs['unity-capabilities.json']=capability_matrix()
# Input documents authored from Skills ship the same generated schema bytes.
# Runtime contracts remain canonical here, never manually copied into references.
skill_assets={
 'research-input.schema.json':'grea-research',
 'change-contract.schema.json':'grea-develop',
 'theme-map.schema.json':'grea-develop',
 'art-ledger.schema.json':'grea-develop',
}
paths={str(Path('schemas')/name):value for name,value in outputs.items()}
paths.update({str(Path('plugin/skills')/skill/'assets'/name):outputs[name]
              for name,skill in skill_assets.items()})
failed=[]
for name,value in paths.items():
 path=root/name;content=json.dumps(value,ensure_ascii=False,indent=2)+'\n'
 if a.check:
  if not path.exists() or path.read_text(encoding='utf-8')!=content:failed.append(name.removeprefix('schemas/'))
 else:path.parent.mkdir(parents=True,exist_ok=True);path.write_text(content, encoding='utf-8')
print(json.dumps({'ok':not failed,'drifted':failed,'written':[] if a.check else [name.removeprefix('schemas/') for name in paths]}))
raise SystemExit(1 if failed else 0)
