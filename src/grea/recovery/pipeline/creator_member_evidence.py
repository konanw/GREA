"""Attach source SDK declaration locations to the same members the Unity exporter actually binds."""
import json
import os
from collections import Counter
from pathlib import Path
import subprocess

from grea.common import package_root
from grea.host.provider_tools import node_executable
from grea.recovery.io import encoded, sha

SOURCES = Path(__file__).parents[1] / 'sources'
SDK = {
    '24': ('2.4.15', 'utils/api/creator.d.ts'),
    '38': ('3.8.8', 'resources/3d/engine/bin/.declarations/cc.d.ts'),
}


def provider(baseline):
    version, relative = SDK[baseline]
    override = os.environ.get('GREA_CREATOR' + baseline + '_DECLARATIONS')
    sdk = Path(override).expanduser() if override else Path('/Applications/Cocos/Creator') / version / 'CocosCreator.app/Contents/Resources' / relative
    if baseline == '38' and not override and os.environ.get('GREA_CREATOR38_ENGINE'):
        sdk = Path(os.environ['GREA_CREATOR38_ENGINE']) / 'bin/.declarations/cc.d.ts'
    tools = package_root() / 'tools/cocos'
    lockfile = tools / 'package-lock.json'
    lock = json.loads(lockfile.read_bytes())['packages'].get('node_modules/typescript', {}) if lockfile.is_file() else {}
    package = tools / 'node_modules/typescript'
    compiler = package / 'lib/typescript.js'
    spec = dict(baselineId=baseline, typescriptVersion=lock.get('version'), declarationFile=Path(relative).name,
                declarationSha256=sha(sdk.read_bytes()) if sdk.is_file() else None)
    if not sdk.is_file():
        spec['status'] = 'sdk_unavailable'
    elif not lock or not compiler.is_file() or not (package/'package.json').is_file():
        spec['status'] = 'compiler_unavailable'
    elif json.loads((package/'package.json').read_bytes())['version'] != lock['version']:
        spec['status'] = 'compiler_version_mismatch'
    else:
        spec.update(status='available', compilerSha256=sha(compiler.read_bytes()))
    return spec, sdk.resolve(), compiler.resolve()


def attach(baseline, members, sources, files, source_bytes, *, native_probe=False):
    spec, sdk, compiler = provider(baseline)
    path = 'Analysis/Code/Creator/creator' + baseline + '-declarations.json'
    readback = 'Analysis/Readback/creator' + baseline + '-member-verification.json'
    catalog, analyses, totals = {}, {}, Counter()
    checks = {}
    for source in sources:
        digest = source['sha256']
        if digest in analyses or not source.get('sourceMap'):
            continue
        sites = json.loads(files[source['sourceMap']])['members']
        if spec['status'] != 'available':
            continue
        raw = source_bytes(digest)
        request = dict(source=raw.decode('utf-8'), sha256=digest, members=sites, sdkSha256=spec['declarationSha256'])
        env = {k:v for k,v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
        run = subprocess.run([node_executable(), '--max-old-space-size=3072', '--stack-size=3072', str(SOURCES/'creator-declarations.cjs'),
                              str(compiler), str(sdk), baseline], input=json.dumps(request, ensure_ascii=False).encode(),
                             capture_output=True, env=env, timeout=300)
        if run.returncode:
            raise ValueError('Creator declaration analysis failed: ' + run.stderr.decode(errors='replace')[:1200])
        doc = json.loads(run.stdout)
        if (doc['sha256'], doc['sdkSha256'], doc['compilerVersion']) != (digest, spec['declarationSha256'], spec['typescriptVersion']):
            raise ValueError('Creator declaration analysis identity mismatch')
        catalog.update(doc['declarations'])
        analyses[digest] = dict(members=doc['members'], parseDiagnostics=doc['sourceParseDiagnostics'],
                                sourceInstanceCalls=doc['localCalls'], inferenceLimits=doc['inferenceLimits'])
        for key, row in doc['members'].items():
            result = checks.setdefault(key, [set(), 0, 0])
            result[0].update(row['declarations'])
            result[1] += row['sourceResolved']
            result[2] += row['pathResolved']
    for member in members:
        ids, direct, mapped = checks.get(member['path'], ((), 0, 0))
        status = ('resolved' if direct + mapped == member['uses'] else 'partial') if ids else (
            'unresolved' if spec['status'] == 'available' else spec['status'])
        assessment = member['bindingAssessment']
        assessment.update(officialDeclaration=dict(status=status, ids=sorted(ids), sourceSites=direct, mappedPathSites=mapped),
                          csharpCallable='not_run', unityBehavior='not_run')
        totals[status] += 1
    files[path] = encoded(dict(schemaVersion=1, provider=spec, declarations=catalog, sources=analyses))
    summary = dict(path=path, sha256=sha(files[path]), provider=spec, byDeclaration=dict(totals), nativeReadback=readback)
    if native_probe:
        summary['nativeCommand'] = 'Grea.Editor.CreatorMemberVerification.Run'
    return summary


def editor_probe(host, baseline, inventory):
    target = Path(__file__).parents[1] / 'targets/CreatorMemberVerification.cs'
    body = target.read_text().replace('@@NAMESPACE@@', host['namespace']).replace('@@ADAPTER@@', host['valueAdapter'])
    return {'Assets/Game/Editor/Conversion/CreatorMemberVerification.cs': body.replace('@@BASELINE@@', baseline).replace('@@INVENTORY_SHA@@', sha(inventory)).encode()}

def possible_members(possible):
    return [dict(path=path, sources=dict(origins), bindingAssessment=dict(
        officialDeclaration=dict(status='ambiguous_receiver'), csharpCallable='not_run', unityBehavior='not_run'))
        for path, origins in sorted(possible.items())]
