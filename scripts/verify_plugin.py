#!/usr/bin/env python3
"""Provision a relocated portable plugin and exercise both actual MCP launch configurations offline."""
import argparse
import traceback
from contextlib import contextmanager,ExitStack
import json
import hashlib
import io
from plugin_targets import native_target, TARGETS
import os
from pathlib import Path
import platform
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

from plugin_bundle import check, encoded, inventory, sha256, verify_archive
import home_writes
import plugin_conversions

ROOT = Path(__file__).resolve().parents[1]


def client_command(root, client):
    from plugin_targets import client_launch
    config = (root/'.mcp.json' if client=='codex' else root/'.claude-plugin/plugin.json')
    spec = json.loads(config.read_text(encoding='utf-8'))['mcpServers']['grea']
    if spec != client_launch(client):
        raise ValueError('Installed client command differs from portable manifest')
    script = (root/'launch.py').resolve(strict=True)
    if root.resolve() not in script.parents:
        raise ValueError('Launcher escapes installed plugin')
    return [spec['command'],*spec['args'][:-2],str(script),spec['args'][-1]],root


class Rpc:
    def __init__(self, command, cwd, env, security=None):
        if os.name=='nt':
            from grea.host.windows_process import OwnedProcess
            self.process=OwnedProcess(command,cwd,env=env,interactive=True,capabilities=security)
            for name in ('stdin','stdout','stderr'):
                setattr(self.process,name,io.TextIOWrapper(getattr(self.process,name),encoding='utf-8',write_through=True))
        else:
            self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            text=True, encoding='utf-8', bufsize=1, start_new_session=True)
        self.queue = queue.Queue(); self.stderr = []; self.counter = 0
        def read():
            for line in self.process.stdout:
                try: self.queue.put(json.loads(line))
                except ValueError: self.queue.put({'invalid_stdout': line[:300]})
            self.queue.put({'eof': True})
        def errors():
            for line in self.process.stderr:
                self.stderr.append(line)
                if len(self.stderr) > 100: del self.stderr[0]
        self.readers = [threading.Thread(target=read, daemon=True), threading.Thread(target=errors, daemon=True)]
        for reader in self.readers: reader.start()

    def send(self, value):
        self.process.stdin.write(json.dumps(value)+'\n'); self.process.stdin.flush()

    def request(self, method, params=None, timeout=30):
        self.counter += 1; identity = self.counter
        self.send({'jsonrpc':'2.0', 'id': identity, 'method': method, 'params': params or {}})
        deadline = time.monotonic()+timeout
        while time.monotonic() < deadline:
            try: value = self.queue.get(timeout=max(.01, deadline-time.monotonic()))
            except queue.Empty: break
            if 'eof' in value or 'invalid_stdout' in value:
                raise ValueError('MCP exited or polluted stdout: '+''.join(self.stderr)[-1000:])
            if value.get('id') != identity: continue
            if 'error' in value: raise ValueError('MCP protocol error: '+str(value['error']))
            return value['result']
        raise TimeoutError('MCP request timed out: '+method)

    def close(self):
        import signal
        if not self.process.stdin.closed: self.process.stdin.close()
        try: self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            if os.name=='nt':self.process.terminate()
            else:os.killpg(self.process.pid, signal.SIGTERM)
            try: self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                if os.name=='nt':self.process.kill()
                else:os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()
        for reader in self.readers: reader.join(timeout=2)
        self.process.stdout.close(); self.process.stderr.close()
        if os.name=='nt':self.process.settle();self.process.close()


def deny_runtime_checkout(env):
    for key in ('GREA_RUNTIME_SOURCE', 'GREA_HOME', 'GREA_RUNTIME_ROOT', 'GREA_PROVIDERS',
                'GREA_CODE_EXTENSIONS', 'PYTHONPATH', 'PYTHONHOME', 'GH_TOKEN', 'GITHUB_TOKEN', 'SSH_AUTH_SOCK'):
        env.pop(key, None)
    env.update(GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)


def detects_home_writes(root, home, base, command, work, env):
    """Failure of the home check once the plugin lets Cpp2IL unpack itself where .NET does by default."""
    if os.name == 'nt':
        # A fresh temporary folder: an earlier run on this machine may already have unpacked the program in the usual one.
        temporary = base/'temp'
        temporary.mkdir()
        env = dict(env, TEMP=str(temporary), TMP=str(temporary))
    line = "    env.setdefault('DOTNET_BUNDLE_EXTRACT_BASE_DIR', str(home() / 'dotnet-bundles'))\n"
    with plugin_conversions.replaced(root/'src/grea/host/provider_tools.py', line, ''):
        probe = subprocess.run([*command, 'doctor', json.dumps(dict(probe=True, tool_ids=['cpp2il']))], cwd=work, env=env,
                               stdout=subprocess.PIPE, timeout=120)
    check(probe.returncode == 0, 'Cpp2IL did not run, so the home check was not put to the test')
    return plugin_conversions.must_fail(
        lambda: home_writes.verify(home, unpacked=home_writes.unpacked_programs(env)), '.net')


def launcher_output(command, **options):
    """What the installed launcher printed; a failure carries its own error text into the report."""
    done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
    errors = done.stderr.decode('utf-8', 'replace')
    sys.stderr.write(errors)
    check(done.returncode == 0, f'launch.py {command[-1]} exited with {done.returncode}: {errors[-3000:]}')
    return done.stdout


def check_session(session, manifest, root):
    check(session['status'] == 'ok' and session['result']['version'] == manifest['version'], 'Session/version failed')
    check(os.path.samefile(session['result']['package_root'], root), 'Session depends on original checkout')
    if manifest.get('runtime') == 'bundled':
        hashes = {path.removeprefix('src/grea/'): record['sha256'] for path, record in manifest['files'].items()
                  if path.startswith('src/grea/') and path.endswith('.py')}
        payload = json.dumps(hashes, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        expected = {'version': manifest['version'], 'files': len(hashes), 'core_sha256': hashlib.sha256(payload).hexdigest()}
        check(session['result']['implementation'] == expected, 'Running Python modules differ from ZIP inventory')


def acceptance(bundle, install_providers=False):
    bundle = Path(bundle).resolve()
    sums = dict(line.split('  ',1)[::-1] for line in (bundle.parent/'SHA256SUMS').read_text().splitlines())
    check(sums.get(bundle.name)==sha256(bundle),'Plugin checksum mismatch')
    with tempfile.TemporaryDirectory(prefix='grea 安装 ') as tmp:
        base = Path(tmp).resolve()
        manifest = verify_archive(bundle,base/'initial')
        check(manifest.get('target')=='portable','Expected a portable artifact')
        root = base/'移动后 installed grea'
        (base/'initial/grea').rename(root)
        skill_layout = root/'plugin/skills/grea/assets/skill-layout.json'
        installed_skills = sorted(p.parent.name for p in (root/'plugin/skills').glob('*/SKILL.md'))
        check(installed_skills==sorted(json.loads(skill_layout.read_text(encoding='utf-8'))['canonical_skills']),'Stale Skill entries')
        work = base/'work'
        work.mkdir()
        home = base/'home'
        env = dict(home_writes.isolated(os.environ, home), GREA_TOOLS_HOME=str(base/'user tools'))
        unpacked = home_writes.unpacked_programs(env)
        bundled = manifest.get('runtime') == 'bundled'
        if bundled:
            deny_runtime_checkout(env)
        before = inventory(root)
        setup_env = dict(env)
        command,_ = client_command(root,'codex')
        first = launcher_output([*command[:-1], 'session'], env=env, cwd=work, timeout=300)
        check_session(json.loads(first), manifest, root)
        if manifest['source_kind'] == 'commit':
            env.pop('GREA_RUNTIME_SOURCE', None)
        env.update(GREA_OFFLINE='1',UV_OFFLINE='1')
        tools = sorted(x['name'] for x in json.loads((root/'schemas/operations.json').read_text(encoding='utf-8'))['operations'])
        results = {}
        for client in ('codex', 'claude'):
            command, _ = client_command(root, client)
            rpc = Rpc(command, work, env)
            try:
                initialized = rpc.request('initialize', {'protocolVersion':'2025-03-26','capabilities':{},
                                                       'clientInfo':{'name':'grea-plugin-acceptance','version':'1'}})
                rpc.send({'jsonrpc':'2.0','method':'notifications/initialized'})
                listing = rpc.request('tools/list')
                check(sorted(x['name'] for x in listing['tools']) == tools, 'CLI/MCP catalog mismatch')
                waits = plugin_conversions.client_waits_longer(root, listing['tools'])
                def call(name, arguments):
                    response = rpc.request('tools/call', {'name':name,'arguments':arguments})
                    return response, response['structuredContent']
                response, session = call('session', {})
                check_session(session, manifest, root)
                _, plan = call('plan_workflow', {'mode':'recover','source_engine':'cocos'})
                check(plan['status'] == 'ok', 'Bundled workflow references failed')
                check(all(Path(s['reference']).is_file() and any(os.path.samefile(root,parent) for parent in Path(s['reference']).parents if parent.is_dir()) for s in plan['result']['steps']), 'Missing workflow resource: '+json.dumps(plan['result']['steps'],ensure_ascii=True))
                skill_routes = {}
                if skill_layout.is_file():
                    for intent, skill in [('recover','grea-recover'),('research','grea-analyze'),
                                          ('reskin','grea-develop'),('deliver','grea-release'),('maintain','grea')]:
                        _, routed = call('plan_workflow', {'mode':intent})
                        data = routed['result']
                        check(routed['status']=='ok' and data['primary_skill']==skill and not data['executed'],
                              'Relocated Skill workflow route failed: '+intent)
                        check((root/'plugin/skills'/data['entrypoint']).is_file(), 'Missing installed Skill entrypoint')
                        skill_routes[intent] = skill
                source = work/(client+' source'); source.mkdir()
                (source/'sample.txt').write_text('portable core', encoding='utf-8')
                output = work/(client+' copied')
                _, copied = call('run_tool', {'tool_id':'static_asset_copy', 'arguments':['--source',str(source),'--output',str(output),'--map','sample.txt=renamed.txt'], 'run_dir':str(work/(client+' copy receipt'))})
                check(copied['status'] == 'ok' and (output/'renamed.txt').read_text(encoding='utf-8') == 'portable core', 'Bundled tool subprocess failed: '+json.dumps(copied,ensure_ascii=True))
                _, legacy = call('run_tool', {'tool_id':'validate_unity_project','arguments':['--help'], 'run_dir':str(work/(client+' legacy receipt'))})
                check(legacy['status'] == 'ok', 'Legacy launch.py did not use bundled Python')
                compiled = work/(client+' compiled.json')
                compiled.write_text(json.dumps([1,[],[],[['cc.Node',['_name'],2]],[[0,0,2]],[[0,'portable']],[],[],[],[],[]]), encoding='utf-8')
                decoded = work/(client+' decoded')
                _, cocos = call('run_tool', {'tool_id':'cocos_assets','arguments':['--input',str(compiled),'--output',str(decoded)],'run_dir':str(work/(client+' cocos receipt'))})
                check(cocos['status']=='ok' and json.loads((decoded/'decoded.json').read_text(encoding='utf-8'))['instances'][0]['_name']=='portable','Bundled Cocos reader depends on host/source')
                project = work/(client+' synthetic project'); (project/'Assets').mkdir(parents=True)
                (project/'Assets/Entry.unity').write_text('%YAML 1.1\n', encoding='utf-8')
                (project/'Assets/Save.cs').write_text('class Save { public string Json; }', encoding='utf-8')
                policy=work/(client+' exit policy.json'); policy.write_text('{"schema_version":1,"exits":[]}', encoding='utf-8')
                native_report=work/(client+' native report.json')
                _, native=call('run_tool',{'tool_id':'unity_native_exit','arguments':['--project',str(project),'--root','Entry.unity','--policy',str(policy),'--output',str(native_report)],'run_dir':str(work/(client+' native receipt'))})
                check(native['status']=='partial' and not json.loads(native_report.read_text(encoding='utf-8'))['native_exit_passed'],'Static native exit must stay pending under bundled Python')
                config_schema=work/(client+' config schema.json'); config_rows=work/(client+' config rows.json'); config_out=work/(client+' config candidate')
                config_schema.write_text(json.dumps(dict(schema_version=1,namespace='Own.Portable',name='Hint',key='Id',fields=[dict(name='Id',type='int'),dict(name='Text',type='string',nullable=True)])), encoding='utf-8')
                config_rows.write_text('[{"Id":1,"Text":null},{"Id":2,"Text":""}]', encoding='utf-8')
                _, config=call('run_tool',dict(tool_id='unity_config_candidate',arguments=['--schema',str(config_schema),'--input',str(config_rows),'--output',str(config_out)],run_dir=str(work/(client+' config receipt'))))
                check(config['status']=='ok' and (config_out/'HintTable.cs').is_file() and json.loads((config_out/'source-rows.json').read_text(encoding='utf-8'))[0]['Text'] is None,'Bundled typed config failed')
                recipe=work/(client+' native recipe.json'); native_out=work/(client+' native candidate')
                recipe.write_text(json.dumps(dict(schema_version=1,sprites=[],targets=[dict(path='Widget',scale=[2,3,1])],clips=[dict(name='Move',duration=1,loop=True,curves=[dict(target='Widget',property='m_LocalPosition.x',keys=[[0,0],[1,4]])],events=[])])), encoding='utf-8')
                _, authored=call('run_tool',dict(tool_id='unity_native_assets',arguments=['prepare','--recipe',str(recipe),'--output',str(native_out)],run_dir=str(work/(client+' authoring receipt'))))
                check(authored['status']=='ok' and json.loads((native_out/'native-request.json').read_text(encoding='utf-8'))['targets'][0]['scale']==[2,3,1],'Bundled finite authoring failed')
                manifest_file=work/(client+' evidence.json')
                payload=source/'sample.txt'
                manifest_file.write_text(json.dumps(dict(schema_version=1,scope='owned fixture',entries=[dict(id='sample',layer='source',path='sample.txt',bytes=payload.stat().st_size,sha256=sha256(payload))])), encoding='utf-8')
                evidence_report=work/(client+' evidence-report.json')
                _, verified=call('run_tool',dict(tool_id='evidence_manifest',arguments=['--root',str(source),'--manifest',str(manifest_file),'--adapter','flat-v1','--output',str(evidence_report)],run_dir=str(work/(client+' manifest receipt'))))
                check(verified['status']=='ok' and json.loads(evidence_report.read_text(encoding='utf-8'))['current_closure']=='verified','Bundled manifest verification failed')
                config_dir=work/(client+' typed export');config_dir.mkdir()
                (config_dir/'rows.json').write_text('[{"Id":1,"Rate":0.123456789012345}]', encoding='utf-8')
                contract=config_dir/'contract.json'
                contract.write_text(json.dumps(dict(schema_version=1,codec='typed-json-v1',tables=[dict(name='A',path='rows.json',authoring='json',key='Id',fields=[dict(name='Id',type='int'),dict(name='Rate',type='double')])],references=[])), encoding='utf-8')
                _, preflight=call('run_tool',dict(tool_id='config_preflight',arguments=['--contract',str(contract),'--output',str(work/(client+' preflight.json'))],run_dir=str(work/(client+' preflight receipt'))))
                check(preflight['status']=='ok','Bundled typed preflight failed')
                observation=work/(client+' observation.json')
                observation.write_text(json.dumps(dict(schema_version=1,candidate_sha256='a'*64,run_instance='own-fixture',frames=[dict(frame=i,phase=phase,nodes=[dict(id='label',active=True,text_length=3,mesh_vertices=12)]) for i,phase in enumerate(['cold_open','closed','reopen'])])), encoding='utf-8')
                _, presentation=call('run_tool',dict(tool_id='presentation_audit',arguments=['--input',str(observation),'--output',str(work/(client+' observation-report.json'))],run_dir=str(work/(client+' observation receipt'))))
                check(presentation['status']=='ok','Bundled observation analysis failed')
                perf=work/(client+' perf.json')
                perf.write_text(json.dumps(dict(schema_version=1,candidate_sha256='b'*64,identity=dict(workload_sha256='a'*64,device='fixture',platform='mac',viewport=[540,900],quality='fixed',seed=1,input_sha256='c'*64,measurement='frame-ms-v1'),samples=[dict(frame=i,phase='steady',focused=True,valid=True,frame_ms=16) for i in range(3)],counters={})), encoding='utf-8')
                _, performance=call('run_tool',dict(tool_id='performance_compare',arguments=['--before',str(perf),'--after',str(perf),'--output',str(work/(client+' performance'))],run_dir=str(work/(client+' performance receipt'))))
                check(performance['status']=='ok','Bundled performance analysis failed')
                case_project=work/(client+' revision case');case_project.mkdir()
                case_source=case_project/'source.bin';case_source.write_bytes(b'owned source')
                candidate=case_project/'candidate.txt';candidate.write_text('revision one', encoding='utf-8')
                _, initialized_case=call('init_case',dict(project_dir=str(case_project),source=str(case_source),mode='fix',source_engine='unity'))
                check(initialized_case['status']=='ok','Bundled case creation failed: '+json.dumps(initialized_case,ensure_ascii=True))
                revision_args=dict(case_dir=str(case_project),candidate_root=str(case_project),candidate_files=['candidate.txt'],platform='editor',qa_profile='owned-fixture')
                _, first_revision=call('start_case_revision',revision_args)
                check(first_revision['status']=='ok','Bundled revision creation failed: '+json.dumps(first_revision,ensure_ascii=True))
                _, case_status=call('case_status',dict(case_dir=str(case_project)))
                check(case_status['status']=='partial' and case_status['result']['candidate_integrity']=='matched'
                      and case_status['result']['declared_acceptance']=='incomplete',
                      'Bundled candidate readback must preserve the unverified state: '+json.dumps(case_status))
                candidate.write_text('revision two', encoding='utf-8')
                _, stale=call('case_status',dict(case_dir=str(case_project)))
                check(stale['error']['code']=='STALE_CANDIDATE','Changed candidate retained its acceptance identity')
                _, second_revision=call('start_case_revision',revision_args)
                check(second_revision['status']=='ok','Bundled second revision failed')
                _, case_status=call('case_status',dict(case_dir=str(case_project)))
                check(case_status.get('result') is not None, 'Second revision status failed: '+json.dumps(case_status,ensure_ascii=True))
                check(case_status['result']['revision_count']==2 and case_status['result']['declared_acceptance']=='incomplete','Revision history or unverified state was lost')
                response, missing = call('describe_tool', {'tool_id':'not_registered'})
                check(response['isError'] and missing['error']['code'] == 'UNKNOWN_TOOL', 'Structured error contract changed')
                _, provider = call('describe_tool', {'tool_id':'assetripper'})
                check(provider['result']['availability']['state'] == 'unavailable', 'External provider unexpectedly leaked from host')
                results[client] = {'status':'pass', 'scope':'manifest launch configuration with independent stdio client; native host loading tested separately',
                                   'installed_skills':installed_skills, 'skill_routes':skill_routes,
                                   'protocolVersion':initialized['protocolVersion'], 'tools':tools,
                                   'checks':['initialize','catalog_parity','session','bundled_workflow','core_subprocess',
                                             'evidence_manifest','config_preflight','presentation_audit','performance_compare','case_revision_invalidation','legacy_launch','cocos_core_subprocess','native_exit_core_subprocess','typed_config_core_subprocess','native_authoring_core_subprocess','structured_failure','external_provider_missing']}
            finally: rpc.close()
        providers, conversions, unregistered = {}, {}, None
        if install_providers:
            # After confirming empty-cache discovery, run the shipped installer and probe the same tools offline.
            command, _ = client_command(root, 'codex')
            installed = launcher_output([*command[:-1], 'install'], cwd=work, env=setup_env, timeout=1200)
            ids = json.loads((root/'providers.lock.json').read_text(encoding='utf-8'))['install_defaults']
            check([row['tool_id'] for row in json.loads(installed)] == ids, 'Default provider installation incomplete')
            request = json.dumps(dict(probe=True, tool_ids=ids))
            probe = subprocess.run([*command[:-1], 'doctor', request], cwd=work, env=env, stdout=subprocess.PIPE, timeout=240)
            rows = json.loads(probe.stdout)['result']['checks']
            providers = {row['tool_id']: row['state'] for row in rows}
            failures = [(row['tool_id'], row.get('output'), row.get('reason')) for row in rows if row['state'] != 'probe_passed']
            check(probe.returncode == 0 and providers == dict.fromkeys(ids, 'probe_passed'), 'Offline provider probes failed: '+str(failures))
            rpc = Rpc(command, work, env)
            try:
                rpc.request('initialize', {'protocolVersion':'2025-03-26','capabilities':{},
                                           'clientInfo':{'name':'grea-plugin-conversions','version':'1'}})
                rpc.send({'jsonrpc':'2.0','method':'notifications/initialized'})
                def call(name, arguments, timeout):
                    return rpc.request('tools/call', {'name':name,'arguments':arguments}, timeout)['structuredContent']
                folder = work/'转换 conversions'; folder.mkdir()
                conversions = plugin_conversions.verify(root, Path(env['GREA_TOOLS_HOME']), folder, command[:-1], env, call)
            finally: rpc.close()
        # After everything above: installation, both clients, provider probes and conversions.
        home_files = home_writes.verify(home, unpacked=home_writes.unpacked_programs(env)-unpacked)
        if install_providers:
            unregistered = detects_home_writes(root, home, base, command[:-1], work, env)
        check(inventory(root)==before,'Installed plugin changed during use')
        if bundled:
            check(not (Path(env['GREA_TOOLS_HOME'])/'sources').exists(), 'Bundled plugin created a source checkout')
        return dict(status='pass',target='portable',host=platform.system(),architecture=platform.machine(),
                    version=manifest['version'],source_kind=manifest['source_kind'],source_tree_sha256=manifest['source_tree_sha256'],
                    archive_sha256=sha256(bundle),clients=results,tool_timeouts=waits,provider_probes=providers,conversions=conversions,
                    home_writes=dict(registered_files=home_files,unregistered_write_failure=unregistered),isolation=dict(moved_unicode_space_path=True,
                    independent_tools_home=True,cold_start_without_checkout=bundled,offline_after_setup=True,installation_unchanged=True))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--install-providers', action='store_true', help='Install the default providers, probe them offline and run real conversions with them')
    args = parser.parse_args()
    try:
        result=acceptance(args.bundle, args.install_providers)
    except Exception as error:
        try:target=native_target()
        except ValueError:target=None
        result={'status':'fail','target':target,
                'archive_sha256':sha256(args.bundle) if args.bundle.is_file() else None,
                'error':{'type':type(error).__name__,'message':str(error),'traceback':traceback.format_exc()}}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_bytes(encoded(result))
    print(json.dumps({'status':result['status'],'target':result['target'],
                      'clients':list(result.get('clients',{})), 'error':result.get('error')},ensure_ascii=True))
    raise SystemExit(0 if result['status']=='pass' else 1)
