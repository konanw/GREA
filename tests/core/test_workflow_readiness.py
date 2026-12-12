"""Fixed A6 audit requests from metrics.json:4202-4681 and routing regressions."""

import unittest

from grea.application import dispatch
from grea.contracts import CONTRACTS


AUDIT_REQUESTS = (
    {'mode': 'recover'},
    {'mode': 'port'},
    {'mode': 'fix'},
    {'mode': 'reskin'},
    {'mode': 'evolve'},
    {'mode': 'refactor'},
    {'mode': 'performance'},
    {'mode': 'deliver'},
    {'mode': 'maintain'},
    {'mode': 'assess'},
    {'mode': 'evidence'},
    {'mode': 'research'},
    {'mode': 'feature'},
    {'mode': 'tuning'},
    {'mode': 'prototype'},
    {'mode': 'operate'},
    {'mode': 'recover', 'source_engine': 'cocos', 'source_format': 'wxapkg', 'target_engine': 'unity'},
    {'mode': 'recover', 'source_engine': 'unity', 'source_format': 'apk', 'target_engine': 'unity'},
    {'mode': 'recover', 'source_engine': 'unity', 'source_format': 'il2cpp', 'target_engine': 'unity'},
    {'mode': 'evidence', 'source_engine': 'cocos', 'source_format': 'wxapkg', 'target_engine': 'none'},
    {'mode': 'deliver', 'target_engine': 'none', 'backend': 'go'},
    {'mode': 'recover', 'source_engine': 'unknown', 'target_engine': 'unity'},
)

class WorkflowReadinessTests(unittest.TestCase):
    def plan(self, **request):
        receipt = dispatch('plan_workflow', request)
        self.assertEqual(receipt['status'], 'ok', receipt)
        return receipt['result']

    def assert_catalog_action(self, command):
        product, module, action = command.split()
        self.assertEqual(product, 'grea')
        response = dispatch('command_catalog', {'module': module, 'action': action})
        self.assertEqual(response['status'], 'ok', response)

    def test_all_22_audit_requests(self):
        self.assertEqual(len(AUDIT_REQUESTS), 22)
        read_only = {
            'grea research inspect-target', 'grea system doctor', 'grea project inspect',
            'grea code inspect', 'grea server inspect', 'grea build payload-verify',
            'grea server verify-local-run', 'grea workflow plan-workflow',
            'grea project unity-inspect-move',
        }
        described = {}
        for request in AUDIT_REQUESTS:
            with self.subTest(request=request):
                result = self.plan(**request)
                self.assertEqual(result['mode'], request['mode'])
                self.assertEqual(result['stepsVersion'], 2)
                self.assertTrue(result['primary_skill'].startswith('grea'))
                self.assertFalse(result['executed'])
                rows = result['steps'] + result.get('refactor_workflow', {}).get('stages', [])
                rows += [row['preparation'] for row in rows if 'preparation' in row]
                rows += [followup for row in rows for followup in row.get('followups', [])]
                ids = [step['id'] for step in rows + result.get('reskin_sequence', [])]
                self.assertEqual(len(set(ids)), len(ids))
                for step_id in ids:
                    self.assertRegex(step_id, r'^[a-z][a-z0-9_]*$')
                for step in rows:
                    self.assertFalse(step['executed'], step)
                    commands = [step['command']] if step.get('command') else step.get('commands', [])
                    conditional = step.get('commands_when_ready', [])
                    for command in (*commands, *conditional):
                        self.assert_catalog_action(command)
                    for tool_id in (*step.get('tool_ids', []), *step.get('dependency_tool_ids', [])):
                        if tool_id not in described:
                            described[tool_id] = dispatch('describe_tool', {'tool_id': tool_id})
                        self.assertEqual(described[tool_id]['status'], 'ok', described[tool_id])
                        support = described[tool_id]['result']['tool'].get('host_support', {})
                        if step.get('host_platform') and support.get('systems'):
                            self.assertIn(step['host_platform'], support['systems'])
                    for name in step.get('grea_operations', []):
                        self.assertIn(name, CONTRACTS)
                    self.assertIsInstance(step['preconditions'], list)
                    self.assertTrue(step['expected_evidence'], step)
                    self.assertEqual(step['ready'], not step['missing_materials'], step)
                    if conditional:
                        self.assertFalse(step['ready'], step)
                    if not step['ready']:
                        self.assertTrue(set(commands) <= read_only, step)
                    if 'grea qa player-run' in (*commands, *conditional):
                        self.assertEqual(step.get('host_platform'), 'Darwin', step)
                        self.assertFalse(step['ready'], step)

    def test_step_ids_survive_inserted_preflight_and_platform_specific_entries(self):
        base = self.plan(mode='recover', source_engine='unity')
        package = self.plan(mode='recover', source_engine='unity', source_format='apk')
        self.assertEqual(
            [s['id'] for s in package['steps'] if s['id'] not in ('source_dependencies', 'source_extraction')],
            [s['id'] for s in base['steps']],
        )
        for platform in ('macOS', 'Windows'):
            with self.subTest(platform=platform):
                result = self.plan(mode='deliver', target_platform=platform)
                steps = {s['kind']: s for s in result['steps']}
                self.assertEqual(steps['run']['id'], 'player_run')
                self.assertEqual(steps['materialize']['preparation']['id'], 'payload_plan')

    def test_legacy_evidence_order_only_moves_blocked_extraction(self):
        cases = (('xapk', 'unpack_xapk'), ('apk', 'unpack_xapk'), ('wxapkg', 'wxapkg-unpack'))
        for target in ('unity', 'cocos', 'none'):
            for source_format, tool in cases:
                with self.subTest(target=target, source_format=source_format):
                    request = dict(mode='evidence', target_engine=target, backend='go', source_format=source_format)
                    current = self.plan(**request)
                    legacy = self.plan(**request, legacy_steps=True)
                    self.assertEqual(self.plan(**request, legacy_steps=False), current)
                    self.assertEqual(current['steps'][0]['id'], 'source_inventory')
                    self.assertEqual(legacy['steps'][0]['id'], 'source_extraction')
                    first = legacy['steps'][0]
                    self.assertIn(tool, first['tool_ids'])
                    self.assertFalse(first['ready'])
                    self.assertNotIn('command', first)
                    self.assertIn('dependency_inventory', first['missing_materials'])
                    self.assertTrue(first['expected_evidence'])
                    remaining = [s for s in current['steps'] if s['id'] != first['id']]
                    self.assertEqual(legacy, dict(current, steps=[first, *remaining]))
        for request in ({'mode': 'evidence'}, {'mode': 'recover', 'source_format': 'xapk'}):
            self.assertEqual(self.plan(**request, legacy_steps=True), self.plan(**request))

    def test_unknown_source_starts_with_inventory_without_a_conversion_action(self):
        for mode in ('recover', 'port'):
            with self.subTest(mode=mode):
                result = self.plan(mode=mode, source_engine='unknown')
                self.assertEqual(result['next_decision'], 'identify_source_engine')
                self.assertEqual(result['steps'][0]['command'], 'grea research inspect-target')
                for step in result['steps']:
                    self.assertNotIn('grea source convert', step.get('commands_when_ready', []))

    def test_package_preflight_precedes_extraction_and_conversion(self):
        cases = (('unity', 'apk', 'unpack_xapk', 'unpack-xapk'),
                 ('unity', 'xapk', 'unpack_xapk', 'unpack-xapk'),
                 ('cocos', 'wxapkg', 'wxapkg-unpack', 'unpack-wxapkg'))
        for engine, source_format, tool, action in cases:
            with self.subTest(source_format=source_format):
                result = self.plan(mode='recover', source_engine=engine, source_format=source_format)
                inventory, dependencies, extraction, *_ = result['steps']
                self.assertEqual(inventory['command'], 'grea research inspect-target')
                self.assertEqual(dependencies['command'], 'grea system doctor')
                self.assertIn(tool, extraction['tool_ids'])
                self.assertEqual(extraction['commands_when_ready'], [f'grea source {action}'])
                self.assertTrue({'source_scope', 'dependency_inventory'} <= set(extraction['preconditions']))
                self.assertFalse(extraction['ready'])
                exports = [s for s in result['steps'] if 'grea source convert' in s.get('commands_when_ready', [])]
                self.assertEqual(len(exports), 1)
                self.assertTrue(result['steps'].index(exports[0]) > result['steps'].index(extraction))
                self.assertFalse(exports[0]['ready'])

    def test_il2cpp_preserves_specialist_tools_in_technical_evidence_step(self):
        for mode in ('recover', 'port'):
            with self.subTest(mode=mode):
                result = self.plan(mode=mode, source_engine='unity', source_format='il2cpp')
                tools = {'cpp2il', 'il2cppdumper', 'ghidra'}
                step = next(s for s in result['steps'] if tools <= set(s['tool_ids']))
                self.assertEqual(step['phase'], 'source_evidence')
                self.assertIn('il2cpp_binary_and_metadata', step['missing_materials'])
                self.assertFalse(step.get('command'))
                self.assertFalse(step['ready'])

    def test_refactor_uses_target_platform_and_build_state(self):
        for platform in (None, 'Windows', 'windows-x64', 'Linux', 'macOS-arm64'):
            with self.subTest(platform=platform):
                target = {} if platform is None else {'target_platform': platform}
                result = self.plan(mode='refactor', source_engine='unity', **target)
                self.assertEqual(result['steps'][0]['command'], 'grea project inspect')
                self.assertIn('refactor_scope', result['steps'][1]['missing_materials'])
                smoke = result['refactor_workflow']['stages'][1]
                self.assertFalse(smoke['ready'])
                self.assertIn('target_build_identity', smoke['missing_materials'])
                self.assertEqual(smoke['run_status'], 'not_run')
                rows = result['steps'] + result['refactor_workflow']['stages']
                for step in rows:
                    self.assertNotEqual(step.get('command'), 'grea qa player-run')
                    self.assertNotIn('grea qa player-run', step.get('commands', []))
                conditional = [c for step in rows for c in step.get('commands_when_ready', [])]
                self.assertEqual('grea qa player-run' in conditional, platform == 'macOS-arm64')
                if platform and platform.lower().startswith('windows'):
                    self.assertEqual(smoke['section'], '跨平台构建与单文件交付')

    def test_deliver_routes_by_target_and_keeps_payload_verification_read_only(self):
        for target, backend in (('unity', 'none'), ('none', 'go')):
            with self.subTest(target=target, backend=backend):
                result = self.plan(mode='deliver', target_engine=target, backend=backend, target_platform='macOS')
                stages = {s['kind']: s for s in result['steps']}
                self.assertEqual(list(stages), ['build', 'run', 'materialize', 'verify', 'promote'])
                self.assertIn('target_build_identity', stages['build']['expected_evidence'])
                self.assertFalse(stages['promote']['ready'])
                if backend == 'go':
                    self.assertEqual(stages['run']['run_status'], 'not_run')
                    self.assertIn('grea server build-local', stages['build']['commands_when_ready'])
                    self.assertEqual(stages['verify']['command'], 'grea server verify-local-run')
                    self.assertFalse(any(t in ('qa', 'build') for s in stages.values() for t in s['tool_ids']))
                else:
                    self.assertEqual(stages['verify']['command'], 'grea build payload-verify')
                    materialize = stages['materialize']
                    self.assertIn('grea build payload-apply', materialize['commands_when_ready'])
                    self.assertIn('grea build payload-plan', materialize['preparation']['commands_when_ready'])
                    self.assertNotIn('reviewed_payload_plan_and_sha256', materialize['preparation']['preconditions'])
                    self.assertIn('grea qa player-run', stages['run']['commands_when_ready'])

    def test_cocos_compatibility_only_marks_explicit_cocos_target(self):
        legacy = self.plan(mode='recover', source_engine='cocos', target_engine='cocos')
        self.assertEqual(legacy['target_scope'], 'existing_cocos_targets_only')
        compatibility = next(s for s in legacy['steps'] if s.get('kind') == 'legacy_target_compatibility')
        self.assertEqual(compatibility['tool_ids'], ['cocos_project'])
        self.assertFalse(compatibility['ready'])
        self.assertEqual(dispatch('describe_tool', {'tool_id': 'cocos_project'})['status'], 'ok')
        unity = self.plan(mode='recover', source_engine='cocos', target_engine='unity')
        self.assertNotIn('target_scope', unity)

    def test_joint_delivery_includes_go_chain_and_requires_matching_release_pair(self):
        server_ids = ['server_build', 'server_run', 'server_materialize', 'server_verify']
        for platform in ('macOS', 'Windows', 'Linux', None):
            with self.subTest(platform=platform):
                request = {'mode': 'deliver'}
                if platform is not None:
                    request['target_platform'] = platform
                client = self.plan(**request, target_engine='unity')
                server = self.plan(**request, target_engine='none', backend='go')
                joint = self.plan(**request, target_engine='unity', backend='go')
                self.assertEqual(len({s['id'] for s in joint['steps']}), len(joint['steps']))
                self.assertEqual(len({s['kind'] for s in joint['steps']}), len(joint['steps']))
                self.assertEqual(joint['steps'][:-6], client['steps'][:-1])
                self.assertEqual([s['id'] for s in joint['steps'][-6:-2]], server_ids)
                for joint_step, standalone in zip(joint['steps'][-6:-2], server['steps'][:-1]):
                    self.assertEqual(joint_step, dict(standalone, kind=joint_step['id']))
                build, run, materialize, verify, pair, promote = joint['steps'][-6:]
                self.assertEqual(build['commands_when_ready'], ['grea server build-local'])
                self.assertEqual(run['run_status'], 'not_run')
                self.assertIn('project_server_run_entrypoint', run['missing_materials'])
                self.assertIn('request_trace', run['expected_evidence'])
                self.assertEqual(materialize['commands_when_ready'], ['grea server local-bundle'])
                self.assertEqual(verify['command'], 'grea server verify-local-run')
                self.assertEqual(pair['id'], 'verify_client_server_pair')
                self.assertTrue({'client_build_identity', 'server_build_identity',
                                 'client_server_protocol_and_config_versions'} <= set(pair['missing_materials']))
                self.assertIn('verified_client_server_pair', pair['expected_evidence'])
                self.assertIn('verified_client_server_pair', promote['missing_materials'])
                self.assertTrue(all(not s['ready'] and not s['executed'] for s in joint['steps']))
