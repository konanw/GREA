"""File names for exported assets: valid on every platform, and never the same twice.

An asset keeps the name it has in the game as far as a file system allows. Two that would end up in one file get a number, and
names that differ by case only count as the same, because they are on most Windows and macOS disks.
"""
import re
import unicodedata

UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f\ud800-\udfff]')
RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)
LONGEST = 60  # characters, which leaves room in the 255 bytes of a file name for any script and a number


def stem(name, fallback):
    """One path part made of ``name``; ``fallback`` when nothing of it can be kept."""
    text = UNSAFE.sub("_", unicodedata.normalize("NFC", name))[:LONGEST].strip(" .") or fallback
    return "_" + text if RESERVED.fullmatch(text) else text


def directory(relative):
    """The output directory of a source file: its own path, extension included, because two files may differ only by that."""
    return "/".join(stem(part, "_") for part in relative.replace("\\", "/").split("/"))


class Names:
    """Hands out paths; ``taken`` holds them in the form they are compared in."""

    def __init__(self):
        self._taken = set()

    def folder(self, relative):
        """The output directory of a source file, see ``directory``, or with a number when another file has it."""
        first = directory(relative)
        candidate, number = first, 2
        while candidate.casefold() in self._taken:
            candidate, number = f"{first}-{number}", number + 1
        self._taken.add(candidate.casefold())
        return candidate

    def path(self, folder, name, suffix, fallback):
        """``folder/name.suffix``, or with a number when an earlier asset has it."""
        first = stem(name, fallback)
        candidate, number = first, 2
        while f"{folder}/{candidate}{suffix}".casefold() in self._taken:
            candidate, number = f"{first}-{number}", number + 1
        self._taken.add(f"{folder}/{candidate}{suffix}".casefold())
        return f"{folder}/{candidate}{suffix}"
