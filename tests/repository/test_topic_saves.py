"""What the topic about saves says of a game that ends in the middle of saving. Run as a program it prints the table of the topic:

    uv run python tests/repository/test_topic_saves.py --kills 100

A killed process is not a power cut: what the system had taken over still reaches the disk. It needs .NET 8, not Unity.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from grea.development.battle import simulate  # noqa: E402

FOUNDATION = ROOT / 'tools/unity/framework/packages/com.grea.framework/Runtime/Foundation'
SOURCES = (FOUNDATION / 'FileSaveStore.cs', FOUNDATION / 'Contracts/DiagnosticBuffer.cs', Path(__file__).parent / 'topic_saves/Program.cs')


def compile_program(folder):
    tools, pack, runtime = simulate.compiler()
    assembly, response = folder / 'Saves.dll', folder / 'saves.rsp'
    response.write_text('\n'.join(['-nologo', '-optimize+', f'-out:"{assembly}"', *(f'-r:"{path}"' for path in sorted(pack.glob('*.dll'))), *(f'"{path}"' for path in SOURCES)]), encoding='utf-8')
    subprocess.run([tools['dotnet'], tools['compiler'], f'@{response}'], check=True, capture_output=True)
    assembly.with_suffix('.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0', framework=dict(name='Microsoft.NETCore.App', version=runtime)))), encoding='utf-8')
    return [tools['dotnet'], str(assembly)]


def kill_while_saving(program, folder, way, check, number):
    """What is left after one process was killed while it saved without a pause."""
    place = folder / f'{way}-{number}'
    writer = subprocess.Popen([*program, way, str(place)], stdout=subprocess.PIPE)
    writer.stdout.readline()
    time.sleep(random.Random(number).uniform(.03, .2))
    writer.kill()
    writer.communicate()
    return subprocess.run([*program, check, str(place)], check=True, capture_output=True, text=True).stdout.split()


def play(way, check, kills):
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(4) as pool:
        program = compile_program(Path(folder))
        return list(pool.map(lambda number: kill_while_saving(program, Path(folder), way, check, number), range(kills)))


def test_a_save_survives_and_goes_on_after_recover():
    from dotnet_sdk import require_sdk
    require_sdk()
    for found, _, says, recovered, again in play('beside', 'start', 12):
        # Windows replaces a file in two steps: the save becomes the backup, then the new file takes its name.
        # Between them the save is missing, and the complete new one lies beside it.
        if sys.platform == 'win32' and found == 'missing':
            assert says == 'pending-committed'
        else:
            assert found == 'whole'
        assert (recovered, again) == ('whole', 'saves')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--kills', type=int, default=100)
    kills = parser.parse_args().kills
    print('overwrite the save:', dict(Counter(row[0] for row in play('overwrite', 'read', kills))))
    rows = play('beside', 'start', kills)
    for title, column in (('write beside it:', 0), ('saving again at once:', 1), ('Recover says:', 2), ('after Recover:', 3), ('saving after Recover:', 4)):
        print(title, dict(Counter(row[column] for row in rows)))
