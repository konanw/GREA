"""Battle commands: many battles without pictures, and one recorded battle again."""

import argparse

from grea.contracts.command import Command, command_help
from grea.features.build.release import number, outcome, seconds


def _simulate(args):
    from grea.development.battle.simulate import simulate
    from grea.features.workflow.flow_runner import announce

    result = simulate(args.project, args.spec, args.output, profiles=args.profile or (), levels=args.level or (), battles=args.battles, seed=args.seed, jobs=args.jobs,
                      timeout=args.timeout, progress=announce)
    return result, 0 if result["verdict"] == "ok" else 1


def _replay(args):
    from grea.development.battle.simulate import replay
    from grea.features.workflow.flow_runner import announce

    result = replay(args.project, args.spec, args.record, out=args.out, timeout=args.timeout, progress=announce)
    return result, 0 if result["same"] else 1


def battle_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project with the battle code; it is only read")
    parser.add_argument("--spec", required=True, help="grea-battle-spec/1 document, absolute or relative to the project: battle class, code, configuration, account states and levels")
    parser.add_argument("--output", required=True, help="New directory for simulation.json, index.html and records of lost battles")
    parser.add_argument("--profile", action="append", metavar="NAME", help="Account state of the spec; repeatable. Default: all")
    parser.add_argument("--level", action="append", metavar="LEVEL", help="Level or range such as 3..8; repeatable. Default: all")
    parser.add_argument("--battles", type=number(1, 1_000_000), metavar="N", help="Battles per account state and level; default: the spec's, then 200")
    parser.add_argument("--seed", type=number(0, 2**53), default=1, metavar="N", help="Start of the seeds; the same number gives the same battles")
    parser.add_argument("--jobs", type=number(1, 256), metavar="N", help="Battles at a time; default: the number of processors")
    parser.add_argument("--timeout", type=seconds(10, 86400), default=3600, help="Limit for the whole run in seconds")
    command_help(parser, conditions=("The battle rules implement Grea.Game.Battle.IBattleGame of com.grea.framework 0.20.0 and do not refer to Unity.",
                                     "Exit code 1: battles threw exceptions, or repeated battles ended differently. Sudden changes of difficulty are reported but do not fail."),
                 effects=("Compiles the code with .NET 8 in a temporary folder and runs it. Writes only the output directory.",),
                 next_steps=("Open index.html. Run a record of a lost battle again with grea qa battle-replay.",))
    yield Command("qa", "battle-simulate", ("battle-simulate",), parser, {}, "Play many battles of a project without Unity and report win rates, durations, gains and costs "
                  "per account state and level, with the difficulty curve and its sudden changes.", outcome(_simulate))

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project with the battle code; it is only read")
    parser.add_argument("--spec", required=True, help="grea-battle-spec/1 document, absolute or relative to the project")
    parser.add_argument("--record", required=True, help="grea-battle-record/1 file from the game, a test run or battle-simulate")
    parser.add_argument("--out", metavar="FILE", help="New file for the record of the repeated battle")
    parser.add_argument("--timeout", type=seconds(10, 86400), default=600, help="Limit in seconds")
    command_help(parser, conditions=("Exit code 0: the same battle; 1: it went another way. configChanged tells whether the configuration differs from the recorded one.",),
                 effects=("Compiles the code with .NET 8 in a temporary folder and runs the battle. Writes nothing without --out.",))
    yield Command("qa", "battle-replay", ("battle-replay",), parser, {}, "Play one recorded battle again from its seed and inputs, and name the first event that differs.", outcome(_replay))
