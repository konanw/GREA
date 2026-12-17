"""The adapter uses an explicitly opted-in owned channel; loopback tests are not Unity input evidence."""
import json
import os
import unittest
from pathlib import Path

from grea.development import qa_virtual_pointer as vp
from grea.development.legacy_ui_text import build_legacy_ui_text_request, validate_legacy_ui_text_request
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import encoded, sha, write_json
from .test_qa_virtual_pointer import MockPointerServer, VirtualPointerTests


@unittest.skipIf(os.name == 'nt', 'Virtual pointer channels are macOS only: they need POSIX private files')
class LegacyUiTextTransportTests(unittest.TestCase):
    def setUp(self):
        self.fixture = VirtualPointerTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def run_text(self, enabled, complete_receipt=True, *, inner_status='processed',
                 processed_event_count=4, include_pointer=False, expect_failure=False):
        f = self.fixture
        def respond(request, _):
            if request['operation'] == 'hello':
                return f.receipt(request, 'verified')
            if request['operation'] == 'click':
                return f.receipt(request, 'consumed')
            if complete_receipt:
                payload = request['uiText']
                validated = validate_legacy_ui_text_request(payload, payload['expectedEntityId'])
                inner = dict(schemaVersion=1, contract='grea-development-legacy-ui-text-receipt/1',
                             backend='unity-ugui-key-event/1', status=inner_status,
                             errorCode='' if inner_status == 'processed' else 'FIELD_NOT_FOCUSED',
                             processedEventCount=processed_event_count, requestTextSha256=validated.request_text_sha256,
                             fieldEntityId=validated.expected_entity_id)
                return f.receipt(request, inputBackend='unity-ugui-key-event/1', uiTextReceipt=inner,
                                 targetRoute='UnityEngine.UI.InputField.ProcessEvent')
            return f.receipt(request)
        with MockPointerServer(respond) as server:
            prepared, public, config, owner = f.fixture(server.port, legacy_ui_text=enabled)
            self.assertEqual(config['contract'], vp.TEXT_CONFIG_CONTRACT if enabled else vp.CONFIG_CONTRACT)
            a, b, c = f.patches(owner)
            with a, b, c:
                bound = vp.bind(f.ids['project'], f.ids['build'], f.ids['profile'], f.ids['owner'], f.ids['run'],
                                prepared['channel'], prepared['channelSha256'], f.root / 'text-bound')
                commands = []
                if include_pointer:
                    commands.append(dict(operation='click', x=10, y=10))
                commands.append(dict(operation='legacy-ui-text', uiText=build_legacy_ui_text_request("000000010000002a",
                                 [dict(operation='text', text='反馈测试')])))
                doc = dict(schemaVersion=1, contract=vp.INPUT_CONTRACT, backend=vp.BACKEND,
                           **{key:f.discovery[key] for key in ('instanceId','deviceId','coordinateSpace','screenWidth','screenHeight')},
                           commands=commands)
                spec = f.root / 'text-spec.json';write_json(spec, doc)
                should_fail = not enabled or not complete_receipt or expect_failure
                try:
                    result = vp.input_event(bound['session'], bound['sessionSha256'], spec, sha(encoded(doc)), f.root / 'text-out')
                except DevelopmentError:
                    if not should_fail:
                        raise
                    envelope = json.loads(Path(bound['session']).read_text())
                    state = vp._read_private(envelope['statePath'])
                    self.assertEqual(state['blockedUnknown'], enabled)
                    self.assertEqual(len(server.requests), 2 if enabled else 1)
                    return None
                if should_fail:
                    self.fail('Transport accepted an invalid or incomplete uGUI text receipt')
                self.assertEqual(result['status'], 'consumed')
                artifact = json.loads(Path(result['receipt']).read_text())
                self.assertNotIn('反馈测试', Path(result['receipt']).read_text())
                return result, artifact
        return None

    def test_default_pointer_contract_does_not_dispatch_text(self):
        self.run_text(False)

    def test_explicit_text_opt_in_has_its_own_backend_receipt(self):
        self.run_text(True)

    def test_missing_adapter_proof_blocks_further_input(self):
        self.run_text(True, complete_receipt=False)

    def test_outer_consumed_rejects_blocked_inner_receipt_and_marks_channel_unknown(self):
        self.run_text(True, inner_status='blocked', processed_event_count=0, expect_failure=True)

    def test_outer_consumed_rejects_short_inner_event_count_and_marks_channel_unknown(self):
        # Four BMP characters were requested; three ProcessEvent calls cannot justify outer consumed.
        self.run_text(True, processed_event_count=3, expect_failure=True)

    def test_mixed_pointer_and_text_commands_report_both_explicit_adapters(self):
        result, artifact = self.run_text(True, include_pointer=True)
        self.assertEqual(result['inputMode'], 'multiple-explicit-adapters')
        self.assertEqual(result['backend'], 'multiple-explicit-adapters')
        self.assertEqual(artifact['inputBackends'], sorted([vp.BACKEND, 'unity-ugui-key-event/1']))
        self.assertNotEqual(result['inputMode'], 'virtual-pointer')

    def test_config_version_two_cannot_silently_disable_opt_in(self):
        f=self.fixture
        with MockPointerServer(lambda r,n:f.receipt(r,'verified')) as server:
            _,_,config,_=f.fixture(server.port,legacy_ui_text=True)
            config['legacyUiText']=False
            with self.assertRaises(DevelopmentError):vp._config_shape(config)
