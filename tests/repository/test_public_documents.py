"""The public documents stay translated, and every command in them still works."""
import json
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import check_skill_commands
import check_translations

DOCUMENTS = (*check_translations.PAIRS, *check_translations.PAIRS.values(), 'docs/接口与证据说明.md')


def grea_commands(name):
    for line, command, complete in check_skill_commands.command_lines(
            (ROOT / name).read_text(encoding='utf-8').replace('uv run grea ', 'grea ')):
        yield line, shlex.split(command), complete


def test_english_documents_follow_the_chinese_originals():
    assert check_translations.check(ROOT)['errors'] == []


@pytest.mark.parametrize('change, code', [
    (lambda zh, en: (zh + '\n新增一句。\n', en), 'translation_outdated'),
    (lambda zh, en: (zh, en.replace('--a 1', '--a 2')), 'translation_mismatch'),
    (lambda zh, en: (zh, en + '\n## Extra\n'), 'translation_mismatch'),
    (lambda zh, en: (zh, None), 'missing_document'),
])
def test_untranslated_changes_are_reported(tmp_path, change, code):
    zh, en = '# 标题\n\n```sh\ngrea x --a 1\n```\n', '# Title\n\n```sh\ngrea x --a 1\n```\n'
    pairs = {'zh.md': 'en.md'}
    (tmp_path / 'scripts').mkdir()
    (tmp_path / check_translations.RECORD).write_text(json.dumps({'zh.md': check_translations.digest(zh)}), encoding='utf-8')

    def write(original, translation):
        (tmp_path / 'zh.md').write_text(original, encoding='utf-8', newline='\n')
        (tmp_path / 'en.md').unlink(missing_ok=True)
        if translation is not None:
            (tmp_path / 'en.md').write_text(translation, encoding='utf-8', newline='\n')
    write(zh, en)
    assert check_translations.check(tmp_path, pairs)['ok']
    write(*change(zh, en))
    assert {row['code'] for row in check_translations.check(tmp_path, pairs)['errors']} == {code}


@pytest.mark.parametrize('name', DOCUMENTS)
def test_documented_commands_and_options_exist(name):
    if 'CONTRIBUTING' in name:
        return  # Its example adds a command that does not exist yet.
    for line, arguments, complete in grea_commands(name):
        if any(a.startswith('<') for a in arguments):
            continue
        try:
            check_skill_commands.validate(arguments, complete and arguments[0] != '--request')
        except Exception as error:
            pytest.fail(f'{name}:{line}: {error}')


def test_readme_examples_run_as_written(tmp_path):
    results = {}
    for _, arguments, complete in grea_commands('README.md'):
        if not complete or '--unity-editor' in arguments or arguments[0] == 'commands':
            continue
        arguments = [str(tmp_path / a) if a.startswith('outputs/') else a for a in arguments]
        run = subprocess.run([sys.executable, '-m', 'grea.cli', *arguments], cwd=ROOT, capture_output=True, text=True,
                             encoding='utf-8')
        results[tuple(arguments[:2])] = json.loads(run.stdout)
    convert = results['source', 'convert']
    assert (convert['status'], convert['exit_code'], convert['result']['completed']) == ('partial', 1, True)
    assert (tmp_path / 'outputs/shop/UnityProject/Docs/START-HERE.md').is_file()
    assert results['research', 'inspect-target']['result']['result']['coverage'] == 'complete'
    problems = results['config', 'schema-validate']['result']['data']['diagnostics']
    assert [row['path'] for row in problems] == ['/items/1/price']
    assert results['qa', 'steps-check']['status'] == 'ok'
    assert results['build', 'verify-payload-tree']['result']['equal'] is True
    assert results['system', 'version']['status'] == 'ok'
