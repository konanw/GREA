"""Command that checks a Unity project after a merge."""

import argparse


def run(args):
    from grea.development.merge_check import check

    if args.run_generators and not args.config:
        from grea.kernel.errors import fail

        fail("MERGE_CHECK_CONFIG", "--run-generators", "Name the generated files and their commands with --config")
    return check(args.project, changed=args.changed, config=args.config, run_generators=args.run_generators, output=args.out)


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.contracts.merge_check import CONTRACT
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project to check; it is only read")
    parser.add_argument("--changed", metavar="REVISION", help="Check only files that differ from this Git revision, new files included, or that changed in a range A..B. "
                        "Prefabs that use a changed Prefab are checked too. The working tree is read in both cases")
    parser.add_argument("--config", help=f"{CONTRACT} JSON with accepted findings and generated files")
    parser.add_argument("--run-generators", action="store_true", help="Run the generator commands of --config in a temporary copy and compare the result. They are never run without this option")
    parser.add_argument("--out", help="New directory for merge-check.json and merge-check.md with every problem; without it the first 200 are printed")
    command_help(parser,
                 conditions=("After a merge commit use --changed HEAD^1; before committing the merge use --changed HEAD.",
                             "Exit code 0: nothing found. 1: problems. 2 or 3: the check could not run. Generated files that were not compared are listed and do not change the code.",
                             "Assets saved in binary form and files that Unity does not import are not read."),
                 effects=("The project is not changed. --run-generators starts the commands written in --config; review them first.",),
                 next_steps=("Every problem has a file, a line, a reason and a fix. A clean result says nothing about how the game looks or runs.",))
    return Command("project", "merge-check", (), parser, dict(command="project", action="merge-check"),
                   "Find damage in a Unity project that a Git merge left without a conflict: doubled fields and IDs, broken or stale Prefab overrides, markers, .meta files and GUIDs.",
                   structured(lambda args: development_result(args, operation=run)))
