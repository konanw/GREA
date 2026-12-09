"""Compatibility entry: historical stage CLIs, helper passthrough and core-operation argv.

``grea.cli`` routes public module commands, ``mcp`` and ``--version`` itself and hands
every other argv here unchanged; outputs and exit codes are those of the 1.1 CLI.
"""
import argparse,json,os,sys,subprocess
from grea.host.paths import Path
from grea import __version__
from grea.common import GreaError,digest
from grea.contracts import CONTRACTS,catalog


def legacy_main(tool_id,arguments):
    from grea.registry import tool,command
    from grea.host.provider_tools import environment
    try:
        entry=tool(tool_id)
        argv=command(entry)+arguments
        env=environment(entry.get("canonical_id",tool_id)) if entry.get("acquisition") and not entry.get("configuration_source") else os.environ
        if os.name=='nt':return subprocess.call(argv,env=env)
        os.execve(argv[0],argv,env)
    except GreaError as e:print(e.code+': '+str(e),file=sys.stderr);return 2


def main(argv):
    if argv[:1] == ['recover']:
        from grea.compat.recover_cli import main as recover
        return recover(argv[1:])
    if argv[:1] == ['develop']:
        from grea.compat.develop_cli import main as develop
        return develop(argv[1:])
    p=argparse.ArgumentParser(prog='grea',description='Game Reverse Engineering and Assembly: game research, explicit Unity/Cocos targets, Go templates and MCP.')
    p.add_argument('--version',action='version',version=__version__)
    sub=p.add_subparsers(dest='operation',required=True)
    from grea.features.catalog import MODULES
    sub.add_parser('commands', help='List functional modules and command parameters')
    for module, label in MODULES.items():
        sub.add_parser(module, help=label)
    sub.add_parser('recover', help='Recover source packages, assets, Prefabs and code.')
    sub.add_parser('develop', help='Adopt, edit, verify and build development projects.')
    sub.add_parser('mcp',help='Serve stdio MCP using the official SDK; stdout is protocol-only.')
    sub.add_parser('catalog',help='Print generated operation/provider contracts as JSON.')
    legacy=sub.add_parser('legacy',help='Compatibility passthrough: retain existing helper argv, stdout and exit codes.')
    legacy.add_argument('tool_id');legacy.add_argument('arguments',nargs=argparse.REMAINDER)
    for name,(description,_,_) in CONTRACTS.items():
        q=sub.add_parser(name.replace('_','-'),help=description,description=description)
        group=q.add_mutually_exclusive_group()
        group.add_argument('request',nargs='?',default=None,help='JSON object; omitted for empty requests.')
        group.add_argument('--input',type=Path,help='Read a JSON request file.')
        q.add_argument('--json',action='store_true',help='Compatibility flag; output is always a structured JSON envelope.')
    args=p.parse_args(argv)
    if args.operation=='mcp':
        from grea.mcp_server import main as serve
        serve();return 0
    if args.operation=='legacy':
        return legacy_main(args.tool_id,args.arguments)
    if args.operation=='catalog':
        from grea.registry import load
        value={'schema_version':1,'product':'grea','version':__version__,'operations':catalog(),'providers':load()}
        value['catalog_sha256']=digest(value);print(json.dumps(value,ensure_ascii=False,indent=2));return 0
    from grea.application import dispatch
    try:request=json.loads(args.input.read_text(encoding='utf-8') if args.input else args.request or '{}',parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Non-JSON constant '+value)))
    except (OSError,ValueError) as e:
        from grea.common import envelope
        result=envelope(args.operation.replace('-','_'),status='error',error=GreaError('INVALID_JSON',str(e)))
    else:result=dispatch(args.operation.replace('-','_'),request)
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return {'ok':0,'partial':1,'error':2}[result['status']]
