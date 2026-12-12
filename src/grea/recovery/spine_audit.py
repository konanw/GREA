"""Read-only attachment admission of owned Spine 3.8 binary exports."""
from collections import Counter
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from grea.common import package_root
from grea.recovery.io import inside, load, new_output, read, safe, sha, write_json
from grea.recovery.sources.compiled import fail
from grea.recovery.layout.standard import find_analysis
from grea.recovery.byte_budgets import GENERATED_DOCUMENT_NODES


PARSER = 'spine-csharp.dll'
MAX_CLOSURES = 25_000
MAX_PROBE_BYTES = 512 * 1024**2
MAX_MEMBER = 32 * 1024**2
OK = 'SPINE_ATTACHMENTS_PARSED'


def _pinned(raw, digest, path):
    if sha(raw) != digest:
        fail('SPINE_AUDIT_IDENTITY', str(path), 'Bytes differ from the expected SHA-256')
    return raw


def _candidate(root, pin, requested):
    path = root/'manifest.json'
    manifest = load(_pinned(read(path, max_bytes=128 * 1024**2), pin, path), max_nodes=GENERATED_DOCUMENT_NODES)
    files = {f['path']: f for f in manifest['files']}
    if len(files) != len(manifest['files']):
        fail('SPINE_AUDIT_IDENTITY', str(path), 'Duplicate paths in candidate manifest')

    def owned_bytes(relative, member=None):
        path = inside(root, relative)
        item = files.get(relative)
        if item is None or (member is not None and
                            (item['sha256'], item['bytes']) != (member['sha256'], member['bytes'])):
            fail('SPINE_AUDIT_NOT_OWNED', relative, 'Spine evidence differs from candidate ownership')
        raw = _pinned(read(path, max_bytes=MAX_MEMBER), item['sha256'], path)
        if len(raw) != item['bytes']:
            fail('SPINE_AUDIT_IDENTITY', relative, 'Candidate length differs')
        return raw

    relative = find_analysis(root, 'spine-closures.json').relative_to(root).as_posix()
    report = owned_bytes(relative)
    document = load(report)
    rows = document['skeletons']
    if not 1 <= len(rows) <= MAX_CLOSURES:
        fail('SPINE_AUDIT_BUDGET', relative, 'Spine closure count outside the supported budget')
    by_id = {row['sourceId']: row for row in rows}
    if len(rows) != len(by_id) or len(set(requested)) != len(requested) or set(requested) - by_id.keys():
        fail('SPINE_AUDIT_SELECTION', relative, 'Expected distinct identities present in the candidate')
    return [by_id[key] for key in requested] if requested else rows, sha(report), owned_bytes


def _provider(root, pin):
    path = root/'manifest.json'
    manifest = load(_pinned(read(path), pin, path))
    version = manifest['sourceVersion']
    if not isinstance(version, str) or not re.match(r'^3\.8\.', version):
        fail('SPINE_AUDIT_PROVIDER', str(path), 'A pinned Spine 3.8 runtime is required')
    raw = _pinned(read(inside(root, PARSER)), manifest['files'][PARSER], root/PARSER)
    return raw, dict(version=version, parserSha256=sha(raw), manifestSha256=pin)


def _run_parser(work, parser, count):
    dotnet = shutil.which('dotnet')
    if dotnet is None:
        fail('SPINE_AUDIT_TOOLCHAIN', 'dotnet', 'Install a local .NET 8 SDK to run the Spine attachment audit')
    source = package_root()/'tools/spine/attachment-audit/Program.cs'
    (work/'Program.cs').write_bytes(source.read_bytes())
    (work/PARSER).write_bytes(parser)
    (work/'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>', newline="\n")
    project = work/'Audit.csproj'
    project.write_text('''<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit>
  </PropertyGroup>
  <ItemGroup><Reference Include="spine-csharp"><HintPath>spine-csharp.dll</HintPath></Reference></ItemGroup>
</Project>
''', newline="\n")
    env = dict(os.environ, DOTNET_CLI_HOME=str(work/'dotnet-home'), DOTNET_CLI_TELEMETRY_OPTOUT='1',
               DOTNET_NOLOGO='1', DOTNET_MULTILEVEL_LOOKUP='0')

    def invoke(*args):
        try:
            proc = subprocess.run([dotnet, *args], cwd=work, env=env, capture_output=True, timeout=180)
        except subprocess.TimeoutExpired:
            fail('SPINE_AUDIT_TOOLCHAIN', 'dotnet', 'Spine parser operation exceeded the execution budget')
        if proc.returncode:
            # Source file paths are never used as compiler arguments.
            detail = (proc.stderr or proc.stdout).decode(errors='replace')[-800:].strip()
            fail('SPINE_AUDIT_TOOLCHAIN', 'dotnet', f'Spine parser operation exited {proc.returncode}: {detail}')
        return proc.stdout

    invoke('build', str(project), '-c', 'Release', '--configfile', str(work/'NuGet.Config'), '--nologo')
    output = invoke(str(work/'bin/Release/net8.0/Audit.dll'), str(work/'inputs'), str(count))
    parsed = [load(line) for line in output.splitlines()]
    if len(parsed) != count or any(not isinstance(row, dict) or 'code' not in row for row in parsed):
        fail('SPINE_AUDIT_RESULT', 'dotnet', 'Spine parser returned an incomplete asset census')
    return parsed


def audit(candidate, expected_manifest, runtime, expected_runtime, output, *, source_ids=()):
    root, provider = safe(candidate), safe(runtime)
    rows, closure_sha, owned_bytes = _candidate(root, expected_manifest, source_ids)
    parser, parser_identity = _provider(provider, expected_runtime)
    observations, jobs = [], []
    with TemporaryDirectory(prefix='grea-spine-attachments-') as temp:
        work = Path(temp).resolve()
        total = 0
        for row in rows:
            version = row.get('skeletonVersion')
            entry = dict(sourceId=row['sourceId'], sourceVersion=version, closureStatus=row['status'])
            observations.append(entry)
            if row['status'] != 'closure_recovered':
                entry.update(status='unverified', code=row.get('reason', 'SPINE_CLOSURE_UNAVAILABLE'))
                continue
            if row.get('skeletonSource') != 'native-binary' or not re.fullmatch(r'3\.8\.\d+', str(version)):
                entry.update(status='unverified', code='SPINE_AUDIT_FORMAT_UNSUPPORTED')
                continue
            directory = work/'inputs'/str(len(jobs))
            directory.mkdir(parents=True)
            owned = {item['path']: item for item in row['files']}
            for field, name in (('skeletonPath', 'skeleton.bytes'), ('atlasPath', 'source.atlas')):
                relative = row[field]
                raw = owned_bytes(relative, owned[relative])
                total += len(raw)
                if total > MAX_PROBE_BYTES:
                    fail('SPINE_AUDIT_BUDGET', relative, 'Select smaller batches of skeletons and atlas text')
                (directory/name).write_bytes(raw)
                entry[field] = relative
                entry[field + 'Sha256'] = owned[relative]['sha256']
            jobs.append(entry)
        if jobs:
            for entry, parsed in zip(jobs, _run_parser(work, parser, len(jobs)), strict=True):
                if parsed['code'] == OK and parsed.get('version') != entry['sourceVersion']:
                    parsed = dict(code='SPINE_AUDIT_VERSION_MISMATCH', version=parsed.get('version'))
                entry.update(parsed, status='parsed' if parsed['code'] == OK else 'blocked')

    counts = dict(Counter(row['status'] for row in observations))
    status = 'verified' if counts.get('parsed') == len(observations) else 'partial'
    out = new_output(output, [root, provider])
    report = out/'spine-attachment-audit.json'
    write_json(report, dict(schemaVersion=1, status=status, candidateManifestSha256=expected_manifest,
                            closureReportSha256=closure_sha, parser=parser_identity, scope='binary-skeleton-and-atlas-text',
                            nativeValidation='not_run', counts=counts, skeletons=observations))
    return dict(status=status, report=str(report), counts=counts)
