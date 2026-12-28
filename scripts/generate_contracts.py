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
from grea.contracts.analysis_evidence import documents as analysis_evidence_documents
outputs.update(analysis_evidence_documents())
from grea.contracts.authoring import documents as authoring_documents
outputs.update(authoring_documents())
from grea.contracts.evidence import documents as evidence_documents
outputs.update(evidence_documents())
from grea.contracts.qa_smoke import documents as qa_smoke_documents
outputs.update(qa_smoke_documents())
from grea.contracts.qa_progression import documents as qa_progression_documents
outputs.update(qa_progression_documents())
from grea.contracts.qa_screens import documents as qa_screens_documents
outputs.update(qa_screens_documents())
from grea.contracts.ui_smoke import documents as ui_smoke_documents
outputs.update(ui_smoke_documents())
from grea.contracts.qa_steps import documents as qa_steps_documents
outputs.update(qa_steps_documents())
from grea.contracts.reference_audit import documents as reference_audit_documents
outputs.update(reference_audit_documents())
from grea.contracts.merge_check import documents as merge_check_documents
outputs.update(merge_check_documents())
from grea.contracts.merge_gate import documents as merge_gate_documents
outputs.update(merge_gate_documents())
from grea.contracts.acceptance import documents as acceptance_documents
outputs.update(acceptance_documents())
from grea.contracts.side_by_side import documents as side_by_side_documents
outputs.update(side_by_side_documents())
from grea.contracts.style_check import documents as style_check_documents
outputs.update(style_check_documents())
from grea.contracts.rename_check import documents as rename_check_documents
outputs.update(rename_check_documents())
from grea.contracts.scene_budget import documents as scene_budget_documents
outputs.update(scene_budget_documents())
from grea.contracts.sound_check import documents as sound_check_documents
outputs.update(sound_check_documents())
from grea.contracts.qa_report import documents as qa_report_documents
outputs.update(qa_report_documents())
from grea.contracts.qa_conclusions import documents as qa_conclusions_documents
outputs.update(qa_conclusions_documents())
from grea.contracts.lifecycle_data import documents as lifecycle_data_documents
outputs.update(lifecycle_data_documents())
from grea.contracts.reviewed_bodies import documents as reviewed_body_documents
outputs.update(reviewed_body_documents())
from grea.contracts.source_refresh import documents as source_refresh_documents
outputs.update(source_refresh_documents())
from grea.contracts.conversion_batches import documents as conversion_batch_documents
outputs.update(conversion_batch_documents())
from grea.contracts.unity_reference_repairs import documents as reference_repair_documents
outputs.update(reference_repair_documents())
from grea.contracts.flow import documents as flow_documents
outputs.update(flow_documents())
from grea.contracts.release import documents as release_documents
outputs.update(release_documents())
from grea.contracts.weixin import documents as weixin_documents
outputs.update(weixin_documents())
from grea.contracts.player_run import documents as player_run_documents
outputs.update(player_run_documents())
from grea.contracts.progress import documents as progress_documents
outputs.update(progress_documents())
from grea.contracts.server_release import documents as server_release_documents
outputs.update(server_release_documents())
from grea.contracts.content import documents as content_documents
outputs.update(content_documents())
from grea.contracts.battle import documents as battle_documents
outputs.update(battle_documents())
from grea.contracts.interface_packages import documents as interface_package_documents
outputs.update(interface_package_documents())
from grea.contracts.unity_animation import documents as unity_animation_documents
outputs.update(unity_animation_documents())
from grea.contracts.unity_assets import documents as unity_asset_documents
outputs.update(unity_asset_documents())
from grea.contracts.asset_library import documents as asset_library_documents
outputs.update(asset_library_documents())
from grea.contracts.tuanjie import documents as tuanjie_documents
outputs.update(tuanjie_documents())
from grea.contracts.laya import documents as laya_documents
outputs.update(laya_documents())
from grea.contracts.analysis import documents as analysis_documents
outputs.update(analysis_documents())
from grea.contracts.analysis_captures import documents as analysis_capture_documents
outputs.update(analysis_capture_documents())
from grea.contracts.analysis_gameplay import documents as analysis_gameplay_documents
outputs.update(analysis_gameplay_documents())
from grea.contracts.art import documents as art_documents
outputs.update(art_documents())
from grea.contracts.art_replacement import documents as art_replacement_documents
outputs.update(art_replacement_documents())
from grea.contracts.port import documents as port_documents
outputs.update(port_documents())
outputs['unity-capabilities.json']=capability_matrix()
# Input documents authored from Skills ship the same generated schema bytes.
# Runtime contracts remain canonical here, never manually copied into references.
skill_assets={
 'analysis-evidence-input.schema.json':'grea-analyze',
 'analysis.schema.json':'grea-analyze',
 'analysis-pair-decisions.schema.json':'grea-analyze',
 'gameplay-evidence.schema.json':'grea-analyze',
 'analysis-judgments.schema.json':'grea-analyze',
 'change-contract.schema.json':'grea-develop',
 'theme-map.schema.json':'grea-develop',
 'art-ledger.schema.json':'grea-develop',
 'art-request.schema.json':'grea-develop',
 'art-result.schema.json':'grea-develop',
 'port-plan.schema.json':'grea-develop',
 'port-inventory-rules.schema.json':'grea-develop',
 'art-decisions.schema.json':'grea-release',
 'weixin-review-answers.schema.json':'grea-release',
 'qa-progression-suite.schema.json':'grea-test',
 'qa-steps-scenario.schema.json':'grea-test',
 'qa-steps-extension.schema.json':'grea-test',
 'qa-inventory.schema.json':'grea-test',
 'development/unity-reference-repair-request.schema.json':'grea-develop',
}
paths={str(Path('schemas')/name):value for name,value in outputs.items()}
paths.update({str(Path('plugin/skills')/skill/'assets'/Path(name).name):outputs[name]
              for name,skill in skill_assets.items()})
failed=[]
for name,value in paths.items():
 path=root/name;content=json.dumps(value,ensure_ascii=False,indent=2)+'\n'
 if a.check:
  if not path.exists() or path.read_text(encoding='utf-8')!=content:failed.append(name.removeprefix('schemas/'))
 else:path.parent.mkdir(parents=True,exist_ok=True);path.write_text(content, encoding='utf-8', newline='\n')
print(json.dumps({'ok':not failed,'drifted':failed,'written':[] if a.check else [name.removeprefix('schemas/') for name in paths]}))
raise SystemExit(1 if failed else 0)
