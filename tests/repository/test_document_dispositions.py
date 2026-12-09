"""Validate the executed inventory and historical byte preservation, not prose count alone."""
import hashlib,json
from pathlib import Path
import sys,unittest
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'scripts'))
import check_docs

class DocumentationTests(unittest.TestCase):
 def test_inventory_is_complete_and_immutable_reports_match(self):
  inventory=json.loads((ROOT/'proposals/design/windows-docs-inventory-20261017.json').read_text(encoding='utf-8'))
  self.assertEqual(len(inventory['entries']),77)
  for row in inventory['entries']:
   self.assertIn(row['status'],('executed','retained_with_reason'))
   if row['action']=='move_immutable':
    data=(ROOT/row['resolved_target']).read_bytes()
    redaction=row.get('publication_redaction')
    if redaction:
     self.assertEqual(redaction['source_sha256'],row['sha256'])
     self.assertEqual(redaction['status'],'redacted_public_summary')
     report=json.loads(data)
     self.assertEqual(report['publication_redaction']['status'],'redacted_public_summary')
     self.assertTrue(report['publication_redaction']['original_preserved_privately'])
     self.assertEqual(hashlib.sha256(data).hexdigest(),redaction['public_sha256'])
    else:self.assertEqual(hashlib.sha256(data).hexdigest(),row['sha256'])
   if row['status']=='retained_with_reason':self.assertTrue(row['execution_note'])
 def test_core_navigation_and_current_links(self):
  expected={'安装与平台.md','使用指南.md','接口与证据说明.md','维护与发布.md','故障排查.md'}
  # docs/ is the project overview and product usage; skills hold standards and workflows only.
  self.assertEqual({p.name for p in (ROOT/'docs').glob('*.md')},expected)
  self.assertTrue(check_docs.check(ROOT)['ok'])
  self.assertEqual(list((ROOT/'docs/history').glob('*.md')),[])
