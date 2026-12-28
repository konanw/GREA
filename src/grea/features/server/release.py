"""Release commands of a game server: settings, the package for a Linux machine, the rehearsal of an upgrade, and what real players say about the pace."""

import argparse

from grea.contracts.command import Command, command_help, structured


def _init(args):
    from grea.development.server_release import init

    return init(args.project, args.package, args.out, args.game)


def _pack(args):
    from grea.development.server_release import pack

    return pack(args.project, args.settings, args.version, args.out, args.architecture, args.pull)


def _rehearse(args):
    from grea.development.server_rehearsal import rehearse

    return rehearse(args.old, args.new, args.out, args.play, args.secrets, args.config)


def _calibrate(args):
    from grea.development.server_calibrate import calibrate

    return calibrate(args.data, args.plan, args.out, args.simulated)


def _command(name, parser, summary, operation):
    from grea.development.result import development_result

    return Command("server", name, (), parser, dict(command="server", action=name), summary,
                   structured(lambda args: development_result(args, operation=operation)))


def commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Go module of the game server")
    parser.add_argument("--package", required=True, help="Main package, ./cmd/<name>")
    parser.add_argument("--out", help="New directory inside the project (default <project>/release)")
    parser.add_argument("--game", help="Game of the server configuration (default from the local config)")
    command_help(parser, conditions=("The project uses the GREA Go server framework.",),
                 effects=("Creates release.json (names, ports, limits, hooks, defaults) and server.json (production configuration). Existing settings are never overwritten.",),
                 next_steps=("Review both files, keep them in version control, then run grea server release-pack.",))
    yield _command("release-init", parser, "Write the release settings of a game server: names, databases, ports, limits, retention and stop commands.", _init)

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Go module of the game server")
    parser.add_argument("--settings", required=True, metavar="FILE", help="release.json; server.json lies beside it")
    parser.add_argument("--version", required=True, metavar="TEXT", help="Name of this release, never used twice")
    parser.add_argument("--architecture", choices=("amd64", "arm64"), default="amd64", help="Processor of the server")
    parser.add_argument("--pull", action="store_true", help="Download the pinned MySQL and Redis images for that processor when they are missing")
    parser.add_argument("--out", required=True, help="New directory for the .tar and package.json")
    command_help(parser, conditions=("Docker is running; the MySQL and Redis images named in release.json are on this machine, or --pull is given.",
                                     "The package is refused when it would contain a private key, a file called like a secret, or a path of this machine."),
                 effects=("Creates images tagged <game>-server, <game>-mysql and <game>-redis in the local Docker.",
                          "Uses the network only with --pull. Nothing is sent to a server."),
                 next_steps=("Rehearse the upgrade with grea server release-rehearse, then copy the .tar to the server and follow README.md in it.",))
    yield _command("release-pack", parser, "Build a server release: images and one script that installs, upgrades, rolls back, backs up, restores and resets "
                   "on a Linux machine with Docker, without root and without network access.", _pack)

    parser = argparse.ArgumentParser()
    parser.add_argument("--old", required=True, metavar="FILE", help="Package that is in use now")
    parser.add_argument("--new", required=True, metavar="FILE", help="Package that is to replace it")
    parser.add_argument("--play", metavar="COMMAND", help="Program that plays on the server; it is started with seed, verify or online as its last argument and gets "
                        "GREA_REHEARSAL_URL and GREA_REHEARSAL_DIR. Without it only the tables are compared")
    parser.add_argument("--secrets", metavar="FOLDER", help="Test values for the files listed as secrets in release.json, laid out as below secrets/. Never use the real ones")
    parser.add_argument("--config", metavar="FILE", help="server.json to rehearse with, e.g. a copy of the one in use")
    parser.add_argument("--out", required=True, help="New directory for rehearsal.md, rehearsal.json and transcript.log")
    command_help(parser, conditions=("Docker is running and both packages are for the processor of this machine.",
                                     "Exit code 0: every step passed; 2: a step failed; 3: nothing failed, but a step was not run."),
                 effects=("Starts its own containers on a free local port and removes them afterwards. An installed server is not touched.",
                          "Runs the command of --play."),
                 next_steps=("Copy the down times and changed tables into the release checklist. Load balancer, public certificate and cron are not rehearsed.",))
    yield _command("release-rehearse", parser, "Rehearse a server upgrade on this machine: upgrade twice, roll back with and without saves, survive a broken release and a power cut, "
                   "restore and reset; reports down time and changed tables.", _rehearse)

    parser = argparse.ArgumentParser()
    parser.add_argument("--data", required=True, metavar="FILE", help="Output of `<server> admin progress`: numbers only, without names and accounts")
    parser.add_argument("--plan", required=True, metavar="FILE", help="Targets and limits (progress-plan.schema.json)")
    parser.add_argument("--simulated", metavar="FILE", help="The same output from bots on a test server, or written by a simulation")
    parser.add_argument("--out", required=True, help="New directory for calibration.md and calibration.json")
    command_help(parser, conditions=("A file with anything but the expected numbers in it is refused.",
                                     "Exit code 0: every stretch is within the limits; 2: something stands out; 3: nothing stands out, but a stretch had too few players to judge."),
                 effects=("Reads and writes local files only.",),
                 next_steps=("Look at the stretches that are named, change the numbers of the game or the targets, and compare a new export after the next release.",))
    yield _command("calibrate", parser, "Compare how players really get on with the targets and a simulation: how long every stretch takes, and where players stop.", _calibrate)
