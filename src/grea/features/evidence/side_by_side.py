"""Command that puts a reference and our own picture or recording next to each other."""

import argparse


def run(args):
    from grea.development.side_by_side import read_plan, compare, single
    from grea.kernel.errors import fail

    alone = ("reference_at", "candidate_at", "reference_crop", "candidate_crop", "seconds", "frames")
    if args.plan:
        if args.reference or args.candidate or any(getattr(args, name) is not None for name in alone):
            fail("CLI_USAGE", "--plan", "The plan holds the files, times and crops; do not give them again")
        document, folder = read_plan(args.plan)
    else:
        if not (args.reference and args.candidate):
            fail("CLI_USAGE", "REFERENCE CANDIDATE", "Give both files, or a list of pairs with --plan")
        document, folder = single(args.reference, args.candidate, {name: getattr(args, name) for name in alone}), "."
    if args.names:
        document["names"] = args.names
    return compare(document, folder, args.out, width=args.width, font=args.font)


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.contracts.side_by_side import CONTRACT
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("reference", nargs="?", help="Picture or recording to compare with: the original, a design or the version before")
    parser.add_argument("candidate", nargs="?", help="Our own picture or recording of the same state")
    parser.add_argument("--plan", help=f"{CONTRACT} JSON with many pairs, instead of the two files; its paths are relative to it")
    parser.add_argument("--out", required=True, help="New directory for the sheets, videos, index.html and side-by-side.json")
    parser.add_argument("--reference-at", type=float, metavar="SECONDS", help="Recordings: second in which the event begins in the reference (default 0)")
    parser.add_argument("--candidate-at", type=float, metavar="SECONDS", help="Recordings: second in which the same event begins in ours (default 0)")
    parser.add_argument("--seconds", type=float, help="Recordings: length of the cut (default 2)")
    parser.add_argument("--frames", type=int, help="Recordings: moments in the strip, 2 to 24 (default 8)")
    parser.add_argument("--reference-crop", type=int, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"), help="Part of the reference, in its own pixels")
    parser.add_argument("--candidate-crop", type=int, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"), help="Part of ours, in its own pixels")
    parser.add_argument("--names", nargs=2, metavar=("REFERENCE", "CANDIDATE"), help="Headings of the two sides")
    parser.add_argument("--width", type=int, default=540, help="Width of one side in pixels (default 540)")
    parser.add_argument("--font", help="Font file for headings that are not ASCII; without it they appear only on the page")
    command_help(parser,
                 conditions=("Recordings need ffmpeg. Set both start times to the same event, such as the first frame of a strike, or the strip compares different moments.",
                             "Each strip picture is the first frame at or after its time, so it can be late by one frame of the recording.",
                             "Exit code 0: every pair is shown. 1: some could not be shown; they are listed. 2 or 3: nothing was written."),
                 effects=("The sources are only read. The results contain parts of them: keep them where the sources may be kept.",),
                 next_steps=("Look at every sheet and write down each difference. The command does not say which side is right.",))
    return Command("evidence", "side-by-side", (), parser, dict(command="evidence", action="side-by-side"),
                   "Put a reference and our own picture or recording of the same moment next to each other, recordings aligned at one event.",
                   structured(lambda args: development_result(args, operation=run)))
