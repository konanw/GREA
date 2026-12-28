"""Command that finds replaced names in what a player can see."""

import argparse


def run(args):
    from grea.development.rename_check import check

    return check(args.config, output=args.out)


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.contracts.rename_check import CONTRACT
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, help=f"{CONTRACT} JSON with the old and new names and the places to look at")
    parser.add_argument("--out", help="New directory outside of the project for rename-check.json with every finding; without it the first 200 are printed")
    command_help(parser,
                 conditions=("Looks at the values of JSON files, the texts of Prefabs and scenes, string literals of C#, Go and Python, and the lines of other files.",
                             "Exit code 0: no old name is left. 1: old names, or files that could not be read. 2 or 3: the configuration cannot be used, or a place fits no file."),
                 effects=("Files are only read; nothing is renamed.",),
                 next_steps=("Text that is part of a picture is not read: look at the pictures yourself. Put the command among the checks of grea project merge-gate.",))
    return Command("project", "rename-check", (), parser, dict(command="project", action="rename-check"),
                   "Find names that were replaced but are still in tables, Prefabs or strings of the code, where a player can see them.",
                   structured(lambda args: development_result(args, operation=run)))
