"""The installed-plugin checks reject a plugin that is too weak. `verify_plugin.py` runs them against a real one."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import plugin_conversions as conversions


@pytest.mark.parametrize('declared', [{'tool_timeout_sec': 3600}, {}])
def test_a_client_that_gives_up_too_early_is_rejected(tmp_path, declared):
    manifest = tmp_path / '.mcp.json'
    tools = [dict(name='run_tool', inputSchema=dict(properties=dict(timeout_seconds=dict(maximum=3600))))]
    manifest.write_text(json.dumps(dict(mcpServers=dict(grea=dict(tool_timeout_sec=3601)))), encoding='utf-8')
    assert conversions.client_waits_longer(tmp_path, tools) == dict(client_wait_seconds=3601, run_tool_limit_seconds=3600)
    manifest.write_text(json.dumps(dict(mcpServers=dict(grea=declared))), encoding='utf-8')
    with pytest.raises(ValueError, match='run_tool allows 3600'):
        conversions.client_waits_longer(tmp_path, tools)


def test_a_damaged_plugin_must_fail_for_the_expected_reason(tmp_path):
    def broken():
        raise ValueError('the disk is full')
    with pytest.raises(ValueError, match='pass on a damaged plugin'):
        conversions._must_fail(lambda: None, 'DEPENDENCY_MISSING')
    with pytest.raises(ValueError, match='another reason.*disk is full'):
        conversions._must_fail(broken, 'DEPENDENCY_MISSING')
    assert conversions._must_fail(broken, 'disk') == 'the disk is full'


@pytest.mark.parametrize('file,function', [
    ('features/unitypy_commands.py', '_runs_here()'), ('recovery/unity/unity_bundle_provider.py', 'in_process(python)')])
def test_the_damage_fits_the_current_source_and_is_undone(tmp_path, file, function):
    original = (Path(__file__).resolve().parents[2] / 'src/grea' / file).read_bytes()
    copy = tmp_path / 'copy.py'
    copy.write_bytes(original)
    with conversions.in_own_environment(copy, function):
        assert copy.read_bytes() != original
        compile(copy.read_bytes(), 'copy.py', 'exec')
    assert copy.read_bytes() == original


def test_a_failed_command_is_explained_by_its_own_diagnostics():
    receipt = dict(command='asset extract-unity-text', status='error', diagnostics='',
                   result=dict(diagnostics=[dict(message="No module named 'UnityPy'")], producer=dict(name='grea')))
    with pytest.raises(ValueError, match="extract-unity-text failed: .*No module named 'UnityPy'") as caught:
        conversions._finished(receipt)
    assert 'producer' not in str(caught.value)


def test_an_unfinished_conversion_names_the_stage_that_stopped(tmp_path):
    (tmp_path / 'conversion-result.json').write_text(json.dumps(dict(diagnostics=[dict(
        code='UNITY_PROVIDER_EXPORT_FAILED', details=dict(stage='startup'))])), encoding='utf-8')
    with pytest.raises(ValueError, match='Unity conversion did not complete.*PROVIDER_EXPORT_FAILED.*startup'):
        conversions._completed(dict(completed=False), tmp_path, 'Unity')
