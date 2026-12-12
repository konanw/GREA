"""Command declaration for source-preserving de-lifting."""
import argparse

from grea.contracts.command import Command, structured
from grea.development.result import development_result


def command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="C# source directory covered by the compilation manifest")
    parser.add_argument("--compilation", required=True, help="JSON with exact per-assembly sources, references and compiler options")
    parser.add_argument("--report", required=True, help="Per-assembly, file and method JSON receipt outside the source/output tree")
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", help="New directory for the verified source tree")
    destination.add_argument("--in-place", action="store_true", help="Apply verified edits to the source directory")
    destination.add_argument("--dry-run", action="store_true", help="Rewrite and compile without publishing source files")

    def run(args):
        from grea.development.rewrite.delift import rewrite
        return rewrite(args.source, args.compilation, args.report, output=args.output, in_place=args.in_place,
                       dry_run=args.dry_run)

    return Command("code", "rewrite-delift", (), parser, dict(command="code", action="rewrite-delift"),
                   "Simplify recovered C# method bodies with Roslyn and compile each assembly before publishing.",
                   structured(lambda args: development_result(args, operation=run)))
