"""Run real conversions of self-made packages with an installed plugin, then prove that the checks notice a broken one.

The plugin is reached only as a user reaches it: its launcher on the command line and its MCP server. Every check reads
the files that were written, because a successful conversion also reports `partial` and exit code 1."""
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import subprocess
import time
import wave

from plugin_bundle import check
import plugin_samples as samples

BUDGET = 600  # seconds for one command; a hosted Windows runner needs far less


def command_line(command, cwd, env):
    """run(module, action, *arguments) -> receipt, through the plugin's launcher."""
    def run(*arguments):
        process = subprocess.run([*command, *map(str, arguments)], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, encoding='utf-8', timeout=BUDGET)
        try:
            return json.loads(process.stdout)
        except ValueError:
            raise ValueError(f'{" ".join(arguments[:2])} gave no receipt, exit code {process.returncode}: '
                             + process.stderr[-2000:]) from None
    return run


def mcp(call, folder):
    """The same through the MCP tool `run_tool`. `call(name, arguments, timeout)` returns the structured content."""
    def run(module, action, *arguments):
        value = call('run_tool', dict(tool_id=module, arguments=[action, *map(str, arguments)], timeout_seconds=BUDGET,
                                      max_inline_bytes=1048576, run_dir=str(folder / f'{action} {time.monotonic_ns()}')), BUDGET + 60)
        receipt = (value['result'] or {}).get('parsed_stdout')
        check(isinstance(receipt, dict), f'run_tool {module} {action} gave no receipt: {json.dumps(value["error"])}')
        return receipt
    return run


def _read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _finished(receipt, accepted=('ok', 'partial')):
    """The result of a command that ran to its end; otherwise its own explanation becomes the failure."""
    result = receipt['result']
    reason = receipt.get('error') or receipt['diagnostics'] or (result or {}).get('diagnostics') or result
    check(receipt['status'] in accepted and result, f'{receipt["command"]} failed: {json.dumps(reason)[:2000]}')
    return result


def _completed(result, output, source):
    """The conversion's own diagnostics say which stage stopped; the summary on the command line leaves them out."""
    report = output / 'conversion-result.json'
    reasons = _read(report).get('diagnostics') if report.is_file() else result.get('diagnostics')
    check(result['completed'] is True, f'The {source} conversion did not complete: {json.dumps(reasons)[:3000]}')


def _only(folder, name):
    found = sorted(folder.rglob(name))
    check(len(found) == 1, f'Expected one {name} in the converted project, found {len(found)}')
    return found[0]


def _picture(path, size):
    from PIL import Image
    with Image.open(path) as image:
        colors = image.convert('RGBA').getcolors()
        check(image.format == 'PNG' and image.size == size and colors == [(size[0] * size[1], samples.COLOR)],
              f'{path.name} is not the decoded ASTC texture: {image.format} {image.size} {(colors or [])[:3]}')


def _tone(path):
    with wave.open(io.BytesIO(path.read_bytes())) as clip:
        check((clip.getnchannels(), clip.getframerate()) == (1, samples.RATE) and clip.readframes(clip.getnframes()) == samples.TONE,
              f'{path.name} does not hold the sound of the sample')


def convert_cocos(run, inputs, output):
    result = _finished(run('source', 'convert', '--source', inputs / 'cocos', '--target', 'unity6', '--output', output))
    _completed(result, output, 'Cocos')
    normalized = _read(output / 'Structured/normalize/manifest.json')
    unresolved = _read(output / 'conversion-result.json')['projects'][0]['coverage']['resourceCatalog']['unresolvedTextures']
    check(not (normalized['diagnostics'] or normalized['quarantinedAssets'] or unresolved),
          'The Cocos conversion reports problems with its textures: ' + json.dumps(normalized['diagnostics'])[:2000])
    _picture(_only(output / 'UnityProject/Assets', 'panel.png'), (64, 64))


def convert_unity(run, inputs, output):
    result = _finished(run('source', 'convert', '--source-family', 'unity', '--source', inputs / 'bundles/sample.bundle',
                           '--target', 'unity6', '--output', output))
    _completed(result, output, 'Unity')
    repairs = _read(output / 'conversion-result.json')['exportRepairs']
    check(repairs['status'] == 'applied', 'The repairs of the Unity conversion did not all run: ' + json.dumps(repairs))
    assets = output / 'UnityProject/Assets'
    prefab = _only(assets, '*.prefab').read_text(encoding='utf-8')
    check('m_Name: Sample\n' in prefab and 'm_LocalPosition: {x: 1, y: 2, z: 0}\n' in prefab, 'The Prefab lost its content')
    _picture(_only(assets, 'coin.png'), (8, 8))
    _tone(_only(assets, 'tone.wav'))
    check(_read(_only(assets, 'PriceTable.json')) == samples.TABLE, 'The converted table differs from the sample')


def check_conversion(run, inputs, output, project):
    result = _finished(run('asset', 'check-conversion', '--project', project, '--source-version', samples.UNITY_VERSION,
                           '--bundles', inputs / 'bundles', '--output', output))['data']
    check(not result['found'], 'asset check-conversion reports defects in a sound project: ' + ', '.join(result['found']))
    # Checks for content the sample does not have are skipped as no-content. Of those that lack an input, two need
    # packages that only Unity resolves; the third found no packed Sprite, so it did read the bundle (checked below).
    check(set(result['missingInput']) <= {'layoutLimits', 'tmpShaders', 'trimmedSprites'},
          'asset check-conversion lacked more inputs than expected: ' + ', '.join(result['missingInput']))
    unexplained = [name for name in result['notChecked']
                   if result['checks'][name].get('cause') not in ('no-content', 'needs-input')]
    check(not unexplained, 'asset check-conversion skipped checks without a cause: ' + ', '.join(unexplained))
    sprites = result['checks']['trimmedSprites']
    check(sprites.get('reason') == 'no packed Sprite in the 1 files of --bundles',
          'asset check-conversion did not read the source bundle: ' + json.dumps(sprites))


def _extract(run, inputs, output, action, report):
    manifest = inputs / 'pinned bundles.json'
    raw = (inputs / 'bundles/sample.bundle').read_bytes()
    manifest.write_text(json.dumps(dict(schemaVersion=1, files=[dict(
        path='bundles/sample.bundle', bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())])), encoding='utf-8')
    _finished(run('asset', action, '--manifest', manifest, '--expected-manifest',
                  hashlib.sha256(manifest.read_bytes()).hexdigest(), '--output', output))
    value = _read(output / report)
    check(value['status'] == 'extracted' and len(value['records']) == 1, f'asset {action} is incomplete: ' + json.dumps(value['failures']))
    return output / value['records'][0]['target']


def extract_audio(run, inputs, output):
    _tone(_extract(run, inputs, output, 'extract-unity-audio', 'audio-extraction.json'))


def extract_text(run, inputs, output):
    text = _extract(run, inputs, output, 'extract-unity-text', 'text-extraction.json').read_bytes()
    check(text == json.dumps(samples.TABLE).encode(), 'The extracted text differs from the sample')


def export_tables(run, inputs, output):
    _finished(run('config', 'export-config-tables', inputs / 'bundles/sample.bundle', output), ('ok',))
    check(_read(output / 'json/PriceTable.json') == samples.TABLE, 'The exported table differs from the sample')


def client_waits_longer(root, tools):
    """The Codex manifest must not cancel a call that `run_tool` still allows. The Claude manifest declares no limit."""
    limit = next(tool for tool in tools if tool['name'] == 'run_tool')['inputSchema']['properties']['timeout_seconds']['maximum']
    wait = _read(root / '.mcp.json')['mcpServers']['grea'].get('tool_timeout_sec', 0)
    check(wait > limit, f'Codex stops waiting for a tool after {wait or "its default number of"} seconds, but run_tool allows {limit}')
    return dict(client_wait_seconds=wait, run_tool_limit_seconds=limit)


@contextmanager
def without_decoder(tools_home):
    """Hide the ASTC decoder of the plugin's own environment."""
    package, = (tools_home / 'environments').rglob('site-packages/texture2ddecoder')
    hidden = package.rename(package.with_name('texture2ddecoder.hidden'))
    try:
        yield
    finally:
        hidden.rename(package)


@contextmanager
def replaced(file, text, replacement):
    """Change one place in a file of the installed plugin for a while."""
    original = file.read_bytes()
    check(original.count(text.encode()) == 1, f'{file.name} no longer contains {text.strip()}')
    file.write_bytes(original.replace(text.encode(), replacement.encode()))
    try:
        yield
    finally:
        file.write_bytes(original)


@contextmanager
def in_own_environment(file, function):
    """Make one function of the installed plugin claim that UnityPy is importable where the plugin itself runs."""
    head = f'def {function}:\n'
    with replaced(file, head, head + '    return True\n'):
        yield


def must_fail(operation, reason):
    """Message of the failure that a damaged plugin causes."""
    try:
        operation()
    except ValueError as error:
        check(reason in str(error), f'A damaged plugin failed for another reason than {reason}: {error}')
        return str(error)[:500]
    raise ValueError(f'The checks pass on a damaged plugin; expected a failure with {reason}')


def verify(root, tools_home, folder, command, env, call):
    """Report of every conversion check. `call` reaches the plugin's running MCP server; `command` is its launcher."""
    inputs, local, remote = folder / '样例 samples', command_line(command, folder, env), mcp(call, folder)
    (inputs / 'bundles').mkdir(parents=True)
    samples.cocos_package(inputs / 'cocos')
    samples.unity_bundle(inputs / 'bundles/sample.bundle')
    seconds, project = {}, folder / 'unity/UnityProject'
    for name, operation in (
            ('mcp_source_convert_cocos_astc', lambda: convert_cocos(remote, inputs, folder / 'cocos')),
            ('mcp_source_convert_unity_bundle', lambda: convert_unity(remote, inputs, folder / 'unity')),
            ('cli_asset_check_conversion', lambda: check_conversion(local, inputs, folder / 'check', project)),
            ('cli_asset_extract_unity_audio', lambda: extract_audio(local, inputs, folder / 'audio')),
            ('cli_asset_extract_unity_text', lambda: extract_text(local, inputs, folder / 'text')),
            ('cli_config_export_config_tables', lambda: export_tables(local, inputs, folder / 'tables'))):
        start = time.monotonic()
        try:
            operation()
        except ValueError as error:
            raise ValueError(f'{name}: {error}') from error
        seconds[name] = round(time.monotonic() - start, 1)
    start, source = time.monotonic(), root / 'src/grea'
    with without_decoder(tools_home):
        failures = dict(astc_decoder_missing=must_fail(
            lambda: convert_cocos(local, inputs, folder / 'damaged cocos'), 'DEPENDENCY_MISSING'))
    with in_own_environment(source / 'features/unitypy_commands.py', '_runs_here()'):
        failures['unitypy_commands_not_delegated'] = must_fail(
            lambda: extract_text(local, inputs, folder / 'damaged text'), "No module named 'UnityPy'")
    with in_own_environment(source / 'recovery/unity/unity_bundle_provider.py', 'in_process(python)'):
        failures['unitypy_reader_not_delegated'] = must_fail(
            lambda: check_conversion(local, inputs, folder / 'damaged check', project), "No module named 'UnityPy'")
    return dict(checks=seconds, damaged_plugin_failures=failures, damaged_plugin_seconds=round(time.monotonic() - start, 1))
