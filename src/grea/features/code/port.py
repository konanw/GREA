"""Commands that write a game again in C#, system by system, beside its running original."""
import argparse

from grea.contracts.command import Command, command_help, structured
from grea.contracts.port import EVENTS, VERSION_EVENTS
from grea.development.result import development_result

PLAN = "Plan of the reimplementation (port.json)"


def _command(action, parser, description, run, **details):
    if details:
        command_help(parser, **details)
    return Command("code", action, (), parser, dict(command="code", action=action), description,
                   structured(lambda args: development_result(args, operation=run)))


def _viewport(text):
    width, _, height = text.partition("x")
    if not (width.isdigit() and height.isdigit() and int(width) and int(height)):
        raise argparse.ArgumentTypeError("Expected WIDTHxHEIGHT, for example 750x1334")
    return int(width), int(height)


def inventory_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", action="append", required=True, help="JavaScript file of the original package, or a folder with such files (repeatable)")
    parser.add_argument("--rules", required=True, help="JSON with the modules of each system and the patterns of messages, tables and prefabs")
    parser.add_argument("--project", default=".", help="Unity project written into the draft plan, relative to the plan (default .)")
    parser.add_argument("--output", required=True, help="New directory for inventory.json and the draft port.json")

    def run(a):
        from grea.development.port import inventory
        from grea.kernel.errors import fail
        from grea.kernel.io import read, safe
        from grea.recovery.sources.code import modules
        files = []
        for entry in a.source:
            path = safe(entry)
            files += [path] if path.is_file() else sorted(path.rglob("*.js")) if path.is_dir() else fail("PORT_SOURCE", entry, "Not found")
        rows, skipped = [], []
        for file in files:
            raw = read(file, 64 * 1024 * 1024)
            found, issue = modules(raw)
            if not found:
                skipped.append(dict(file=str(file), reason=(issue or {}).get("message", "no modules")))
            for module in found:
                if module["name"]:
                    rows.append(dict(file=file.name, name=module["name"], source=module["source"],
                                     dependencies=[str(row["module"]) for row in module["dependencies"]]))
        result = inventory.build(rows, a.rules, a.output, a.project)
        return dict(result, files=len(files), filesWithoutModules=skipped[:50])
    return _command("port-inventory", parser, "List the modules, messages, tables and prefabs of each system of the original, with everything no system claims, and draft the plan.", run,
                    inputs=("Published Creator scripts (Browserify table or System.register) and a rules file following schemas/port-inventory-rules.schema.json.",),
                    effects=("Reads the scripts as text and runs nothing of them. Writes only the new directory.",),
                    next_steps=("Look through unassigned, shared and contestedMessages in inventory.json, correct the rules, then complete the draft port.json by hand.",))


def check_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True, help=PLAN)
    parser.add_argument("--system", action="append", default=[], help="Only this system (repeatable; default all with code)")
    parser.add_argument("--report", help="Write all findings to this JSON file, relative to the plan")

    def run(a):
        from grea.development.port import check
        return check.check(a.plan, a.system, a.report)
    return _command("port-check", parser, "Check specifications, scenarios, new code and Prefab nodes of a reimplementation, and that every file and message has one owner.", run,
                    next_steps=("Correct every finding. A justified exception goes into rules.allowed of the plan, with its reason.",))


def original_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="Address of the original on this computer, http://127.0.0.1:PORT/")
    parser.add_argument("--scenario", required=True, help="Step scenario, the same file the new client plays")
    parser.add_argument("--start", required=True, help="Name of the save or account the run begins with; both runs have to name the same one")
    parser.add_argument("--adapter", action="append", default=[], help="JavaScript of the project that decodes messages, answers request steps and reads the state (repeatable)")
    parser.add_argument("--viewport", type=_viewport, default="750x1334", help="Pixels of the pictures, WIDTHxHEIGHT (default 750x1334)")
    parser.add_argument("--scale", type=float, default=2, help="Pixels per page unit (default 2)")
    parser.add_argument("--build", help="Version or digest of the original; default is its address")
    parser.add_argument("--first-seconds", type=float, default=80, help="Longest wait for the start of the game (default 80)")
    parser.add_argument("--output", required=True, help="New directory for run.json and the pictures")

    def run(a):
        from grea.development.port import original
        return original.play(a.url, a.scenario, a.output, start=a.start, adapters=a.adapter, viewport=a.viewport, scale=a.scale,
                             build=a.build, first_seconds=a.first_seconds)
    return _command("port-play-original", parser, "Play a step scenario on the original in an own background browser and record its messages, texts, pictures and state.", run,
                    conditions=("Creator 3.x originals. The scenario uses steps, not cases or autoplay.",),
                    inputs=("A local web address that already serves the original and its server.",),
                    effects=("Starts one headless browser with its own empty profile and ends it. The browser resolves no name besides this computer.",))


def player_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True, help="Log of the Unity Player that played the scenario with GreaStepRunner")
    parser.add_argument("--scenario", required=True, help="Step scenario, the same file the original played")
    parser.add_argument("--start", required=True, help="Name of the save or account the run begins with")
    parser.add_argument("--build", required=True, help="Version or digest of the Player")
    parser.add_argument("--plan", help=PLAN)
    parser.add_argument("--system", help="System of the plan the run is evidence for; keeps the digest of its present code")
    parser.add_argument("--state", help="JSON with the save or server state after the run, instead of the one in the log")
    parser.add_argument("--output", required=True, help="New directory for run.json and the pictures")

    def run(a):
        from grea.development.port import player_log
        return player_log.convert(a.log, a.scenario, a.output, start=a.start, build=a.build, plan_path=a.plan, system=a.system, state_path=a.state)
    return _command("port-read-player", parser, "Turn the log of a Player that played a step scenario into a run that can be compared with the original.", run,
                    conditions=("--plan and --system go together.", "Read the log right after the run: the digest kept is that of the code as it is now."))


def client_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", required=True, help="Test port of the new client on this computer, http://127.0.0.1:PORT/")
    parser.add_argument("--scenario", required=True, help="Step scenario, the same file the original played")
    parser.add_argument("--start", required=True, help="Name of the save or account the run begins with")
    parser.add_argument("--build", required=True, help="Version or digest of the Player")
    parser.add_argument("--plays", choices=("new", "original"), default="new", help="original: the same program was started with the original windows and is the reference (default new)")
    parser.add_argument("--adapter", action="append", default=[], help="JavaScript of the project that also shows the new windows (repeatable)")
    parser.add_argument("--plan", help=PLAN)
    parser.add_argument("--system", help="System of the plan the run is evidence for; keeps the digest of its present code")
    parser.add_argument("--first-seconds", type=float, default=80, help="Longest wait for the start of the game (default 80)")
    parser.add_argument("--output", required=True, help="New directory for run.json and the pictures")

    def run(a):
        from grea.development.port import client
        return client.play(a.address, a.scenario, a.output, start=a.start, build=a.build, adapters=a.adapter, plan_path=a.plan, system=a.system,
                           first_seconds=a.first_seconds, plays=a.plays)
    return _command("port-play-client", parser, "Play a step scenario on a new client that still runs the original's scripts for the systems not written again yet.", run,
                    conditions=("--plan and --system go together.",),
                    inputs=("A running client that answers on its test port to the lines: js EXPRESSION, touch start|move|end X Y, shot, problems.",))


def compare_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--original", required=True, help="Run of the original: run.json or its directory")
    parser.add_argument("--new", required=True, help="Run of the new client: run.json or its directory")
    parser.add_argument("--plan", help=PLAN + "; its compare section names what may differ")
    parser.add_argument("--original-state", help="JSON with the save on the server after the run of the original, when the run itself has none")
    parser.add_argument("--new-state", help="The same after the run of the new client; both or neither")
    parser.add_argument("--output", required=True, help="New directory for comparison.json and the page with the pictures")

    def run(a):
        from grea.development.port import compare
        return compare.compare(a.original, a.new, a.output, plan_path=a.plan, states=(a.original_state, a.new_state))
    return _command("port-compare", parser, "Compare sent messages, window texts and final state of the original and the new client, and rank their pictures for a person.", run,
                    conditions=("Both runs need the same scenario file, starting save and viewport.",),
                    next_steps=("Open index.html and look at the pictures; they never decide the result.",))


def mark_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True, help=PLAN)
    parser.add_argument("--system", required=True, help="System of the plan")
    parser.add_argument("--event", required=True, choices=EVENTS, help="What happened")
    parser.add_argument("--evidence", action="append", default=[], help="Passed comparison of a scenario, for compared (repeatable)")
    parser.add_argument("--note", help="What was seen or decided; needed for rework, played, reverted and resumed")
    parser.add_argument("--by", help="Who played or decided, not the author of the code; needed for played and resumed")
    parser.add_argument("--hours", type=float, help="Hours spent since the last event, for the estimate")

    def run(a):
        from grea.development.port import ledger
        return ledger.mark(a.plan, a.system, a.event, evidence=a.evidence, note=a.note, by=a.by, hours=a.hours)
    return _command("port-mark", parser, "Record the next step of a system; refused when an earlier step is missing, evidence is old or the pilots are not finished.", run,
                    effects=("Appends one event to the state file beside the plan.",))


def version_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True, help=PLAN)
    parser.add_argument("--version", required=True, help="Version of the plan")
    parser.add_argument("--event", required=True, choices=VERSION_EVENTS, help="Handed over, or the answer of the user")
    parser.add_argument("--build", help="What the user starts; needed for delivered")
    parser.add_argument("--note", required=True, help="For delivered what is new, how to try it and what is missing; otherwise the words of the user")
    parser.add_argument("--by", help="User who tried the version; needed for accepted and rejected")
    parser.add_argument("--system", action="append", default=[], help="System that has to be done again, for rejected (repeatable)")

    def run(a):
        from grea.development.port import ledger
        return ledger.version(a.plan, a.version, a.event, build=a.build, note=a.note, by=a.by, systems=a.system)
    return _command("port-version", parser, "Hand finished systems to the user as one version, or record that the user accepted or rejected it.", run,
                    conditions=("Every system of the version has to be switched and unchanged since it was played.",),
                    effects=("Appends one event to the state file beside the plan.",))


def status_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True, help=PLAN)

    def run(a):
        from grea.development.port import ledger
        return ledger.status(a.plan)
    return _command("port-status", parser, "Show the stage of every system and version, whether the roll-out may continue, and an estimate from the hours of the pilots.", run)


def commands():
    return [inventory_command(), check_command(), original_command(), client_command(), player_command(), compare_command(), mark_command(), version_command(), status_command()]
