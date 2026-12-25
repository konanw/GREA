"""The files of a WeChat mini-game code package: main package, subpackages and their sizes. Nothing is executed or changed."""

import re
from fnmatch import fnmatchcase
from json import JSONDecodeError
from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.io import load, read, safe

from . import artifact

APP_ID = re.compile(r"wx[0-9a-f]{16}")
TOOL_FILES = ("project.private.config.json", ".DS_Store")  # written beside the package by the DevTools and macOS, never sent
CODE_BYTES = 2 * 1024**3  # of one file; far above the platform's limit


def without_ids(text):
    """Text for a report or a log: an AppID in it is replaced."""
    return APP_ID.sub("<AppID>", text)


class Package:
    """One folder with game.json, as the WeChat DevTools open and send it."""

    def __init__(self, folder):
        self.root = safe(folder)
        if not (self.root / "game.json").is_file():
            fail("WEIXIN_PACKAGE", folder, "这里不是小游戏代码包（缺 game.json）。给出开发者工具里打开的那个目录。")
        self.game = self.document("game.json")
        self.project = self.document("project.config.json") if (self.root / "project.config.json").is_file() else {}
        inventory = [row for row in artifact.inventory(self.root) if row["path"].rsplit("/", 1)[-1] not in TOOL_FILES]
        self.content_sha256 = artifact.content_sha256(inventory)
        self.ignored = [row["path"] for row in inventory if self._is_ignored(row["path"])]
        left = set(self.ignored)
        self.files = [row for row in inventory if row["path"] not in left]
        self.subpackages = self._subpackages()

    def document(self, name):
        try:
            value = load(read(self.root / name, max_bytes=16 * 1024**2))
        except (UnicodeDecodeError, JSONDecodeError) as error:
            fail("WEIXIN_PACKAGE", name, f"这个文件不是正确的 JSON：{error}")
        if not isinstance(value, dict):
            fail("WEIXIN_PACKAGE", name, "这个文件应当是一个 JSON 对象。")
        return value

    def _subpackages(self):
        """[(name, root)]: the root is a folder, or one script for a subpackage of a single file."""
        rows = self.game.get("subpackages", self.game.get("subPackages", []))
        if not isinstance(rows, list) or not all(isinstance(row, dict) and isinstance(row.get("root"), str) for row in rows):
            fail("WEIXIN_PACKAGE", "game.json", "subpackages 里每一项都要有 root。")
        result = []
        for row in rows:
            root = row["root"].strip("/")
            if not root or ".." in Path(root).parts:
                fail("WEIXIN_PACKAGE", "game.json", f"分包的 root 不对：{row['root']}")
            result.append((str(row.get("name") or root), root))
        return result

    def _is_ignored(self, path):
        """packOptions.ignore: files the DevTools leave out of the package."""
        options = self.project.get("packOptions")
        rows = options.get("ignore", []) if isinstance(options, dict) else []
        name = path.rsplit("/", 1)[-1]
        for row in rows if isinstance(rows, list) else ():
            value = row.get("value") if isinstance(row, dict) else None
            if not isinstance(value, str) or not value:
                continue
            plain = value.strip("/")
            if {"folder": path.startswith(plain + "/"), "file": path == plain, "suffix": name.endswith(value),
                    "prefix": name.startswith(value), "glob": fnmatchcase(path, plain)}.get(row.get("type"), False):
                return True
        return False

    def part(self, root):
        """The files of one subpackage."""
        return [row for row in self.files if row["path"] == root or row["path"].startswith(root + "/")]

    def main(self):
        inside = {row["path"] for _, root in self.subpackages for row in self.part(root)}
        return [row for row in self.files if row["path"] not in inside]

    def sizes(self):
        subpackages = [dict(name=name, bytes=sum(row["bytes"] for row in self.part(root))) for name, root in self.subpackages]
        main = sum(row["bytes"] for row in self.main())
        return dict(main=main, package=sum(row["bytes"] for row in self.files), subpackages=subpackages)

    def raw(self, path):
        return read(self.root / path, max_bytes=CODE_BYTES)

    def scripts(self):
        return [row["path"] for row in self.files if row["path"].lower().endswith(".js")]

    def delivered_sha256(self):
        """Identity without the project settings, which the DevTools may rewrite when they open the package."""
        return artifact.content_sha256([row for row in self.files if row["path"] != "project.config.json"])

    def app_id(self):
        """Never put this into a result."""
        value = self.project.get("appid")
        return value if isinstance(value, str) else ""
