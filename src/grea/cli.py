"""GREA command line: public module commands, MCP and version; everything else is compatibility.

Public ``grea MODULE ACTION`` invocations (and ``--request``) go through
``grea.commands.interface.route``.  Historical stage CLIs, helper passthrough and the
core-operation argv tree live in ``grea.compat.entry``.
"""
import os,sys
from . import __version__


def legacy_main(tool_id,arguments):
    from .compat.entry import legacy_main as passthrough
    return passthrough(tool_id,arguments)


def main():
    if os.name=='nt':
        for stream in (sys.stdin,sys.stdout,sys.stderr):
            if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
    argv=sys.argv[1:]
    if not argv or argv in (["--help"], ["-h"]):
        from .features.catalog import MODULES
        print("GREA — game analysis, recovery and development")
        print("usage: grea [--request FILE|-] MODULE ACTION [parameters]")
        print("       grea commands [MODULE [ACTION]] [--json]")
        print("       grea install [TOOL ...] | grea --version | grea mcp")
        print()
        for name, description in MODULES.items():
            print(f"  {name:10} {description}")
        return 0
    if argv[:1] == ['install']:
        import argparse,json
        parser = argparse.ArgumentParser(prog="grea install", description="Prepare the default toolchain or named providers in the user cache.")
        parser.add_argument("tools", nargs="*", help="Tool or runtime IDs in providers.lock.json, or unity-editor for the supported Editor")
        options = parser.parse_args(argv[1:])
        from .providers import install_tools
        from .common import GreaError
        try:
            print(json.dumps(install_tools(options.tools), ensure_ascii=False, indent=2))
        except GreaError as error:
            print(json.dumps(error.as_dict(), ensure_ascii=False), file=sys.stderr)
            return 2
        return 0
    if argv==['--version']:
        print(__version__);return 0
    if argv==['mcp']:
        from .mcp_server import main as serve
        serve();return 0
    from .compat.retired_modules import redirect
    argv = redirect(argv)
    from .commands.interface import route
    routed = route(argv)
    if routed is not None:
        return routed
    from .compat.entry import main as compatibility
    return compatibility(argv)

if __name__=='__main__':raise SystemExit(main())
