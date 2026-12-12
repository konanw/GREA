"""Neutral command model, transport-neutral results and parser inspection.

Commands are declared by feature modules and executed by the interface layer;
serialization belongs to the entry point.
"""

import argparse
import json
import textwrap
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CommandResult:
    value: Any = None
    exit_code: int = 0
    diagnostics: str = ""
    error: dict[str, Any] | None = None


def structured(operation):
    """Adapt an existing (value, exit code) operation without serializing it."""

    def execute(arguments, argv, parser):
        value, code = operation(arguments)
        return CommandResult(value, code)

    return execute


class StageActions:
    """Per-action parameter declarations and handlers for a historical stage module.

    Each action is declared once, next to its handler::

        actions = StageActions("recovery")

        @actions.declare("query-tables", route="query-tables")
        def _query_tables_parameters(sub):
            p = sub.add_parser("query-tables")
            ...

        @actions.handle("query-tables")
        def _query_tables(args, *, usage_parser):
            ...

    ``register``, ``dispatch`` and ``routes`` keep the stage-module protocol used by the
    public catalog and the compatibility CLIs; parsers are built in declaration order.
    ``route`` is the public action prefix (``None`` keeps a legacy-only action).
    """

    def __init__(self, stage):
        self.stage = stage
        self._declarations = []
        self._handlers = {}
        self.routes = {}

    def declare(self, *names, route=..., routes=None):
        if routes is None:
            routes = {name: name if route is ... else route for name in names}
        if not names or set(names) != set(routes) or any(n in self.routes for n in names):
            raise ValueError(f"Invalid or duplicate {self.stage} action declaration: {names}")

        def decorate(function):
            self._declarations.append(function)
            self.routes.update((name, routes[name]) for name in names)
            return function

        return decorate

    def handle(self, *names):
        def decorate(function):
            for name in names:
                if name in self._handlers:
                    raise ValueError(f"Duplicate {self.stage} handler: {name}")
                self._handlers[name] = function
            return function

        return decorate

    def register(self, sub, *, include_intake_plan=True):
        import inspect

        for declaration in self._declarations:
            if "include_intake_plan" in inspect.signature(declaration).parameters:
                declaration(sub, include_intake_plan=include_intake_plan)
            else:
                declaration(sub)

    def dispatch(self, args, **context):
        handler = self._handlers.get(args.command)
        if handler is None:
            raise ValueError(f"Unknown {self.stage} command: {args.command}")
        return handler(args, **context)


def nonfinite(value):
    raise ValueError(f"Non-finite JSON number: {value}")


def json_value(text):
    return json.loads(text, parse_constant=nonfinite)


def core_parser(operation, description, schema):
    p = argparse.ArgumentParser(description=description)
    for key, field in schema["properties"].items():
        kind = field.get("type")
        options = dict(
            dest=key,
            required=key in schema.get("required", []),
            default=argparse.SUPPRESS,
            help=field.get("description"),
        )
        if kind == "boolean":
            options["action"] = argparse.BooleanOptionalAction
        elif kind in ("integer", "number"):
            options["type"] = int if kind == "integer" else float
        elif kind == "array" and field.get("items", {}).get("type") == "string":
            options["action"] = "append"
        elif kind not in ("string",):
            options["type"] = json_value
        if "enum" in field:
            options["choices"] = field["enum"]
        p.add_argument("--" + key.replace("_", "-"), **options)
    return p


def leaves(parser, path=(), defaults=None, help_text=""):
    defaults = {} if defaults is None else defaults
    sub = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
    if sub is None:
        yield path, defaults, parser, (parser.description or help_text or "").strip()
        return
    descriptions = {a.dest: a.help for a in sub._choices_actions}
    for name, child in sub.choices.items():
        values = {**defaults, sub.dest: name}
        yield from leaves(child, (*path, name), values, descriptions.get(name, ""))


def public_flags(action, parser):
    flags = action.option_strings
    if "--out" in flags and "--output" not in parser._option_string_actions:
        return ["--output", *flags]
    return list(flags)


def parameters(parser):
    rows = []
    for a in parser._actions:
        if isinstance(a, argparse._HelpAction):
            continue
        flags = public_flags(a, parser)
        name = next((f[2:] for f in flags if f.startswith("--")), a.dest)
        kind = (
            "boolean"
            if isinstance(a, (argparse.BooleanOptionalAction, argparse._StoreTrueAction, argparse._StoreFalseAction))
            else getattr(a.type, "__name__", "str")
        )
        if kind == "json_value":
            kind = "json"
        field = dict(
            name=name,
            flags=flags,
            dest=a.dest,
            type=kind,
            required=a.required,
            nargs=a.nargs,
            repeatable=isinstance(a, argparse._AppendAction),
        )
        if a.choices is not None:
            field["choices"] = list(a.choices)
        if a.default != argparse.SUPPRESS:
            field["default"] = a.default
        if a.help:
            field["help"] = a.help
        rows.append(field)
    return rows


HELP_SECTIONS = {
    "conditions": "Conditions",
    "inputs": "Input artifacts",
    "effects": "Side effects",
    "nextSteps": "Next steps",
}


def command_help(parser, *, conditions=(), inputs=(), effects=(), next_steps=()):
    """Attach optional guidance to a shared parameter declaration."""
    notes = dict(conditions=conditions, inputs=inputs, effects=effects, nextSteps=next_steps)
    parser.command_help = {key: entries for key, entries in notes.items() if entries}


@dataclass
class Command:
    module: str
    name: str
    path: tuple
    parser: argparse.ArgumentParser
    defaults: dict
    description: str
    handler: Callable[[argparse.Namespace, list[str], argparse.ArgumentParser], CommandResult] | None = None
    schema: dict | None = None
    # A core operation is executed by the interface layer's dispatcher; features only declare it.
    operation: str | None = None

    def __post_init__(self):
        self.parser.prog = f"grea {self.module} {self.name}"
        self.parser.description = self.description
        # Register the standard spelling on this parser only. Old stage
        # parsers are constructed separately and retain their original flags.
        if "--out" in self.parser._option_string_actions and "--output" not in self.parser._option_string_actions:
            action = self.parser._option_string_actions["--out"]
            self.parser._option_string_actions["--output"] = action
            action.option_strings.insert(0, "--output")
        self.parser.allow_abbrev = False

    def format_help(self):
        text = self.parser.format_help()
        for key, entries in getattr(self.parser, "command_help", {}).items():
            text += f"\n{HELP_SECTIONS[key]}:\n"
            for entry in entries:
                text += textwrap.fill(
                    entry, initial_indent="  - ", subsequent_indent="    ",
                    break_on_hyphens=False, break_long_words=False,
                ) + "\n"
        return text

    def describe(self):
        groups = [
            dict(required=g.required, options=[a.dest for a in g._group_actions])
            for g in self.parser._mutually_exclusive_groups
        ]
        # Terminal width affects normal --help, never the versioned interface description.
        formatter = argparse.HelpFormatter(self.parser.prog, width=100)
        formatter.add_usage(
            self.parser.usage, self.parser._actions, self.parser._mutually_exclusive_groups, prefix="usage: "
        )
        row = dict(
            module=self.module,
            action=self.name,
            usage=" ".join(formatter.format_help().split()),
            description=self.description,
            parameters=parameters(self.parser),
            exclusiveGroups=groups,
        )
        if self.schema is not None:
            row["requestSchema"] = self.schema
        for key, entries in getattr(self.parser, "command_help", {}).items():
            row[key] = list(entries)
        return row
