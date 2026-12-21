"""Keep the public document set small, linked and free of process records."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import check_docs


class DocumentationTests(unittest.TestCase):
    def test_core_navigation_and_current_links(self):
        # docs/ explains the product to its users and maintainers; skills hold standards and workflows only.
        self.assertEqual({p.name for p in (ROOT / 'docs').glob('*.md')},
                         {'README.md', '安装与平台.md', '教程.md', '使用指南.md', '接口与证据说明.md', '维护与发布.md', '故障排查.md', '路线图.md'})
        self.assertEqual({p.name for p in (ROOT / 'docs/en').glob('*.md')},
                         {'README.md', 'guide.md', 'installation.md', 'troubleshooting.md', 'tutorial.md'})
        self.assertEqual(check_docs.check(ROOT)['errors'], [])

    def test_process_records_stay_out_of_the_repository(self):
        self.assertEqual([name for name in ('proposals', 'validation', 'docs/history') if (ROOT / name).exists()], [])
