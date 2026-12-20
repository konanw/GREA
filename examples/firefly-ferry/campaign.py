#!/usr/bin/env python3
"""Play the whole game from an empty account many times without Unity, and show how often each level is won at the first try."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'src'))
from grea.development.battle import simulate  # noqa: E402


def play(project, players=200, spend=True, extras=()):
    """The result of Tools/Battle/Campaign.cs, compiled like the battles of grea qa battle-simulate."""
    tools, pack, runtime = simulate.compiler()
    scripts = project / 'Assets/Game/Scripts'
    files = [*simulate.framework(project), *sorted((scripts / 'Domain').rglob('*.cs')), *sorted((scripts / 'Gameplay').rglob('*.cs')), project / 'Tools/Battle/Campaign.cs']
    with tempfile.TemporaryDirectory() as folder:
        assembly, response = Path(folder) / 'Campaign.dll', Path(folder) / 'campaign.rsp'
        response.write_text('\n'.join(['-nologo', '-optimize+', '-nowarn:1701,1702', f'-out:"{assembly}"', *(f'-r:"{path}"' for path in sorted(pack.glob('*.dll'))),
                                       *(f'"{path}"' for path in files)]), encoding='utf-8', newline='\n')
        done = subprocess.run([tools['dotnet'], tools['compiler'], f'@{response}', '-parallel-'], capture_output=True, text=True, encoding='utf-8', errors='replace')
        if done.returncode:
            raise SystemExit('\n'.join(line for line in (done.stdout + done.stderr).splitlines() if 'error' in line)[:4000])
        assembly.with_suffix('.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(
            tfm='net8.0', framework=dict(name='Microsoft.NETCore.App', version=runtime), configProperties={'System.Globalization.Invariant': True}))), encoding='utf-8')
        done = subprocess.run([tools['dotnet'], str(assembly), str(project / 'Assets/Game/Content/Config'), str(players), '-'.join(['spend', *extras]) if spend else 'save'], capture_output=True, text=True, encoding='utf-8', errors='replace')
        if done.returncode:
            raise SystemExit(done.stderr[-3000:])
        return json.loads(done.stdout)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=HERE / 'Project')
    parser.add_argument('--players', type=int, default=400)
    parser.add_argument('--no-upgrades', action='store_true', help='Players who never spend anything')
    parser.add_argument('--ads', action='store_true', help='Players who watch every advertisement that gives something')
    parser.add_argument('--pack', action='store_true', help='Players who buy the starter crate at once')
    parser.add_argument('--write-profiles', action='store_true', help='Use the accounts these players had as the profiles of Tools/Battle/battle.json')
    args = parser.parse_args()
    result = play(args.project.resolve(), args.players, not args.no_upgrades, [name for name in ('ads', 'pack') if getattr(args, name)])
    print(f"{result['finished']} of {result['players']} players finished the last level")
    print('level  first try  tries  seconds  crew  star  lamp  hull  deck')
    for row in result['levels']:
        print(f"{row['level']:>5}  {row['firstTry']:>8}%  {row['tries']:>5}  {row['seconds']:>7}  {row['crew']:>4}  {row['star']:>4}  {row['lamp']:>4}  {row['hull']:>4}  {row['deck']:>4}")
    if args.write_profiles:
        spec = args.project / 'Tools/Battle/battle.json'
        document = json.loads(spec.read_text(encoding='utf-8'))
        rows = {row['level']: row['account'] for row in result['levels']}
        start = dict(crew=[dict(id=one['id'], level=1, star=1) for one in rows[1]['crew']], parts=dict(lamp=0, hull=0, deck=0), gear=[])
        document['profiles'] = {'不升级': start, **{f'到第 {level} 关': rows[level] for level in (3, 5, 7, 10)}}
        spec.write_text(json.dumps(document, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
