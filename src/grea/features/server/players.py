"""Command that lets players without anybody in front of them play on a game server."""

import argparse

# Options of the framework's own program, passed on under the same names.
PASSED = ("url", "provider", "credential-file", "players", "group", "group-every", "for", "drop", "drop-every", "sample-every", "speed", "seed")


def _seconds(text):
    """A duration such as 30s, 5m or 1h30m, as the players' program reads it."""
    import re

    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h)", text)
    if not parts or "".join(a + b for a, b in parts) != text:
        raise argparse.ArgumentTypeError(f"{text!r} is no duration such as 30s, 5m or 1h30m")
    if sum(float(a) for a, _ in parts) == 0:
        raise argparse.ArgumentTypeError("a duration is longer than nothing")
    return text


def seconds(text):
    import re

    return sum(float(a) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[b] for a, b in re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h)", text))


def _live(args):
    from pathlib import Path

    from grea.development import server_players as players

    values = {name: getattr(args, name.replace("-", "_")) for name in PASSED}
    if values["credential-file"]:
        values["credential-file"] = str(Path(values["credential-file"]).expanduser().resolve())
    given = [f"-{name}={value}" for name, value in values.items() if value is not None]
    return players.live(args.project, args.package, args.out, given, players.options(args.set, (*PASSED, "out")), every=seconds(args.sample_every), pid=args.server_pid)


def commands():
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Go module of the game server")
    parser.add_argument("--package", default="./cmd/players", help="The game's players, a main package on the framework package players (default ./cmd/players)")
    parser.add_argument("--out", required=True, help="New directory for report.md, report.json and run.log")
    parser.add_argument("--url", help="Client address of the running server's gateway")
    parser.add_argument("--provider", choices=("companion", "devtoken"), help="How players sign in: companion for a local server (default), devtoken for a test server")
    parser.add_argument("--credential-file", help="The companion secret, or the file of tokens the test server reads")
    parser.add_argument("--players", type=int, default=10, help="Players in all (default 10)")
    parser.add_argument("--group", type=int, help="Players that join at a time (default all at once)")
    parser.add_argument("--group-every", type=_seconds, metavar="DURATION", help="Time between two groups, such as 30s")
    parser.add_argument("--for", type=_seconds, default="5m", metavar="DURATION", help="Length of the run, such as 10m or 8h (default 5m)")
    parser.add_argument("--drop", type=int, help="Connections cut at a time, to see that players come back and nothing leaks")
    parser.add_argument("--drop-every", type=_seconds, metavar="DURATION", help="Time between two cuts")
    parser.add_argument("--sample-every", type=_seconds, default="30s", metavar="DURATION", help="Time between two measurements (default 30s)")
    parser.add_argument("--speed", type=float, help="How much faster than normal players act (default 1)")
    parser.add_argument("--seed", type=int, help="The same seed gives the same players (default 1)")
    parser.add_argument("--server-pid", type=int, help="Process of the server on this machine, to measure its processor time and memory")
    parser.add_argument("--set", action="append", metavar="NAME=VALUE", help="An option of the game's own players; repeatable")
    command_help(parser,
                 conditions=("The server is running and is a test server: players sign in only with the providers that a production configuration refuses.",
                             "All players come from one address. Raise gateway.clientRate on the test server, or the report lists RESOURCE_EXHAUSTED.",
                             "ok: no player lost the connection by itself. partial: some did, or could not get in; the report lists why."),
                 effects=("Creates accounts and saves on that server. The project is only read.",),
                 next_steps=("Read report.md: first how many attempts each step took, then how long. Refused requests with large counts are usually a mistake of the behaviour.",))
    yield Command("server", "players-live", (), parser, dict(command="server", action="players-live"),
                  "Let many players without anybody in front of them play on a running test server: joining in groups, losing connections, measured over time.",
                  structured(lambda args: development_result(args, operation=_live)))
