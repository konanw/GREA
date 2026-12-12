"""Public preparation and execution for portable WASM corpus inputs."""
import argparse

from grea.contracts.command import Command, structured
from grea.development.csharp import roslyn_compiler_identity
from grea.development.result import development_result
from grea.recovery.code.wasm import corpus_replay
from .corpus_closure import compiler_runner


def commands():
    def perform(args):
        compiler = roslyn_compiler_identity()
        if args.action == 'prepare-corpus-replay':
            return corpus_replay.freeze(args, compiler)
        return corpus_replay.replay(args, compiler, compiler_runner(args.timeout_seconds),
                                    run_reference_tool=compiler_runner(120))

    for action, description in (
        ('prepare-corpus-replay', 'Freeze a relocatable WASM corpus, runtime and target API evidence, dependency DLLs and assembly graph.'),
        ('replay-candidate-corpus', 'Export all frozen candidates, emit the original assemblies and compare method and binary identities across directories.')):
        parser = argparse.ArgumentParser()
        for key in ('manifest','expected-manifest','output'):
            parser.add_argument('--'+key, required=True)
        if action == 'replay-candidate-corpus':
            parser.add_argument('--jobs', type=int, default=1)
            parser.add_argument('--timeout-seconds', type=int, default=3600)
            parser.add_argument('--compare-to', help='Previous replay.json for method and assembly comparison')
        yield Command('code', action, (), parser, dict(command='code', action=action), description,
                      structured(lambda args: development_result(args, operation=perform)))
