"""Content update commands: publish a version, see the difference, hand it to a share of the players, take it back."""

import argparse
from decimal import Decimal, InvalidOperation

from grea.contracts.command import Command, command_help
from grea.contracts.content import PLATFORMS

from .release import number, outcome


def share(text):
    """Percent as whole hundredths: 100 is 10000, 0.5 is 50."""
    try:
        value = Decimal(text) * 100
    except InvalidOperation:
        raise argparse.ArgumentTypeError("expected a percentage such as 5 or 0.5") from None
    if value != value.to_integral_value() or not 1 <= value <= 10_000:
        raise argparse.ArgumentTypeError("expected 0.01..100 with at most two decimals")
    return int(value)


share.__name__ = "percent"


def _publish(args):
    from grea.development.release.content import publish

    return publish(args.store, args.source, args.version, args.build, project=args.project, min_build=args.min_build, max_build=args.max_build,
                   accept=args.accept_code_change, exclude=args.exclude or ()), 0


def _diff(args):
    from grea.development.release.content import difference

    return difference(args.store, args.platform, getattr(args, "from"), args.to, args.archive), 0


def _rollout(args):
    from grea.development.release.content import rollout

    return rollout(args.store, args.platform, args.channel, args.version, args.percent, args.reason), 0


def _rollback(args):
    from grea.development.release.content import rollback

    return rollback(args.store, args.platform, args.channel, args.reason, args.to), 0


def _status(args):
    from grea.development.release.content import status

    result = status(args.store, verify=args.verify)
    return result, 0 if result["ok"] else 1


def _store(parser):
    parser.add_argument("--store", required=True, help="Content store: the folder that the content server or CDN mirrors")
    parser.add_argument("--platform", required=True, choices=list(PLATFORMS), help="Platform of the installed apps")


def content_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", required=True, help="Content store; a new or empty folder starts one")
    parser.add_argument("--source", required=True, help="Folder with the built content, e.g. the version folder YooAsset writes")
    parser.add_argument("--version", required=True, help="New version name; for YooAsset the package version it was built with")
    parser.add_argument("--build", required=True, help="Output directory of the release-build whose app will load the content. It sets the platform, the engine version and the lowest app build number")
    parser.add_argument("--project", help="Unity project the content was built from, for comparing its code with the app's; not needed when the content was built in the app's own build")
    parser.add_argument("--min-build", type=number(1, 2100000000), metavar="N", help="Lowest app build number that can load it; default: the number of --build")
    parser.add_argument("--max-build", type=number(1, 2100000000), metavar="N", help="Highest app build number that can load it; default: no upper end")
    parser.add_argument("--accept-code-change", metavar="REASON", help="Publish although the project's code differs from the app's, with the recorded reason why the content does not depend on it")
    parser.add_argument("--exclude", action="append", metavar="PATTERN", help="Files the game never loads, besides reports, logs and version pointers")
    command_help(parser, conditions=("The app was built with release-build for Android or iOS with a build number of at least 1. File names must change with their content, "
                                     "as names with a hash do.",),
                 effects=("Adds the new files and the version to the store. A published version never changes.",),
                 next_steps=("Hand it out with grea build content-rollout. Upload files/ and releases/ before channels/.",))
    yield Command("build", "content-publish", ("content-publish",), parser, {}, "Add a version of downloadable game content to a store, after checking "
                  "that the installed app's engine and code can load it.", outcome(_publish))

    parser = argparse.ArgumentParser()
    _store(parser)
    parser.add_argument("--from", required=True, metavar="VERSION", help="Version the player has")
    parser.add_argument("--to", required=True, metavar="VERSION", help="Version the player gets")
    parser.add_argument("--archive", metavar="FILE", help="New ZIP with only the files that are missing in --from, laid out as in the store")
    command_help(parser, effects=("Only reads the store; with --archive it writes that one file.",))
    yield Command("build", "content-diff", ("content-diff",), parser, {}, "Show how much a player downloads from one content version to another, and "
                  "optionally pack just those files.", outcome(_diff))

    parser = argparse.ArgumentParser()
    _store(parser)
    parser.add_argument("--channel", required=True, help="Name the game asks for, e.g. stable or test")
    parser.add_argument("--version", required=True, help="Published content version")
    parser.add_argument("--percent", required=True, type=share, help="Share of the installs, 0.01 to 100. Raising it keeps everyone who already has the version. 100 makes it the current version")
    parser.add_argument("--reason", help="Note for the channel's history")
    command_help(parser, conditions=("The first version of a channel takes 100. One version at a time can be on its way; a withdrawn version is refused.",),
                 effects=("Checks every file of the version, then replaces the channel file and adds a line to its history.",),
                 next_steps=("Upload the channel file last and serve it without caching. Watch crashes and errors before raising the share.",))
    yield Command("build", "content-rollout", ("content-rollout",), parser, {}, "Hand a content version to a share of the players of a channel, or make it "
                  "the current version.", outcome(_rollout))

    parser = argparse.ArgumentParser()
    _store(parser)
    parser.add_argument("--channel", required=True, help="Channel to change")
    parser.add_argument("--reason", required=True, help="Why, for the channel's history")
    parser.add_argument("--to", metavar="VERSION", help="Earlier current version to return to; default: stop the version on its way, or else the last current one")
    command_help(parser, effects=("Replaces the channel file and adds a line to its history. The version taken back is never handed out again.",),
                 next_steps=("Upload the channel file at once. Players change back at their next start, without a download if the files are still cached.",))
    yield Command("build", "content-rollback", ("content-rollback",), parser, {}, "Take back a content version: stop a rollout, or return a channel to an "
                  "earlier version.", outcome(_rollback))

    parser = argparse.ArgumentParser()
    parser.add_argument("--store", required=True, help="Content store")
    parser.add_argument("--verify", action="store_true", help="Read every file again and compare it with what was published")
    command_help(parser, effects=("Only reads the store. Exit code 1: with --verify, files are missing or changed.",))
    yield Command("build", "content-status", ("content-status",), parser, {}, "Show the channels of a content store with their versions, shares and last "
                  "changes, and all published versions.", outcome(_status))
