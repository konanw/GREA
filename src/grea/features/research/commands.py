"""Command ownership for the research feature."""

import argparse

HELPERS = ("research_report",)
OPERATIONS = ("inspect_target",)
RECOVERY = "grea.features.research.recovery"
DEVELOPMENT = None


def _scan_package(args):
    from .analysis import scan_package

    return scan_package(args)


def _analysis_report(args):
    from .analysis import analysis_report

    return analysis_report(args)


def analysis_commands():
    """The package analysis. Both commands are declared once here, for the command line and MCP alike."""
    from grea.contracts.command import Command, command_help, structured

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Original package you may analyse: APK, XAPK, plain wxapkg or an unpacked directory")
    parser.add_argument("--output", required=True, help="New directory for analysis.json; the package is only read")
    command_help(parser, inputs=("Unity and Cocos Creator are counted in full; LayaAir and Egret are only identified.",
                                 "An encrypted WeChat package stops with the command that decrypts it."),
                 effects=("Reads the package where it is; nothing is unpacked or run. Writes only analysis.json.",),
                 conditions=("Exit code 0 means the analysis is complete; unknown values and their reasons are in the result.",
                             "Exit code 3 means nothing analysable was found, or the package must be prepared first."),
                 next_steps=("grea research analysis-report --analysis analysis.json --output DIR writes the HTML report.",))
    yield Command("research", "scan-package", ("scan-package",), parser, {},
                  "Identify the technology stack, platform facts and scale of an original game package, each with its evidence.",
                  structured(_scan_package))

    parser = argparse.ArgumentParser()
    parser.add_argument("--analysis", help="analysis.json from grea research scan-package")
    parser.add_argument("--research", help="research.json from grea research research-report, or its input file")
    parser.add_argument("--output", required=True, help="New directory for report.html and report.md")
    command_help(parser, effects=("Writes one self-contained report.html (no network resources, pictures embedded) and report.md.",),
                 next_steps=("Open report.html in a browser. Every conclusion links to its evidence in the appendix.",))
    yield Command("research", "analysis-report", ("analysis-report",), parser, {},
                  "Combine the package analysis and the research results into one local HTML report.",
                  structured(_analysis_report))


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    yield from analysis_commands()
    yield from core_commands("research", OPERATIONS)
    yield from helper_commands("research", HELPERS)
    if RECOVERY:
        yield from stage_commands("research", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("research", DEVELOPMENT, "development")
