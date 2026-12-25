#!/usr/bin/env python3
"""Make the places the example needs: the game, a tree used only for merging, and a colleague's copy with one new commit.

The commit raises a price. With --break it does so far enough that one segment of the acceptance no longer passes.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent


def git(folder, *words):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=Example", "-c", "user.email=example@example.invalid", *words],
                          check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def settle(folder):
    """Merge commits are made by GREA, which needs a name too."""
    git(folder, "config", "user.name", "Example")
    git(folder, "config", "user.email", "example@example.invalid")
    git(folder, "config", "core.autocrlf", "false")


def raised(folder, breaks=False):
    prices = json.loads((folder / "Rules/prices.json").read_text(encoding="utf-8"))
    prices["fan"] = 8
    if breaks:
        prices["drum"] = 75
    (folder / "Rules/prices.json").write_text(json.dumps(prices) + "\n", encoding="utf-8", newline="\n")
    git(folder, "commit", "-qam", "Sell fans")
    return git(folder, "rev-parse", "HEAD")


def create(out, breaks=False):
    out.mkdir(parents=True)
    game, merge, colleague = out / "game", out / "merge", out / "colleague"
    shutil.copytree(HERE / "Game", game, ignore=shutil.ignore_patterns("Build", "Logs", "__pycache__"))
    # Written here, because a file whose name starts with a dot is not part of the plugin archive.
    (game / ".gitignore").write_text("/Build/\n/Logs/\n__pycache__/\n", encoding="utf-8", newline="\n")
    git(game, "init", "-q", "-b", "main")
    settle(game)
    git(game, "add", "-A")
    git(game, "commit", "-qm", "A stall with three things")
    git(game, "branch", "next")
    git(game, "worktree", "add", "-q", "--detach", str(merge), "next")
    git(out, "clone", "-q", str(game), str(colleague))
    settle(colleague)
    return raised(colleague, breaks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New folder")
    parser.add_argument("--break", dest="breaks", action="store_true")
    options = parser.parse_args()
    print(create(options.output.resolve(), options.breaks))
