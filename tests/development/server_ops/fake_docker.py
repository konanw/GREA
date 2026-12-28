#!/usr/bin/env python3
"""A docker that only knows what ops.py asks: containers are entries of a JSON file and the database is a table of rows.

FAKE_DOCKER names the state file. "fail" in it lists words; a call whose arguments contain one of them fails, once.
"crash" does the same but kills the caller, like a power cut.
"""
import json
import os
import signal
import sys
from pathlib import Path

STATE = Path(os.environ["FAKE_DOCKER"])


def dump(databases):
    lines = ["-- MySQL dump"]
    for name, tables in databases.items():
        lines += [f"/*!40000 DROP DATABASE IF EXISTS `{name}`*/;", f"CREATE DATABASE `{name}`;", f"USE `{name}`;"]
        for table, rows in tables.items():
            lines += [f"CREATE TABLE `{table}` (", "  `v` text", ");"]
            if rows:
                lines.append(f"INSERT INTO `{table}` VALUES " + ",".join(f"('{row}')" for row in rows) + ";")
    return "\n".join([*lines, "-- Dump completed", ""])


def load(text):
    databases, name, table = {}, None, None
    for line in text.splitlines():
        if line.startswith("USE `"):
            name = line.split("`")[1]
            databases[name] = {}
        elif line.startswith("CREATE TABLE `"):
            table = line.split("`")[1]
            databases[name][table] = []
        elif line.startswith("INSERT INTO"):
            databases[name][table] = line.split("VALUES ('", 1)[1][:-3].split("'),('")
    return databases


def main(args):
    state = json.loads(STATE.read_text(encoding="utf-8"))
    containers, line = state["containers"], " ".join(args)
    state["calls"].append(line)

    def save():
        STATE.write_text(json.dumps(state), encoding="utf-8")
    for kind in ("fail", "crash"):
        for word in state[kind]:
            if word in line:
                state[kind].remove(word)
                save()
                if kind == "crash":
                    os.killpg(os.getpgrp(), signal.SIGKILL)
                print(f"made to fail: {word}", file=sys.stderr)
                return 1
    save()
    version = os.environ.get("RELEASE_VERSION", "")
    if args[0] == "compose":
        if args[1] == "version":
            return 0
        words = args[args.index("-f") + 2:]
        if words[0] == "up":
            for name in (n for n in ("mysql", "redis", "server") if n in words):
                old = containers.get(name, {})
                containers[name] = {"running": True, "version": version if name == "server" else old.get("version", version), "restarts": 0}
                if name == "mysql" and not state["databases"]:
                    state["databases"] = {name: {} for name in state["owners"]}
                if name == "server" and version in state["broken"]:
                    containers[name].update(running=False, restarts=3)
        elif words[0] == "stop":
            for name in words[1:] or list(containers):
                if name in containers:
                    containers[name]["running"] = False
        elif words[0] == "run":
            if words[-3] == "migrate":
                for table in state["migrations"].get(version, []):
                    state["databases"][state["owners"][0]].setdefault(table, [])
                if version in state["badMigration"]:
                    save()
                    print("error: migrate game: syntax error", file=sys.stderr)
                    return 1
            elif version in state["badCheck"]:
                print("error: unknown field", file=sys.stderr)
                return 1
        elif words[0] == "rm":
            containers.pop(words[-1], None)
        save()
    elif args[0] == "ps":
        name = next(a.split("=")[-1] for a in args if "compose.service=" in a)
        if name in containers and (containers[name]["running"] or "-a" in args):
            print("id-" + name)
    elif args[0] == "inspect":
        entry = containers[args[1][3:]]
        text = args[args.index("-f") + 1]
        for key, value in {"{{.State.Running}}": str(entry["running"]).lower(), "{{.RestartCount}}": str(entry["restarts"]), "{{.State.ExitCode}}": "0",
                           "{{.State.Status}}": "running" if entry["running"] else "exited", "{{.Config.Image}}": "image:" + entry["version"]}.items():
            text = text.replace(key, value)
        print(text)
    elif args[0] == "exec" and "mysqldump" in args:
        sys.stdout.write(dump(state["databases"]))
    elif args[0] == "exec" and "mysql" in args:
        text = sys.stdin.read()
        if text.startswith("SHOW DATABASES"):
            print("\n".join(["mysql", *state["databases"]]))
        elif "information_schema" in text:
            print(len(dump(state["databases"])))
        elif text.startswith("DROP DATABASE"):
            state["databases"] = {name: {} for name in state["databases"]}
            save()
        else:
            state["databases"] = load(text)
            save()
    elif args[0] == "exec":
        state["told"].append([containers["server"]["version"], *args[3:]])
        save()
    elif args[0] == "info":
        print(state["architecture"])
    elif args[0] == "logs":
        print("server log")
    elif args[0] == "run":
        print("  0: 0100007F:1F90 02004064:C350 01")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
