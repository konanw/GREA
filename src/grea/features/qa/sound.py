"""Command that picks the sounds a person should listen to."""

import argparse


def run(args):
    from grea.development.sound_check import check

    return check(args.sounds or [], args.trace, args.out, args.rules)


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.contracts.sound_check import CONTRACT
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--sounds", action="append", metavar="PATH", help="Sound file, or folder searched for sound files; repeatable")
    parser.add_argument("--trace", metavar="PATH", help="Recording of the game: the folder a test Player wrote with GREA_AUDIO_TRACE, one run-N in it, or a clips.jsonl")
    parser.add_argument("--rules", metavar="FILE", help=f"{CONTRACT} JSON with the project's own limits, groups such as music and voices, and sounds already accepted. "
                        "Default: built-in limits that are only examples")
    parser.add_argument("--out", required=True, help="New directory for index.html and sound-check.json")
    command_help(parser,
                 conditions=("Give --sounds, --trace or both. Only with both can the check find a ringing sound that is heard all the time.",
                             "WAV files are read directly; other formats need ffmpeg.",
                             "A trace names the clip of an AudioSource. Sounds started with PlayOneShot are missing in it.",
                             "Exit code 0: nothing to listen to. 1: there are findings, or something could not be checked; it is listed. 2 or 3: nothing could be checked."),
                 effects=("Sounds and recordings are only read. index.html plays them from where they are; it holds no copy.",),
                 next_steps=("Open index.html and listen to what it lists, frequent sounds first. Numbers can reject a sound, they cannot approve one.",
                             "Enter a sound you want to keep under accepted in the rules, with the reason."))
    return Command("qa", "sound-check", (), parser, dict(command="qa", action="sound-check"),
                   "Find sounds a person should listen to: ringing, too loud or quiet, clipped, clicking, empty or long files, and in a recording of the game "
                   "sounds that repeat, overlap or come in a row.",
                   structured(lambda args: development_result(args, operation=run)))
