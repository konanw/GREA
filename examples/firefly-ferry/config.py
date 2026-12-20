#!/usr/bin/env python3
"""Check the game's tables against Tools/Config/game.schema.json, and write the C# classes that read them.

Run it after every change of a table (it only checks then) and after a change of the schema (it writes new classes).
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'src'))
from grea.development.configuration_v3 import generate, validate  # noqa: E402  (grea config schema-validate, schema-generate)

TABLES = ('rules', 'crew', 'mists', 'boons', 'levels', 'growth', 'goals', 'shop', 'store')


def joined(project):
    """The tables as the game joins them: one document with a member per file."""
    folder = project / 'Assets/Game/Content/Config'
    return '{' + ','.join(f'"{name}":' + (folder / f'{name}.json').read_text(encoding='utf-8') for name in TABLES) + '}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=HERE / 'Project')
    parser.add_argument('--check', action='store_true', help='Fail when the classes in the project are not those of the schema')
    args = parser.parse_args()
    schema, code = args.project / 'Tools/Config/game.schema.json', args.project / 'Assets/Game/Scripts/Domain/Config/GameConfig.g.cs'
    found = validate(json.loads(schema.read_text(encoding='utf-8')), joined(args.project).encode())
    if found['status'] != 'ok':
        for item in found['diagnostics'][:20]:
            print(item['path'], item['code'], item.get('message', ''))
        sys.exit(1)
    with tempfile.TemporaryDirectory() as folder:
        made = Path(generate(schema, Path(folder).resolve() / 'made', 'framework')['output']) / 'ConfigurationDtos.g.cs'
        same = code.is_file() and code.read_bytes() == made.read_bytes()
        if not same and not args.check:
            code.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(made, code)
    if not same and args.check:
        sys.exit('GameConfig.g.cs does not match the schema: run config.py without --check')
    print('tables are correct;', 'classes unchanged' if same else 'classes written')


if __name__ == '__main__':
    main()
