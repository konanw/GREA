"""CLI and MCP return the same read-only workflow plan from the same checkout."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


class WorkflowTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_audit_routes_match_in_stdio_and_cli(self):
        root = Path(__file__).resolve().parents[2]
        env = dict(os.environ, GREA_HOME=str(root), PYTHONPATH=str(root / 'src'), PYTHONDONTWRITEBYTECODE='1')
        cli = [sys.executable, '-m', 'grea.cli']
        server = StdioServerParameters(command=cli[0], args=[*cli[1:], 'mcp'], cwd=root, env=env)
        cases = (
            {'mode': 'recover', 'source_engine': 'cocos', 'source_format': 'wxapkg', 'target_engine': 'cocos'},
            {'mode': 'refactor', 'target_platform': 'Windows'},
            {'mode': 'deliver', 'target_engine': 'none', 'backend': 'go'},
            {'mode': 'deliver', 'target_engine': 'unity', 'backend': 'go'},
            {'mode': 'evidence', 'source_format': 'xapk', 'legacy_steps': True},
        )
        async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
            init = await client.initialize()
            self.assertIn('existing compatibility and historical replay', init.instructions)
            self.assertIn('Cocos source inputs remain eligible for recovery', init.instructions)
            for request in cases:
                with self.subTest(request=request):
                    flags = []
                    for key, value in request.items():
                        flags.append(f'--{key.replace("_", "-")}')
                        if value is not True:
                            flags.append(value)
                    process = subprocess.run([*cli, 'workflow', 'plan-workflow', *flags], cwd=root, env=env,
                                             capture_output=True, check=True, timeout=30)
                    cli_result = json.loads(process.stdout)['result']['result']
                    schema_request = subprocess.run([*cli, '--request', '-', 'workflow', 'plan-workflow'],
                                                    cwd=root, env=env, input=json.dumps(request), text=True,
                                                    capture_output=True, check=True, timeout=30)
                    self.assertEqual(json.loads(schema_request.stdout)['result']['result'], cli_result)
                    mcp_result = await client.call_tool('plan_workflow', request)
                    self.assertFalse(mcp_result.is_error)
                    self.assertEqual(mcp_result.structured_content['result'], cli_result)
                    self.assertEqual(cli_result['stepsVersion'], 2)
                    if request.get('legacy_steps'):
                        legacy = subprocess.run([*cli, 'plan-workflow', json.dumps(request)], cwd=root, env=env,
                                                capture_output=True, check=True, timeout=30)
                        self.assertEqual(json.loads(legacy.stdout)['result'], cli_result)
                        self.assertEqual(cli_result['steps'][0]['id'], 'source_extraction')
                        self.assertFalse(cli_result['steps'][0]['ready'])
