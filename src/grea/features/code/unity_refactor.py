"""Expose the full JS project handoff for native Unity refactoring."""
import argparse

from grea.contracts.command import Command, structured
from grea.development.result import development_result
from grea.recovery.code.js.unity_refactor import export


def command():
    parser = argparse.ArgumentParser()
    for option in ('candidate', 'expected-candidate', 'output'):
        parser.add_argument('--' + option, required=True)

    parser.add_argument('--purpose', required=True, help='Verification objective recorded with the absolute export paths')

    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--scaffold-only', action='store_true', help='Explicitly request an incomplete native editing scaffold')
    mode.add_argument('--runtime-project', help='Complete adopted Unity project used as the standalone playable client')

    def run(args):
        return export(args.candidate, args.expected_candidate, args.output, args.purpose, runtime_project=args.runtime_project)

    return Command('code', 'export-refactor-project', (), parser,
                   dict(command='code', action='export-refactor-project'),
                   'Export a standalone adopted Unity client or a native editing scaffold, plus separate full-source refactoring evidence.',
                   structured(lambda args: development_result(args, operation=run)))


def inventory_command():
    from grea.recovery.code.js.source_inventory import audit

    parser = argparse.ArgumentParser()
    for option in ('export-root', 'expected-candidate', 'output', 'purpose'):
        parser.add_argument('--' + option, required=True)

    def run(args):
        return audit(args.export_root, args.expected_candidate, args.output, args.purpose)

    return Command('code', 'audit-source-inventory', (), parser,
                   dict(command='code', action='audit-source-inventory'),
                   'Reconcile frozen Creator 2.4 JS and serialized consumers with one Unity candidate.',
                   structured(lambda args: development_result(args, operation=run)))


def class_shapes_command():
    from grea.recovery.code.js.class_shapes import audit

    parser = argparse.ArgumentParser()
    for option in ('export-root', 'expected-candidate', 'output', 'purpose'):
        parser.add_argument('--' + option, required=True)

    def run(args):
        return audit(args.export_root, args.expected_candidate, args.output, args.purpose)

    return Command('code', 'audit-class-shapes', (), parser,
                   dict(command='code', action='audit-class-shapes'),
                   'Recover every Creator 2.4 source class shape and type its fields from declarations, serialized instances and writes.',
                   structured(lambda args: development_result(args, operation=run)))
