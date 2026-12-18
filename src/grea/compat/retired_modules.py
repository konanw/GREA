"""Compatibility entry for commands of a renamed module, for example ``grea research ...`` (now ``grea analyze ...``).

The old spelling is rewritten to the current module and action before the public command router sees it, so the
command, its receipt and its exit code are those of the current command. A notice on stderr names the new form.
The names themselves live in ``grea.kernel.legacy_names``; catalogs, guides and skills list only the current ones.
"""
import sys

from grea.kernel.legacy_names import RETIRED_ACTIONS, RETIRED_MODULES


def current(argv):
    """(argv, notice): a retired module and action replaced by the current ones; notice is None when unchanged."""
    words = list(argv)
    start = 2 if words[:1] == ["--request"] else 1 if words[:1] and (words[0].startswith("--request=") or words[0] == "commands") else 0
    module = words[start] if len(words) > start else None
    if module not in RETIRED_MODULES:
        return words, None
    words[start] = RETIRED_MODULES[module]
    old_action = words[start + 1] if len(words) > start + 1 and not words[start + 1].startswith("-") else None
    action = RETIRED_ACTIONS.get((module, old_action), old_action)
    if old_action is not None:
        words[start + 1] = action
    old = " ".join(filter(None, ("grea", module, old_action)))
    new = " ".join(filter(None, ("grea", words[start], action)))
    return words, (f"注意：`{old}` 已改为 `{new}`，旧写法只为兼容保留。"
                   f" Note: `{old}` is now `{new}`; the old form is kept for compatibility.")


def redirect(argv):
    """The argv to route, after telling the user about a retired module name."""
    words, notice = current(argv)
    if notice:
        print(notice, file=sys.stderr)
    return words
