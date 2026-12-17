#!/usr/bin/env python3
"""Build a portable GREA plugin. uv provisions the locked third-party Python environment."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import tomllib
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from grea.brand_assets import validate_interface, validate_skill_interfaces
from plugin_bundle import encoded, inventory, read_source, sha256, verify_archive, write_archive
from plugin_targets import ARCHIVE, client_launch
from product_projection import project as project_product


def write_product(source, destination, revision="HEAD", *, bundle_runtime=False):
    source = project_product(source, revision, bundle_runtime=bundle_runtime)
    layout_key = 'plugin/skills/grea/assets/skill-layout.json'
    if layout_key in source:
        expected = json.loads(source[layout_key][0])['canonical_skills']
        actual = {name.split('/')[2] for name in source
                  if name.startswith('plugin/skills/') and name.endswith('/SKILL.md')}
        if len(expected) != len(set(expected)) or set(expected) != actual:
            raise ValueError('Plugin Skill set differs from declared stage architecture')
        validate_skill_interfaces(lambda path:source[path][0],expected)
    destination.mkdir(parents=True, exist_ok=False)
    for name, (data, mode) in sorted(source.items()):
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data); path.chmod(mode & 0o777)
    # Client manifests live at the installed package root; skills keep their source layout.
    for client in ('.codex-plugin', '.claude-plugin'):
        value = json.loads(source[f'plugin/{client}/plugin.json'][0])
        value['skills'] = './plugin/skills/'
        if client=='.claude-plugin':value['mcpServers']={'grea':client_launch('claude')}
        if client=='.codex-plugin':
            for key in ('composerIcon','logo','logoDark'):
                if key in value.get('interface',{}):
                    original=value['interface'][key]
                    if not original.startswith('./assets/'):raise ValueError('Unexpected source icon path')
                    value['interface'][key]='./plugin/'+original[2:]
            validate_interface(value,lambda path:(destination/path).read_bytes())
        path = destination / client / 'plugin.json'
        path.parent.mkdir(parents=True)
        path.write_bytes(encoded(value))
    (destination / '.mcp.json').write_bytes(encoded({'mcpServers':{'grea':client_launch('codex')}}))
    marketplace = destination/'.agents/plugins/marketplace.json'
    marketplace.parent.mkdir(parents=True)
    marketplace.write_bytes(encoded({'name':'grea-local','description':'Portable GREA skills and local MCP runtime.','plugins':[{
        'name':'grea','source':{'source':'local','path':'./'},
        'policy':{'installation':'AVAILABLE','authentication':'ON_USE'},'category':'Developer Tools'}]}))
    (destination/'.claude-plugin/marketplace.json').write_bytes(encoded({
        'name':'grea-local','description':'Portable GREA skills and local MCP runtime.',
        'owner':{'name':'GREA contributors'},'plugins':[{'name':'grea','source':'./'}]}))
    required = ['registry.json', 'launch.py', 'launch_tool.py', 'src/grea/cli.py',
                'plugin/version.json',
                'schemas/operations.json', 'schemas/unity-project.schema.json']
    if bundle_runtime:
        required.extend(['pyproject.toml', 'uv.lock', 'providers.lock.json', 'src/grea/features/system/commands.py',
                         'src/grea/recovery/__init__.py', 'src/grea/development/__init__.py', 'src/grea/compat/entry.py'])
    for name in required:
        if not (destination/name).is_file(): raise ValueError('Missing product resource: ' + name)


def build(out, *, worktree=False, tag=None, runtime='bundled'):
    if runtime not in ('bundled', 'pinned-git'):
        raise ValueError('Unknown plugin runtime: ' + runtime)
    bundle_runtime = runtime == 'bundled'
    source, identity = read_source(ROOT, worktree=worktree, bundle_runtime=bundle_runtime)
    version = tomllib.loads(source['pyproject.toml'][0].decode())['project']['version']
    metadata = json.loads(source['plugin/version.json'][0])
    versions = {version, metadata['version'], metadata['greaVersion']}
    for client in ('.claude-plugin','.codex-plugin'):
        versions.add(json.loads(source[f'plugin/{client}/plugin.json'][0])['version'])
    if len(versions)!=1:
        raise ValueError('Client and product versions differ')
    if tag:
        from release import identity as tag_identity
        tag_identity(tag, require_tag=True)
    out = Path(out).resolve()
    if out.exists():
        raise FileExistsError(out)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        tree = Path(tmp)/'grea'
        write_product(source, tree, identity['source_revision'], bundle_runtime=bundle_runtime)
        files = inventory(tree)
        for name, record in files.items():
            record['mode'] = source.get(name, (None,0o644))[1] & 0o777
        manifest = dict(schemaVersion=2,name='grea',kind='portable-plugin',version=version,
                        target='portable',runtime=runtime,files=files,**identity)
        (tree/'plugin-manifest.json').write_bytes(encoded(manifest))
        stage = Path(tmp)/'dist'
        stage.mkdir()
        archive = stage/ARCHIVE
        write_archive(tree,archive,identity['source_timestamp'])
        verify_archive(archive)
        result = dict(version=version,runtime=runtime,archive=ARCHIVE,sha256=sha256(archive),bytes=archive.stat().st_size,**identity)
        (stage/'plugin-build.json').write_bytes(encoded(result))
        (stage/'SHA256SUMS').write_text(result['sha256']+'  '+ARCHIVE+'\n',encoding='utf-8', newline='\n')
        stage.rename(out)
    return result


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--worktree',action='store_true',help='Build an unpublished preview from the working tree')
    parser.add_argument('--runtime', choices=('bundled', 'pinned-git'), default='bundled',
                        help='Bundle the GREA implementation for private distribution (default), or build the public Git-backed projection')
    parser.add_argument('--tag')
    args = parser.parse_args()
    print(json.dumps(build(args.out,worktree=args.worktree,tag=args.tag,runtime=args.runtime)))
