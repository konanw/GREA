"""The user's configuration of an asset directory: categories, words that mean the same, and where the assets came from."""
import json
import re
import unicodedata

from grea.kernel.errors import fail

UNSORTED = "未分类"


def folded(text):
    """Text the way it is compared: macOS stores accents and some Asian letters in pieces, other systems in one."""
    return unicodedata.normalize("NFC", text).casefold()


class Config:
    def __init__(self, document=None):
        document = document or {}
        self.document = document
        self.synonyms = {folded(word): [folded(other) for other in others] for word, others in document.get("synonyms", {}).items()}
        self._categories = [(row["category"], set(row.get("kinds", ())), _joined(row["match"]), _joined(row.get("notMatch"))) for row in document.get("categories", ())]
        self._sources = [(_joined(row["match"]), row["provenance"]) for row in document.get("sources", ())]

    def category(self, kind, text):
        """The first category whose rule fits; what no rule decides stays unsorted, it is not guessed."""
        for name, kinds, wanted, unwanted in self._categories:
            if (not kinds or kind in kinds) and wanted.search(text) and not (unwanted and unwanted.search(text)):
                return name
        return UNSORTED

    def provenance(self, text):
        return next((provenance for wanted, provenance in self._sources if wanted.search(text)), {})


def _joined(patterns):
    return re.compile("|".join(f"(?:{pattern})" for pattern in patterns), re.IGNORECASE) if patterns else None


def load(path):
    from jsonschema import Draft202012Validator

    from grea.contracts.asset_library import CONFIG_DOCUMENT

    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        fail("ASSET_CONFIG", str(path), f"The configuration cannot be read: {error}", "blocked")
    problems = sorted(Draft202012Validator(CONFIG_DOCUMENT).iter_errors(document), key=lambda error: str(list(error.path)))
    if problems:
        fail("ASSET_CONFIG", "/".join(map(str, problems[0].path)) or str(path), problems[0].message[:300], "blocked")
    for section in ("categories", "sources"):
        for number, row in enumerate(document.get(section, ())):
            for pattern in (*row["match"], *row.get("notMatch", ())):
                try:
                    re.compile(pattern)
                except re.error as error:
                    fail("ASSET_CONFIG", f"{section}/{number}", f"{pattern!r} is no regular expression: {error}", "blocked")
    return Config(document)
