"""Command that compiles a project's own C# without starting Unity."""

import argparse


def run(args):
    from grea.development.compile_check import check

    return check(args.project, library=args.library, player=args.player, output=args.out)


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project whose scripts are compiled; it is only read")
    parser.add_argument("--library", metavar="PROJECT", help="Another copy of the project that Unity has compiled, for a copy that was never opened")
    parser.add_argument("--player", action="store_true", help="Compile the way the last player build did, without the Editor. Finds runtime code that only compiles in the Editor")
    parser.add_argument("--out", help="New directory for compile-check.json with every error; without it the first 100 are printed")
    command_help(parser,
                 conditions=("Unity must have compiled the project once, here or in the copy named by --library, and that Editor must still be installed.",
                             "Exit code 0: everything compiles. 1: there are errors, or something could not be checked, such as a new assembly or a changed package list. 2 or 3: the check could not run.",
                             "Assemblies that Unity itself leaves out for this platform are listed as leftOut and are not a problem."),
                 effects=("Runs the C# compiler and the source generators of the project. Everything is written to a temporary folder; Unity is not started and may be open.",),
                 next_steps=("Use it after a merge and before a build. It does not import assets or run tests.",))
    return Command("project", "compile-check", (), parser, dict(command="project", action="compile-check"),
                   "Compile the scripts of a Unity project in seconds without starting Unity, with the settings of Unity's last compilation.",
                   structured(lambda args: development_result(args, operation=run)))
