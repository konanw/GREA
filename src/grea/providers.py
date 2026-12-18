"""Application bindings shared by the installer and the recovery feature commands."""
import importlib.util
import json
import os
import subprocess

from grea.common import GreaError, package_root
from grea.host.provider_tools import argv as provider_command, installed_editor, resolve, run
from grea.kernel.unity_version import UNITY_EDITOR


def install_tools(ids):
    from grea.registry import command, load, tool
    data = json.loads((package_root() / 'providers.lock.json').read_text(encoding='utf-8'))
    ids = ids or data['install_defaults']
    registered = {entry['id'] for entry in load()}
    helpers = {entry['tool_id'] for entry in data['providers']} - registered
    result = []
    for tool_id in dict.fromkeys(ids):
        if tool_id == "unity-editor":
            result.append({"tool_id":tool_id,"command":[unity_editor()]})
            continue
        if tool_id in helpers:
            result.append({'tool_id': tool_id, 'command': provider_command(tool_id)})
            continue
        entry = tool(tool_id)
        result.append({'tool_id':tool_id,'command':command(entry)})
    return result


def provider_path(tool_id, supplied=None):
    """Explicit action input, explicit registry binding, then managed installation."""
    if supplied:
        return str(supplied)
    from grea.registry import command, tool
    entry = tool(tool_id)
    if entry.get('configuration_source'):
        return command(entry)[0]
    return str(resolve(tool_id))


def unitypy_python():
    """Interpreter of the managed UnityPy, or None when this environment already has UnityPy."""
    if importlib.util.find_spec('UnityPy'):
        return None
    return provider_path('unitypy')


def unity_editor(version=UNITY_EDITOR):
    from grea.registry import command, tool
    cli = command(tool('unity_cli'))
    try:
        current = installed_editor(cli, version)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise GreaError('PROVIDER_UNAVAILABLE', 'Unity CLI could not list installed Editors.',details={'version':version,'cause':str(exc)}) from exc
    if current:
        return current
    if os.environ.get('GREA_OFFLINE')=='1':
        raise GreaError('PROVIDER_OFFLINE','Unity Editor is absent.',details={'version':version})
    try:
        run([*cli,'install',version,'--yes','--non-interactive'])
        current = installed_editor(cli, version)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise GreaError('PROVIDER_INSTALL_FAILED', 'Unity CLI could not complete Editor installation. Check Unity licenses and the configured install path.',details={'version':version,'cause':str(exc)}) from exc
    if not current:
        raise GreaError('PROVIDER_INSTALL_FAILED','Unity did not report an installed Editor.',details={'version':version})
    return current
