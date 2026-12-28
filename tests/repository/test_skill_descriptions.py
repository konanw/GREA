"""Skill descriptions decide selection in both clients: Chinese text plus one complete English sentence."""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT/'plugin/skills'
NAMES = ('grea', 'grea-analyze', 'grea-recover', 'grea-develop', 'grea-test', 'grea-release', 'grea-remake')
# Agent Skills limit, also enforced by Codex's skill validator; Claude Code truncates its listing at 1,536.
MAX_DESCRIPTION = 1024
CJK = re.compile(r'[一-鿿]')


def frontmatter(path):
    text = path.read_text(encoding='utf-8')
    head = text.split('\n---\n', 1)[0]
    if not head.startswith('---\n'):
        raise AssertionError(f'{path} has no frontmatter')
    fields = {}
    for line in head[4:].splitlines():
        key, sep, value = line.partition(': ')
        if not sep or key in fields:
            raise AssertionError(f'{path}: frontmatter must be one plain `key: value` per line')
        fields[key] = value
    return fields


def yaml_string(path, key):
    match = re.search(rf'(?m)^  {key}: (".*")$', path.read_text(encoding='utf-8'))
    if not match:
        raise AssertionError(f'{path} has no quoted {key}')
    return json.loads(match.group(1))


class SkillDescriptionTests(unittest.TestCase):
    def test_seven_skills_have_chinese_text_then_one_english_use_sentence(self):
        self.assertEqual(sorted(p.name for p in SKILLS.iterdir() if (p/'SKILL.md').is_file()), sorted(NAMES))
        for name in NAMES:
            with self.subTest(skill=name):
                fields = frontmatter(SKILLS/name/'SKILL.md')
                self.assertEqual(fields['name'], name)
                description = fields['description']
                self.assertLessEqual(len(description), MAX_DESCRIPTION)
                # A plain YAML scalar breaks on ': ' and ' #'; keyword lists used to be appended that way.
                self.assertNotIn(': ', description)
                self.assertNotIn(' #', description)
                self.assertNotRegex(description, r'(?i)keywords')
                chinese, sep, english = description.partition('Use ')
                self.assertTrue(sep, 'English sentence must start with "Use "')
                self.assertRegex(chinese, CJK)
                self.assertNotRegex(english, CJK)
                self.assertEqual(english.count('. '), 0, 'one English sentence')
                self.assertTrue(english.endswith('.'))
                self.assertRegex(english, r'; (not for |.* instead\.$)', 'say when the skill does not apply')

    def test_codex_short_descriptions_are_english_and_fit_the_ui(self):
        for name in NAMES:
            with self.subTest(skill=name):
                short = yaml_string(SKILLS/name/'agents/openai.yaml', 'short_description')
                self.assertGreaterEqual(len(short), 25)
                self.assertLessEqual(len(short), 64)
                self.assertNotRegex(short, CJK)
                prompt = yaml_string(SKILLS/name/'agents/openai.yaml', 'default_prompt')
                self.assertIn('$' + name, prompt)

    def test_plugin_manifests_share_the_english_description(self):
        claude = json.loads((ROOT/'plugin/.claude-plugin/plugin.json').read_text(encoding='utf-8'))
        codex = json.loads((ROOT/'plugin/.codex-plugin/plugin.json').read_text(encoding='utf-8'))
        self.assertEqual(claude['description'], codex['description'])
        for text in (claude['description'], codex['interface']['shortDescription'], codex['interface']['longDescription']):
            self.assertNotRegex(text, CJK)


if __name__ == '__main__':
    unittest.main()
