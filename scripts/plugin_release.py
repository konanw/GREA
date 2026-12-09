"""Verify portable assets against the exact release source and native acceptance."""
import json
from pathlib import Path
import tempfile
import zipfile

from build_plugin import write_product
from plugin_targets import ARCHIVE, report_name
from plugin_bundle import inventory, read_source, sha256, verify_archive

ISOLATION = {'moved_unicode_space_path','independent_tools_home','offline_after_setup','installation_unchanged'}


def validate(archive, report, source_root, version, revision):
    manifest = verify_archive(archive)
    runtime = manifest.get('runtime', 'pinned-git')
    if runtime not in ('pinned-git', 'bundled'):
        raise ValueError('Unknown plugin runtime')
    bundled = runtime == 'bundled'
    source, identity = read_source(source_root, bundle_runtime=bundled)
    digest = identity['source_tree_sha256']
    if identity['source_revision'] != revision:
        raise ValueError('Checked-out source differs from the release revision')
    if (manifest.get('target'),manifest.get('kind'),manifest.get('version'),manifest.get('source_revision'),
        manifest.get('source_kind'),manifest.get('source_dirty'),manifest.get('source_tree_sha256')) != (
            'portable','portable-plugin',version,revision,'commit',False,digest):
        raise ValueError('Archive does not match the release source')
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp)/'grea'
        write_product(source,tree,revision,bundle_runtime=bundled)
        expected = inventory(tree)
        for name, record in expected.items():
            record['mode'] = source.get(name,(None,0o644))[1]&0o777
        if expected != manifest['files']:
            raise ValueError('Portable product differs from its committed projection')
    value = json.loads(Path(report).read_text(encoding='utf-8'))
    if (value.get('status'),value.get('target'),value.get('version'),value.get('archive_sha256'),
        value.get('source_tree_sha256'),value.get('source_kind')) != ('pass','portable',version,sha256(archive),digest,'commit'):
        raise ValueError('Acceptance report does not match this artifact')
    if not all(value.get('isolation',{}).get(key) is True for key in ISOLATION):
        raise ValueError('Incomplete offline/relocation checks')
    if bundled and value['isolation'].get('cold_start_without_checkout') is not True:
        raise ValueError('Bundled runtime requires a cold installation without a source checkout')
    if not all(value.get('clients',{}).get(c,{}).get('status')=='pass' for c in ('codex','claude')):
        raise ValueError('Both MCP configurations must pass')
    artifact = {'name':ARCHIVE,'kind':'plugin','version':version,'target':'portable','bytes':Path(archive).stat().st_size,
                'sha256':sha256(archive),'files':len(expected),'root_directory':'grea'}
    if 'runtime' in manifest:
        artifact['runtime'] = runtime
    return artifact, {'name':report_name('portable'),'bytes':Path(report).stat().st_size,'sha256':sha256(report)}


def validate_client(report, archive, target, version, name=None):
    value=json.loads(Path(report).read_text(encoding='utf-8'))
    manifest=verify_archive(archive)
    if value.get('target')!=target or value.get('temporary_directory_removed') is not True:raise ValueError('Native client target or temporary cleanup mismatch')
    if value.get('isolation',{}).get('independent_child_configuration') is not True or value.get('isolation',{}).get('credential_environment_inherited') is not False:raise ValueError('Native client configuration isolation incomplete')
    if (value.get('status'),value.get('archive_sha256'),value.get('source_tree_sha256'),value.get('version'),value.get('model_requests_sent')) != ('pass',sha256(archive),manifest['source_tree_sha256'],version,0):
        raise ValueError('Native client acceptance identity mismatch')
    client=value.get('clients',{}).get('codex',{})
    required=('version','entrypoint','install','registration','initialize','skills','tools','installed_session')
    if client.get('status')!='pass' or any(client.get('layers',{}).get(k,{}).get('status')!='pass' for k in required):
        raise ValueError('Native Codex installation/discovery incomplete')
    if client['layers']['installed_session'].get('version')!=version:raise ValueError('Installed session version mismatch')
    if manifest.get('runtime') == 'bundled' and client['layers']['installed_session'].get('cold_start_without_checkout') is not True:
        raise ValueError('Missing client-installed cold start of the bundled runtime')
    with zipfile.ZipFile(archive) as z:
        skill_count=sum(n.startswith('grea/plugin/skills/') and n.endswith('/SKILL.md') for n in z.namelist())
        tool_count=len(json.loads(z.read('grea/schemas/operations.json'))['operations'])
    if not skill_count or not tool_count or client['layers']['skills'].get('count')!=skill_count or client['layers']['tools'].get('count')!=tool_count:
        raise ValueError('Native Codex catalog incomplete')
    if manifest['target']!=target:raise ValueError('Native client target mismatch')
    return {'name':name or Path(report).name,'bytes':Path(report).stat().st_size,'sha256':sha256(report)}
