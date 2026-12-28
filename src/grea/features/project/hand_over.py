"""Command that brings files kept out of Git from one working copy to another."""

import argparse


def run(args):
    from grea.development.hand_over import hand_over

    return hand_over(args.source, args.project, args.path, args.out, apply=args.apply, replace=args.replace)


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--from", dest="source", required=True, metavar="DIR", help="Working copy in which the files were made")
    parser.add_argument("--project", required=True, metavar="DIR", help="Working copy that gets them; its code is already merged")
    parser.add_argument("--path", action="append", required=True, help="File or folder inside of the working copy, for example Assets/Art/Town; repeatable")
    parser.add_argument("--apply", action="store_true", help="Copy. Without it only the list is written")
    parser.add_argument("--replace", action="store_true", help="Also replace files that are there with other content; they are kept below --output")
    parser.add_argument("--out", required=True, help="New directory outside of both working copies for hand-over.json and what was replaced")
    command_help(parser,
                 conditions=("Both folders are Git working copies of the same project, and the commit of the other one is part of this one.",
                             "Only files that Git ignores are taken, with their .meta files. Library, Temp, Logs and the like never are.",
                             "Exit code 0: the list was written, or everything was copied. 3: a GUID belongs to another file, Git keeps a file here, or a file would be replaced without --replace; nothing was copied."),
                 effects=("With --apply the files are copied and compared again; if one fails, all are taken back.",),
                 next_steps=("Look at onlyHere: files below the same paths that the other copy does not have any more. They are not deleted.",
                             "Generate the lists and configuration that name these files again, and look whether Git shows a change."))
    return Command("project", "hand-over", (), parser, dict(command="project", action="hand-over"),
                   "Bring pictures, models and generated files that Git ignores from the working copy where they were made to the one that merged the code, after checking GUIDs and what would be replaced.",
                   structured(lambda args: development_result(args, operation=run)))
