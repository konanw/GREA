"""Command that lets a branch move forward only after the project's own checks passed."""

import argparse


def run(args):
    from grea.development.merge_gate import gate

    return gate(args.project, args.config, args.out, commit=args.take, source=args.source, message=args.message, advance=args.advance)


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.contracts.merge_gate import CONTRACT
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Git working tree used only for merging, without uncommitted changes")
    parser.add_argument("--config", required=True, help=f"{CONTRACT} JSON with the branch and the checks")
    parser.add_argument("--take", metavar="COMMIT", help="Merge this commit first. Without it, what is already committed in the tree is checked")
    parser.add_argument("--from", dest="source", metavar="REPOSITORY", help="Folder or remote that has the commit; its branches are fetched")
    parser.add_argument("--message", help="Text of the merge commit; required with --take")
    parser.add_argument("--advance", action="store_true", help="Move the branch of --config to the checked commit when every check passed")
    parser.add_argument("--out", required=True, help="New directory outside the tree for merge-gate.json and the full log of every check")
    command_help(parser,
                 conditions=("The checks are commands written in --config and run with your rights. Review the file first, above all when it comes from the branch you merge.",
                             "All checks run at the same time, as many as \"parallel\" allows. They must not write tracked files; that counts as a failure.",
                             "Exit code 0: every check passed. 2: a check failed or the input is wrong. 3: the merge has conflicts, which stay open in the tree."),
                 effects=("--take adds a merge commit to the tree, which stays there when a check fails. --advance moves one local branch forward. Nothing is pushed.",),
                 next_steps=("After a failure fix the named check, commit in the tree and run again without --take. Put grea project merge-check among the checks of a Unity project.",))
    return Command("project", "merge-gate", (), parser, dict(command="project", action="merge-gate"),
                   "Take a commit into a merge tree, run the project's own checks at once, and move a branch forward only when all of them pass.",
                   structured(lambda args: development_result(args, operation=run)))
