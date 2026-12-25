"""Commands that let players without anybody in front of them play: on a running server, in virtual time, and two versions side by side."""

import argparse
import re

UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
PART = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)")
# Options of the framework's own program, passed on under the same names.
COMMON = ("players", "for", "drop", "drop-every", "sample-every", "seed")
LIVE = (*COMMON, "group", "group-every", "speed")
DOOR = ("url", "provider", "credential-file")
FAST = (*COMMON, "start")


def _duration(text):
    """A time such as 30s, 1h30m or 7d, in the form the players' program reads, which has no days."""
    parts = PART.findall(text)
    if not parts or "".join(a + b for a, b in parts) != text:
        raise argparse.ArgumentTypeError(f"{text!r} is no time such as 30s, 1h30m or 7d")
    if sum(float(a) for a, _ in parts) == 0:
        raise argparse.ArgumentTypeError("the time is longer than nothing")
    return "".join(f"{float(a) * 24:g}h" if b == "d" else a + b for a, b in parts)


def _seconds(text):
    return sum(float(a) * UNITS[b] for a, b in PART.findall(text))


def _given(args, names):
    values = ((name, getattr(args, name.replace("-", "_"))) for name in names)
    return [f"-{name}={value}" for name, value in values if value is not None]


def _door(url, provider, file):
    from pathlib import Path

    pairs = ("url", url), ("provider", provider), ("credential-file", file and str(Path(file).expanduser().resolve()))
    return [f"-{name}={value}" for name, value in pairs if value]


def _live(args):
    from grea.development.server_players import options, play

    known = (*LIVE, *DOOR, "account", "out")
    new = dict(project=args.project, package=args.package, pid=args.server_pid,
               arguments=_door(args.url, args.provider, args.credential_file) + options(args.set, known))
    sides = [new]
    if args.against_url:
        old = dict(name="before", project=args.against_project or args.project, package=args.package, pid=args.against_server_pid,
                   arguments=_door(args.against_url, args.provider, args.against_credential_file or args.credential_file) + options(args.set, known))
        sides = [old, dict(new, name="after")]
    elif args.against_project or args.against_credential_file or args.against_server_pid:
        raise ValueError("Comparing two running servers needs --against-url")
    return play("live", sides, args.out, _given(args, LIVE), every=_seconds(args.sample_every))


def _fast(args):
    from grea.development.server_players import options, play

    known = (*FAST, "account", "out")
    new = dict(project=args.project, package=args.package, arguments=options(args.set, known))
    sides = [new]
    if args.against_project or args.against_set is not None:
        extra = args.set if args.against_set is None else args.against_set
        sides = [dict(name="before", project=args.against_project or args.project, package=args.package, arguments=options(extra, known)), dict(new, name="after")]
    return play("fast", sides, args.out, _given(args, FAST))


def _compare(args):
    from grea.development.server_players import side_by_side

    return side_by_side(args.before, args.after, args.out, args.names)


def _parser(length, players):
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Go module of the game server")
    parser.add_argument("--package", default="./cmd/players", help="The game's players, a main package on the framework package players (default ./cmd/players)")
    parser.add_argument("--out", required=True, help="New directory for the reports")
    parser.add_argument("--players", type=int, default=players, help=f"Players in all (default {players})")
    parser.add_argument("--for", type=_duration, default=length, metavar="TIME", help=f"Length of the run, such as 10m, 8h or 30d (default {length})")
    parser.add_argument("--drop", type=int, help="Connections cut at a time, to see that players go on afterwards")
    parser.add_argument("--drop-every", type=_duration, metavar="TIME", help="Time between two cuts")
    parser.add_argument("--set", action="append", metavar="NAME=VALUE", help="An option of the game's own players; repeatable")
    return parser


def _command(name, parser, summary, operation):
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result

    return Command("server", name, (), parser, dict(command="server", action=name), summary,
                   structured(lambda args: development_result(args, operation=operation)))


def commands():
    from grea.contracts.command import command_help

    parser = _parser("5m", 10)
    parser.add_argument("--url", help="Client address of the running server's gateway")
    parser.add_argument("--provider", choices=("companion", "devtoken"), help="How players sign in: companion for a local server (default), devtoken for a test server")
    parser.add_argument("--credential-file", help="The companion secret, or the file of tokens the test server reads")
    parser.add_argument("--group", type=int, help="Players that join at a time (default all at once)")
    parser.add_argument("--group-every", type=_duration, metavar="TIME", help="Time between two groups, such as 30s")
    parser.add_argument("--sample-every", type=_duration, default="30s", metavar="TIME", help="Time between two measurements (default 30s)")
    parser.add_argument("--speed", type=float, help="How much faster than normal players act (default 1)")
    parser.add_argument("--seed", type=int, help="The same seed gives the same players (default 1)")
    parser.add_argument("--server-pid", type=int, help="Process of the server on this machine, to measure its processor time and memory")
    parser.add_argument("--against-url", help="A second server with the earlier version: the same players play on both at the same time")
    parser.add_argument("--against-credential-file", help="Secret or tokens of the earlier version (default those of --credential-file)")
    parser.add_argument("--against-server-pid", type=int, help="Process of the earlier version")
    parser.add_argument("--against-project", help="Go module of the earlier version, when its players differ too")
    command_help(parser,
                 conditions=("The server is running and is a test server: players sign in only with the providers that a production configuration refuses.",
                             "All players come from one address. Raise gateway.clientRate on the test server, or the report lists RESOURCE_EXHAUSTED.",
                             "ok: no player lost the connection by itself. partial: some did, or could not get in; the report lists why."),
                 effects=("Creates accounts and saves on that server. The project is only read.",),
                 next_steps=("Read report.md: first how many attempts each step took, then how long. Refused requests with large counts are usually a mistake of the behaviour.",))
    yield _command("players-live", parser,
                   "Let many players without anybody in front of them play on a running test server: joining in groups, losing connections, measured over time.", _live)

    parser = _parser("1d", 100)
    parser.add_argument("--sample-every", type=_duration, metavar="TIME", help="Virtual time between two lines of the report (default one day)")
    parser.add_argument("--start", metavar="TIME", help="First moment, such as 2026-01-05T08:00:00Z (the default), so that daily limits come out the same in every run")
    parser.add_argument("--seed", type=int, help="The same seed gives the same report (default 1)")
    parser.add_argument("--against-project", help="Go module with the earlier version: both play with the same seed, and the reports are compared")
    parser.add_argument("--against-set", action="append", metavar="NAME=VALUE", help="Options of the earlier version instead of --set; repeatable")
    command_help(parser,
                 conditions=("The game's players can run without a network: they use the server's own rules (players.NewRules) or move the server's scene themselves.",
                             "The rules use no chance and no time of their own, or two runs with one seed differ."),
                 effects=("Nothing is started and no server is needed. The project is only read.",),
                 next_steps=("Read report.md, or comparison.md for two versions. A step that takes more attempts by itself is where players get stuck.",))
    yield _command("players-fast", parser,
                   "Let players play by the server's rules in virtual time, many days in a minute, and report how long they take to get where.", _fast)

    parser = argparse.ArgumentParser()
    parser.add_argument("--before", required=True, help="Report of the earlier version, or of real players: report.json or the folder of the run")
    parser.add_argument("--after", required=True, help="Report of the later version")
    parser.add_argument("--out", required=True, help="New directory for comparison.md and comparison.json")
    parser.add_argument("--names", nargs=2, default=["旧", "新"], metavar=("BEFORE", "AFTER"), help="Names of the two in the page")
    command_help(parser,
                 conditions=("Both reports have the same steps.",
                             "Milliseconds of two live runs are comparable only when both ran at the same time on the same machine: use players-live --against-url."),
                 effects=("The reports are only read.",),
                 next_steps=("Look at the changed steps: attempts first, then minutes. With few players, run other seeds before you believe a difference.",))
    yield _command("players-compare", parser, "Compare two reports of players step by step: attempts first, then minutes.", _compare)
