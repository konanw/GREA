"""Measure rewrite planning time and per-process peak RSS on macOS or Linux."""

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


MIB = 1024**2
FILE_BYTES = 256 * 1024
REFERENCE = b'type: {class: Thing, ns: Sample, asm: Assembly-CSharp}\n'


def prepare_plan(project, files, scripts, script_bytes):
    assets = project / 'Assets'
    assets.mkdir(parents=True)
    (assets / 'Core.asmdef').write_text('{"name":"Core"}', encoding='utf-8')
    (assets / 'Thing.cs').write_text('namespace Sample { class Thing {} }', encoding='utf-8')
    for index in range(scripts):
        declaration = f'namespace Sample {{ class Script{index} {{}} }}\n'.encode()
        (assets / f'Script{index}.cs').write_bytes(declaration + b'//'.ljust(script_bytes - len(declaration), b'x'))
    for index in range(files):
        marker = REFERENCE + f'key: {index}\n'.encode()
        (assets / f'Data{index}.prefab').write_bytes(marker.ljust(FILE_BYTES, b'x'))


def prepare_apply(root, args, files):
    unity = args.workload == 'unity-apply'
    project = root / 'project'
    run = root / 'run'
    integration = run / 'integration'
    integration.mkdir(parents=True)

    def git(*args):
        return subprocess.run(['git', '-c', 'user.name=Benchmark', '-c', 'user.email=benchmark@localhost',
                               '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', *args],
                              cwd=integration, capture_output=True, check=True, text=True).stdout.strip()

    git('init', '-q')
    if unity:
        prepare_plan(project, files, args.scripts, args.script_kib * 1024)
        (project / 'Assets/Core.asmdef').unlink()
        (integration / 'Assets').mkdir()
        shutil.copyfile(project / 'Assets/Thing.cs', integration / 'Assets/Thing.cs')
    else:
        (integration / 'go.mod').write_text('module benchmark\n', encoding='utf-8')
        for index in range(files):
            (integration / f'Data{index}.bin').write_bytes(f'{index}\0'.encode().ljust(FILE_BYTES, b'a'))
    git('add', '-A')
    git('commit', '-qm', 'base')
    if not unity:
        shutil.copytree(integration, project, ignore=shutil.ignore_patterns('.git'))
    (run / 'plan.json').write_text(json.dumps(dict(project=str(project), baseCommit=git('rev-parse', 'HEAD'))))
    (run / 'state.json').write_text('{}')
    if unity:
        (integration / 'Assets/Core.asmdef').write_text('{"name":"Core"}', encoding='utf-8')
    else:
        for index in range(files):
            (integration / f'Data{index}.bin').write_bytes(f'{index}\0'.encode().ljust(FILE_BYTES, b'b'))
    git('add', '-A')
    git('commit', '-qm', 'target')


def measure(workload, root):
    import resource

    project = root / 'project'
    if workload == 'plan':
        from grea.development.rewrite import serialized_types

        # The pre-plan audit baseline exposed only migrate(dry_run=True).
        start = time.perf_counter()
        result = (serialized_types.plan(project) if hasattr(serialized_types, 'plan')
                  else serialized_types.migrate(project, dry_run=True))
        files = result['files']
    else:
        from grea.development.rewrite import merge

        start = time.perf_counter()
        result = merge.apply(root / 'run', project, dry_run=workload == 'git-preview')
        if result['status'] != 'ok':
            raise RuntimeError(result)
        files = result['changes'] if workload == 'git-preview' else result['serializedTypes']['files']
    seconds = time.perf_counter() - start
    rss_unit = 1 if sys.platform == 'darwin' else 1024
    return dict(files=files, seconds=seconds, peakMiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * rss_unit / MIB)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workload', choices=('plan', 'git-preview', 'unity-apply'), default='plan')
    parser.add_argument('--mib', type=int, default=192, help='MiB of changed assets or of each Git revision')
    parser.add_argument('--scripts', type=int, default=2000, help='additional C# files for Unity workloads')
    parser.add_argument('--script-kib', type=int, default=1, help='KiB per additional C# file')
    parser.add_argument('--trials', type=int, default=3)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform not in ('darwin', 'linux'):
        parser.error('peak RSS measurement requires macOS or Linux')
    if args.worker:
        print(json.dumps(measure(args.workload, args.worker)))
        return
    if min(args.mib, args.trials, args.script_kib) < 1 or args.scripts < 0:
        parser.error('MiB, script KiB and trials must be positive, and scripts must be nonnegative')

    files = args.mib * MIB // FILE_BYTES
    trials = []
    for _ in range(args.trials):
        with tempfile.TemporaryDirectory(prefix='grea-bench-rewrite-') as directory:
            root = Path(directory).resolve()
            if args.workload == 'plan':
                prepare_plan(root / 'project', files, args.scripts, args.script_kib * 1024)
            else:
                prepare_apply(root, args, files)
            result = subprocess.run([sys.executable, __file__, '--workload', args.workload, '--worker', str(root)],
                                    stdout=subprocess.PIPE, text=True, check=True)
            trial = json.loads(result.stdout)
            if trial['files'] != files:
                raise RuntimeError(f'expected {files} changes, measured {trial}')
            trials.append(trial)
    print(json.dumps(dict(workload=args.workload, inputMiB=args.mib, files=files,
                          medianSeconds=statistics.median(row['seconds'] for row in trials),
                          medianPeakMiB=statistics.median(row['peakMiB'] for row in trials), trials=trials), indent=2))


if __name__ == '__main__':
    main()
