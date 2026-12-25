"""Command that checks sources against the project's own rules."""

import argparse


def run(args):
    from grea.development.style_check import check

    return check(args.config, changed=args.changed, output=args.out)


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.contracts.style_check import CONTRACT
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, help=f"{CONTRACT} JSON with the groups of files and their rules")
    parser.add_argument("--changed", metavar="REVISION", help="Look only at files that differ from this Git revision, new files included, or that changed in a range A..B")
    parser.add_argument("--out", help="New directory outside of the sources for style-check.json with every problem; without it the first 200 are printed")
    command_help(parser,
                 conditions=("In a Git working tree files that Git ignores are not looked at.",
                             "Functions, statements, strings and imports are told apart for C#, Go and Python; other files only get the rules for lines, names and text.",
                             "Exit code 0: nothing more than \"allowed\". 1: problems. 2 or 3: the configuration cannot be used, or a group fits no file."),
                 effects=("Files are only read.",),
                 next_steps=("When canLower names a rule, lower the number in \"allowed\", so that old problems do not come back. Put the command among the checks of grea project merge-gate.",))
    return Command("code", "style-check", (), parser, dict(command="code", action="style-check"),
                   "Check C#, Go, Python and other sources against the project's own limits, unwanted words and forbidden references between parts.",
                   structured(lambda args: development_result(args, operation=run)))
