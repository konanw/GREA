"""Play Mode scenarios in a batch Unity Editor for uGUI projects on the legacy Input Manager.

The Editor helper (targets/GreaDevelopmentPlay*.cs) enters Play Mode on one scene and serves numbered JSON commands
through files in a private stage directory. Pointer input reaches the input modules through a BaseInput override, so
the OS pointer, keyboard and focus stay with the user. Scenarios use the closed qa_scenario format; targets and
conditions name hierarchy paths. Each scenario runs in a fresh Editor, so consecutive scenarios exercise a restart
against the same isolated persistent data.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from grea.host.interactive import probe_pid

from grea.kernel.errors import fail
from grea.kernel.io import inside, new_output, safe, write_json
from grea.kernel.unity_version import require_project

CONTRACT = 'grea-development-play-probe/1'
ROOT = 'Assets/GreaDevelopmentPlayProbe'
TARGETS = Path(__file__).parent / 'targets'
CONDITION = re.compile(r'^(exists|active|text|interactable|topHit):(.+)$')
INPUT_BOUNDARY = CONTRACT + ': BaseInput override in a batch Editor Play Mode; no OS pointer, keyboard or focus'


# Sources the probe's runtime assembly compiles beside GreaDevelopmentPlayProbe.cs. A Player-side probe built from
# that file carries all of them; without GreaDevelopmentLegacyUiText.cs it still compiles, but text commands fail.
RUNTIME_SOURCES = ('GreaDevelopmentPlayInput.cs', 'GreaDevelopmentPlayRoute.cs', 'GreaDevelopmentLegacyUiText.cs')


def helper_files():
    runtime = dict(name='GreaDevelopment.PlayProbe', references=['UnityEngine.UI'], defineConstraints=['UNITY_EDITOR'], autoReferenced=False)
    editor = dict(name='GreaDevelopment.PlayProbe.Editor', references=['GreaDevelopment.PlayProbe', 'UnityEngine.UI'],
                  includePlatforms=['Editor'], autoReferenced=False)
    return {
        **{'Runtime/' + name: (TARGETS / name).read_bytes() for name in RUNTIME_SOURCES},
        'Runtime/GreaDevelopment.PlayProbe.asmdef': (json.dumps(runtime, indent=2) + '\n').encode(),
        'Editor/GreaDevelopmentPlayProbe.cs': (TARGETS / 'GreaDevelopmentPlayProbe.cs').read_bytes(),
        'Editor/GreaDevelopment.PlayProbe.Editor.asmdef': (json.dumps(editor, indent=2) + '\n').encode(),
    }


def _helper_state(project):
    root = inside(project, ROOT)
    if not root.exists():
        return root, 'absent'
    files = helper_files()
    present = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and not p.name.endswith('.meta')}
    if present != set(files) or any((root / rel).read_bytes() != data for rel, data in files.items()):
        return root, 'different'
    return root, 'current'


def install(project):
    project = safe(project)
    root, state = _helper_state(project)
    if state == 'different':
        fail('PLAY_PROBE_HELPER_CONFLICT', ROOT, 'Helper folder holds other files or another version; remove it first')
    if state == 'absent':
        for rel, data in helper_files().items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(data)
    return dict(status='installed' if state == 'absent' else 'current', helper=str(root))


def remove(project, force=False):
    project = safe(project)
    root, state = _helper_state(project)
    if state == 'absent':
        return dict(status='absent', helper=str(root))
    if state == 'different' and not force:
        fail('PLAY_PROBE_HELPER_CONFLICT', ROOT, 'Helper folder differs from this GREA version; pass --force to remove it')
    shutil.rmtree(root)
    meta = Path(str(root) + '.meta')
    if meta.exists():
        meta.unlink()
    return dict(status='removed', helper=str(root))


def storage_dir(project):
    """Application.persistentDataPath of the Editor on macOS: Application Support/<company>/<product>."""
    settings = inside(safe(project), 'ProjectSettings/ProjectSettings.asset').read_text(encoding='utf-8', errors='replace')
    names = {k: re.search(r'^  %s: (.+)$' % k, settings, re.M) for k in ('companyName', 'productName')}
    if not all(names.values()):
        fail('PLAY_PROBE_STORAGE', 'ProjectSettings.asset', 'companyName and productName required')
    base = Path(os.environ.get('GREA_STORAGE_BASE') or Path.home() / 'Library/Application Support')
    return base / names['companyName'][1].strip() / names['productName'][1].strip()


@contextlib.contextmanager
def isolated_storage(project, out, keep=False):
    """The Editor's persistent-data folder, empty for the duration and locked against other isolated runs.

    A folder already there moves into ``out/storage-found`` and comes back afterwards; what the run saved moves
    (or with ``keep`` is copied) to ``out/storage-after``. Yields a record of the paths, updated on exit.
    """
    storage = storage_dir(project)
    lock = Path(str(storage) + '.grea-lock')
    storage.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock.mkdir()
    except FileExistsError:
        recover_storage(storage, lock)
        lock.mkdir()
    record = dict(path=str(storage), found=storage.exists())
    (lock / 'owner.json').write_text(json.dumps(dict(pid=os.getpid(), out=str(Path(out).resolve()), found=record['found'])),
                                     encoding='utf-8', newline="\n")
    found = Path(out) / 'storage-found'
    try:
        if record['found']:
            shutil.move(storage, found)
        yield record
    finally:
        if storage.exists():
            target = Path(out) / 'storage-after'
            shutil.copytree(storage, target, symlinks=True) if keep else shutil.move(storage, target)
            record['after'] = str(target)
        if record['found'] and not storage.exists():
            shutil.move(found, storage)
            record['restored'] = True
        (lock / 'owner.json').unlink(missing_ok=True)
        lock.rmdir()


def recover_storage(storage, lock):
    """Take over a lock left by a run that was killed: put the folder it had set aside back in place (what that run
    saved goes to ``storage-interrupted`` beside it) and drop the lock. A live owner, or a lock without an owner
    record, still refuses."""
    owner_file = lock / 'owner.json'
    try:
        owner = json.loads(owner_file.read_text(encoding='utf-8'))
        pid, out = int(owner['pid']), Path(owner['out'])
    except (OSError, ValueError, KeyError, TypeError):
        fail('PLAY_PROBE_STORAGE_LOCKED', str(lock), 'Another isolated run uses this persistent-data folder '
             '(no owner record: if no run is active, move <out>/storage-found back and remove the lock folder)')
    try:
        probe_pid(pid)
        alive = True
    except ProcessLookupError:
        alive = False
    except PermissionError:
        alive = True
    if alive:
        fail('PLAY_PROBE_STORAGE_LOCKED', str(lock), f'Another isolated run (pid {pid}) uses this persistent-data folder')
    found = out / 'storage-found'
    if storage.exists() and (found.exists() or owner.get('found') is False):
        out.mkdir(parents=True, exist_ok=True)
        shutil.move(storage, out / 'storage-interrupted')
    if found.exists():
        shutil.move(found, storage)
    owner_file.unlink(missing_ok=True)
    lock.rmdir()


class Session:
    """One batch Editor in Play Mode, driven through numbered command and response files."""

    def __init__(self, editor, project, stage, scene=None, idle_seconds=600, viewport=None, route=None):
        self.editor, self.project, self.stage = Path(editor), Path(project), Path(stage)
        self.scene, self.idle, self.number, self.proc = scene, idle_seconds, 0, None
        self.viewport, self.route = viewport, route

    def start(self, timeout=1800):
        (self.stage / 'commands').mkdir(parents=True)
        (self.stage / 'responses').mkdir()
        env = dict(os.environ, GREA_DEVELOPMENT_PLAY_PROBE=str(self.stage), GREA_DEVELOPMENT_PLAY_IDLE_SECONDS=str(self.idle))
        if self.scene:
            env['GREA_DEVELOPMENT_PLAY_SCENE'] = self.scene
        if self.viewport:
            env['GREA_DEVELOPMENT_PLAY_VIEWPORT'] = '%dx%d' % self.viewport
        if self.route:
            env['GREA_DEVELOPMENT_PLAY_ROUTE'] = str(self.route)
        # Graphics stay on (no -nographics): captures render the frame off-screen.
        require_project(self.project)
        args = [str(self.editor), '-batchmode', '-projectPath', str(self.project), '-executeMethod',
                'GreaDevelopment.PlayProbe.Editor.Probe.Run', '-logFile', str(self.stage / 'editor.log')]
        self.proc = subprocess.Popen(args, cwd=self.project, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        self.hello = self.send('hello', timeout)
        return self.hello

    def send(self, op, timeout, **body):
        self.number += 1
        name = f'{self.number:06d}.json'
        path = self.stage / 'commands' / name
        temporary = path.with_name(name + '.tmp')
        temporary.write_text(json.dumps(dict(op=op, **body), ensure_ascii=False), encoding='utf-8', newline="\n")
        temporary.replace(path)
        response = self.stage / 'responses' / name
        end = time.monotonic() + timeout
        while True:
            if response.exists():
                data = json.loads(response.read_text(encoding='utf-8'))
                if not isinstance(data, dict):
                    raise RuntimeError(f'Play probe {op} did not return a JSON object')
                if data.get('status') != 'ok':
                    raise RuntimeError(f'Play probe {op} {data.get("status")}: {data.get("error")}')
                return data
            if self.proc.poll() is not None:
                fatal = self.stage / 'fatal.json'
                detail = fatal.read_text(encoding='utf-8') if fatal.exists() else f'exit {self.proc.returncode}; see editor.log'
                raise RuntimeError(f'Play probe process stopped before answering {op}: {detail}')
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(.05, remaining))
        raise TimeoutError(f'Play probe {op} not answered in time')

    def capture_sequence(self, name, frames, fps=60, crop=None, click=None, start=None, start_frames=None, timeout=None,
                         track=None, members=None, images=True, time_scale=None, pace=False, unscaled_clock=None,
                         invoke=None, invoke_args=None):
        """Deterministic frame sequence: the probe fixes the game clock to 1/fps per frame (Time.captureDeltaTime),
        renders every frame off-screen into <stage>/<name>/frame-NNNNN.png and restores the clock afterwards.

        `click` (a hierarchy path) is clicked through the probe pointer first and capture starts on the frame the
        release is handled; `start` (a hierarchy path) delays the first frame until that node is active (at most
        `start_frames` frames, default 600). `crop` is [xMin, yMin, xMax, yMax] in probe screen pixels (origin
        bottom-left, as inspect-tree `r`). Returns the probe manifest with `folder` and measured frame intervals.

        `track` lists hierarchy paths whose subtrees are recorded every frame into state-NNNNN.json (same index as
        the PNG; "=<path>" records the node alone); `members` adds component members ("Type.member.member").
        `images=False` records states only. `time_scale` fixes Time.timeScale during capture; `pace` holds every real
        frame to at least 1/fps; `unscaled_clock='dotween'` caps DOTween's unscaled step at 1/fps (implies pace). `invoke` (a project QA
        hook "Namespace.Type.Method" taking `invoke_args` strings) is called instead of a click on the frame before the
        first captured frame, so a window opened by code is recorded from its first frame.
        """
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', name or ''):
            fail('PLAY_PROBE_SEQUENCE', str(name), 'Sequence names use letters, digits, - and _')
        if type(frames) is not int or not 1 <= frames <= 3600 or type(fps) is not int or not 1 <= fps <= 240:
            fail('PLAY_PROBE_SEQUENCE', name, 'Expected 1..3600 frames at 1..240 fps')
        body = dict(name=name, frames=frames, fps=fps)
        if crop is not None:
            if len(crop) != 4 or not crop[0] < crop[2] or not crop[1] < crop[3]:
                fail('PLAY_PROBE_SEQUENCE', name, 'crop is [xMin, yMin, xMax, yMax]')
            body['crop'] = [float(v) for v in crop]
        if click:
            body['targets'] = [click]
        if start:
            body['start'] = start
        if start_frames:
            body['startFrames'] = int(start_frames)
        if track:
            if not isinstance(track, (list, tuple)) or not all(isinstance(p, str) and p.lstrip('=') for p in track) or len(track) > 64:
                fail('PLAY_PROBE_SEQUENCE', name, 'track is a list of up to 64 hierarchy paths')
            body['track'] = list(track)
        if members:
            if not all(isinstance(m, str) and re.fullmatch(r'[\w.]+\.\w+', m) for m in members):
                fail('PLAY_PROBE_SEQUENCE', name, 'members are "ComponentType.member[.member]"')
            body['members'] = list(members)
        if not images:
            if not track:
                fail('PLAY_PROBE_SEQUENCE', name, 'A sequence without images needs track paths')
            body['noImages'] = True
        if time_scale is not None:
            if not isinstance(time_scale, (int, float)) or not 0 < time_scale <= 100:
                fail('PLAY_PROBE_SEQUENCE', name, 'time_scale is in (0, 100]')
            body['timeScale'] = float(time_scale)
        if pace:
            body['pace'] = True
        if invoke:
            if click or not re.fullmatch(r'[\w.]+\.\w+', invoke):
                fail('PLAY_PROBE_SEQUENCE', name, 'invoke is "Namespace.Type.Method" and excludes click')
            body['invoke'] = invoke
            if invoke_args:
                body['invokeArgs'] = [str(a) for a in invoke_args]
        if unscaled_clock:
            if unscaled_clock != 'dotween':
                fail('PLAY_PROBE_SEQUENCE', name, "unscaled_clock is 'dotween'")
            body['unscaledClock'] = unscaled_clock
        response = self.send('capture-sequence', timeout or 60 + frames * 1.0, **body)
        sequence = dict(response['sequence'], folder=str(self.stage / name))
        times = [f['time'] for f in sequence['frames']]
        intervals = [round(b - a, 6) for a, b in zip(times, times[1:])]
        unscaled = [f['unscaledDeltaTime'] for f in sequence['frames'][1:]]
        sequence['intervals'] = dict(expected=round(1 / fps, 6), min=min(intervals, default=None), max=max(intervals, default=None),
                                     unscaledMin=min(unscaled, default=None), unscaledMax=max(unscaled, default=None),
                                     frameGaps=sum(1 for a, b in zip(sequence['frames'], sequence['frames'][1:]) if b['frame'] - a['frame'] != 1))
        return sequence

    # ---- uGUI text input: grea-development-legacy-ui-text-input/1 through InputField.ProcessEvent ----------------

    def ui_text_field(self, target, timeout=10):
        """Read-only state of the InputField at hierarchy path `target`: its complete EntityId, whether it is
        selected and focused, and its editing limits. The field's text is never read."""
        return self.send('ui-text-field', timeout, name=target)['field']

    def _field_identity(self, target, timeout):
        field = self.ui_text_field(target, timeout)
        if not field.get('exists'):
            fail('PLAY_PROBE_UI_TEXT', target, 'No node at this hierarchy path')
        if not field.get('inputField'):
            fail('PLAY_PROBE_UI_TEXT', target, 'TMP_InputField is not supported, only UnityEngine.UI.InputField'
                 if field.get('tmpInputField') else 'The node has no UnityEngine.UI.InputField')
        if not field.get('adapter'):
            fail('PLAY_PROBE_UI_TEXT', target, 'The probe build lacks GreaDevelopmentLegacyUiText.cs')
        if not field.get('entityId'):
            fail('PLAY_PROBE_UI_TEXT', target, 'The complete EntityId is unavailable (Unity 6000.6 or newer)')
        return field['entityId']

    def ui_text(self, target, actions, timeout=10, entity_id=None):
        """Feed bounded key events (`text`, `select-all`, `backspace`) to the selected, focused InputField at
        `target` through its own ProcessEvent, so its validation, limits and onValueChanged run.

        The field identity is read from the Player (or given as `entity_id`) and checked before every event. Returns
        the redacted receipt: status `processed` or `blocked`, `errorCode` and `processedEventCount`, which counts
        ProcessEvent calls, not accepted characters. Editing stays open: end it with ui_text_end or a click elsewhere.
        """
        from .legacy_ui_text import BACKEND, build_legacy_ui_text_request, validate_legacy_ui_text_receipt, validate_legacy_ui_text_request

        entity_id = entity_id or self._field_identity(target, timeout)
        request = build_legacy_ui_text_request(entity_id, actions)
        digest = validate_legacy_ui_text_request(request, entity_id).request_text_sha256
        response = self.send('ui-text', timeout, name=target, uiText=request)
        if response.get('inputBackend') != BACKEND:
            fail('PLAY_PROBE_UI_TEXT', target, 'The probe answered without the uGUI key-event backend')
        receipt = validate_legacy_ui_text_receipt(response['uiTextReceipt'], entity_id, digest)
        return dict(backend=BACKEND, target=target, status=receipt['status'], errorCode=receipt['errorCode'],
                    processedEventCount=receipt['processedEventCount'], fieldEntityId=receipt['fieldEntityId'],
                    requestTextSha256=digest, frame=response['frame'])

    def ui_text_end(self, target, timeout=10, entity_id=None):
        """End editing the selected, focused InputField at `target` as a click elsewhere does: the EventSystem
        deselects it and the field raises onEndEdit itself. Returns status `ended` or `blocked` with `errorCode`."""
        entity_id = entity_id or self._field_identity(target, timeout)
        response = self.send('ui-text-end', timeout, name=target, entityId=entity_id)
        return dict(response['endEdit'], target=target, frame=response['frame'])

    def close(self):
        if self.proc is None:
            return None
        if self.proc.poll() is None:
            try:
                self.send('quit', 60)
            except Exception:
                pass
            try:
                self.proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=10)
        return self.proc.returncode


class PlayerSession(Session):
    """A built macOS Player packaged LSBackgroundOnly, in batch mode with Metal at the requested viewport.

    `home` gives the Player a user folder of its own (CFFIXED_USER_HOME): Application.persistentDataPath and Unity's
    own caches (asset-system footprints, analytics) then live under it rather than in the user's Library, so parallel
    runs and the user's own Player never share them. `env` adds variables, e.g. a game's save-folder override."""

    def __init__(self, app, stage, viewport=(750, 1334), idle_seconds=600, route=None, home=None, env=None, cwd=None,
                 console_log=None):
        super().__init__(app, cwd or Path(stage).parent, stage, idle_seconds=idle_seconds, viewport=viewport, route=route)
        self.home, self.extra = (Path(home) if home else None), dict(env or {})
        self.console_log = Path(console_log) if console_log is not None else None

    def command(self):
        import plistlib
        package = self.editor / 'Contents'
        info = plistlib.loads((package / 'Info.plist').read_bytes())
        if info.get('LSBackgroundOnly') is not True:
            fail('PLAY_PROBE_PLAYER_FOREGROUND', str(self.editor), 'The Player must be packaged as LSBackgroundOnly')
        width, height = self.viewport
        return [str(package / 'MacOS' / info['CFBundleExecutable']), '-batchmode', '-force-metal',
                '-screen-fullscreen', '0', '-screen-width', str(width), '-screen-height', str(height),
                '-logFile', str(self.stage / 'editor.log')]

    def environment(self):
        env = dict(os.environ, GREA_DEVELOPMENT_PLAY_PROBE=str(self.stage), GREA_DEVELOPMENT_PLAY_IDLE_SECONDS=str(self.idle))
        if self.route:
            env['GREA_DEVELOPMENT_PLAY_ROUTE'] = str(self.route)
        if self.home:
            (self.home / 'Library/Application Support').mkdir(parents=True, exist_ok=True)
            (self.home / 'Library/Caches').mkdir(parents=True, exist_ok=True)
            env['CFFIXED_USER_HOME'] = str(self.home)
        env.update(self.extra)
        return env

    def start(self, timeout=90):
        command = self.command()
        (self.stage / 'commands').mkdir(parents=True)
        (self.stage / 'responses').mkdir()
        console = self.console_log.open('wb') if self.console_log is not None else contextlib.nullcontext(subprocess.DEVNULL)
        with console as log:
            self.proc = subprocess.Popen(command, cwd=self.project, env=self.environment(),
                                         stdout=log, stderr=subprocess.STDOUT)
        try:
            self.hello = self.send('hello', timeout)
            if not self.hello.get('batchMode') or self.hello.get('graphics') != 'Metal' \
                    or self.hello.get('screen') != list(self.viewport):
                fail('PLAY_PROBE_PLAYER_VIEWPORT', str(self.editor), 'The Player did not provide the requested Metal viewport in batch mode')
            data = self.hello.get('persistentDataPath')
            if self.home and not (data and Path(data).resolve().is_relative_to(self.home.resolve())):
                fail('PLAY_PROBE_PLAYER_HOME', str(data), 'The Player keeps its persistent data outside the given home')
        except BaseException:
            self.stop()
            raise
        return self.hello

    def stop(self):
        """Bounded forced shutdown of this owned process, even when its probe cannot respond."""
        if self.proc is None:
            return None
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=3)
        return self.proc.returncode


class Companion:
    """A GREA server binary in its local profile: `<binary> companion -bundle -data -watch-stdin`."""

    READY = 'GREA_SERVER_READY '

    def __init__(self, binary, bundle, data, log):
        self.binary, self.bundle, self.data, self.log = Path(binary), Path(bundle), Path(data), Path(log)
        self.proc = None

    def start(self, timeout=60):
        import threading

        self.data.mkdir(parents=True, exist_ok=True)
        stderr = self.log.open('ab')
        self.proc = subprocess.Popen([str(self.binary), 'companion', '-bundle', str(self.bundle), '-data', str(self.data), '-watch-stdin'],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr)
        stderr.close()
        found = {}

        def read():
            for line in iter(self.proc.stdout.readline, b''):
                text = line.decode('utf-8', 'replace').rstrip('\n')
                if text.startswith(self.READY) and 'ready' not in found:
                    found['ready'] = json.loads(text[len(self.READY):])

        threading.Thread(target=read, daemon=True).start()
        end = time.monotonic() + timeout
        while time.monotonic() < end and 'ready' not in found:
            if self.proc.poll() is not None:
                raise RuntimeError(f'Local server exited {self.proc.returncode} before it was ready; see {self.log}')
            time.sleep(.05)
        if 'ready' not in found:
            self.stop()
            raise TimeoutError('Local server did not print its ready line')
        return found['ready']

    def stop(self):
        if self.proc is None or self.proc.poll() is not None:
            return None if self.proc is None else self.proc.returncode
        self.proc.stdin.close()
        try:
            return self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            return self.proc.wait(timeout=15)


ROUTE_FIELDS = {'header', 'httpPaths', 'socketPaths', 'forwardHeaders', 'contentType'}


def read_route(path):
    """Project route spec: the credential header and the paths the recovered client may reach on the local server."""
    spec = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(spec, dict) or set(spec) - ROUTE_FIELDS or not isinstance(spec.get('header'), str) or not spec['header']:
        fail('PLAY_PROBE_ROUTE', str(path), 'Expected {header, httpPaths?, socketPaths?, forwardHeaders?, contentType?}')
    for key in ('httpPaths', 'socketPaths', 'forwardHeaders'):
        if not all(isinstance(v, str) and v for v in spec.get(key, [])):
            fail('PLAY_PROBE_ROUTE', key, 'Expected a list of nonempty strings')
    return spec


def scenario_paths(doc):
    """Hierarchy paths a scenario observes: its input targets and the paths inside its conditions."""
    paths = []

    def add(path):
        if path not in paths:
            paths.append(path)

    for step in doc['steps']:
        for key in ('target', 'destination'):
            if key in step:
                add(step[key])
        for rule in (step, step.get('modal') or {}):
            if 'condition' in rule:
                match = CONDITION.match(rule['condition'])
                if not match:
                    raise ValueError(f'Condition must be <exists|active|text|interactable|topHit>:<path>: {rule["condition"]!r}')
                add(match[2])
        for target in (step.get('modal') or {}).get('targets', []):
            add(target)
    return paths


class Adapter:
    """qa_scenario adapter over a Session. Targets and conditions are hierarchy paths."""

    input_boundary = INPUT_BOUNDARY

    def __init__(self, session, doc, evidence):
        self.session, self.evidence, self.paths = session, Path(evidence), scenario_paths(doc)
        self.conditions = sorted({rule['condition'] for step in doc['steps'] for rule in (step, step.get('modal') or {}) if 'condition' in rule})
        self.last = None

    @staticmethod
    def _timeout(deadline):
        return max(1.0, deadline - time.monotonic())

    def _targets(self, paths, deadline):
        return {t['path']: t for t in self.session.send('observe', self._timeout(deadline), targets=list(paths))['targets']}

    def observe(self, deadline):
        response = self.session.send('observe', self._timeout(deadline), targets=self.paths)
        found = {t['path']: t for t in response['targets']}
        values = {}
        for condition in self.conditions:
            kind, path = CONDITION.match(condition).groups()
            node = found[path]
            if kind == 'exists':
                values[condition] = node['exists']
            elif kind == 'active':
                values[condition] = bool(node.get('active'))
            elif kind == 'text':
                values[condition] = node.get('text')
            elif kind == 'interactable':
                values[condition] = bool(node.get('active')) and node.get('interactable', True)
            else:
                values[condition] = bool(node.get('topHit'))
        targets = [dict(id=path, x=node.get('x'), y=node.get('y'), topHit=bool(node.get('topHit')),
                        ready=bool(node.get('active')) and node.get('interactable', True) and 'x' in node)
                   for path, node in found.items()]
        width, height = self.session.hello['screen']
        return dict(values=values, targets=targets, width=width, height=height,
                    frame=response['frame'], errors=response['errors'], exceptions=response['exceptions'])

    def _point(self, target, deadline):
        node = self._targets([target], deadline)[target]
        if not node.get('active') or 'x' not in node:
            raise LookupError(f'Target is not an active node on screen: {target}')
        if node.get('interactable') is False:
            raise LookupError(f'Target is not interactable: {target}')
        return node['x'], node['y']

    def pointer(self, states, deadline):
        """Queue raw pointer states ((x, y, pressed), one per frame) and return the input receipt."""
        steps = [dict(x=x, y=y, pressed=pressed) for x, y, pressed in states]
        self.last = states[-1][:2]
        response = self.session.send('pointer', self._timeout(deadline), steps=steps)
        return dict(backend=CONTRACT, states=len(steps), appliedStates=response['appliedStates'],
                    routedModules=response['routedModules'], frame=response['frame'])

    def click(self, target, deadline):
        x, y = self._point(target, deadline)
        return self.pointer([(x, y, False), (x, y, True), (x, y, True), (x, y, False)], deadline)

    def press(self, target, deadline):
        x, y = self._point(target, deadline)
        return self.pointer([(x, y, False), (x, y, True)], deadline)

    def move(self, target, deadline):
        x, y = self._point(target, deadline)
        return self.pointer([(x, y, True)], deadline)

    def release(self, deadline):
        x, y = self.last or (0, 0)
        return self.pointer([(x, y, False)], deadline)

    def drag(self, target, destination, deadline):
        x0, y0 = self._point(target, deadline)
        x1, y1 = self._point(destination, deadline)
        states = [(x0, y0, False), (x0, y0, True)]
        states += [(x0 + (x1 - x0) * i / 10, y0 + (y1 - y0) * i / 10, True) for i in range(1, 11)]
        return self.pointer(states + [(x1, y1, True), (x1, y1, False)], deadline)

    def ugui_edit(self, target, actions, deadline):
        """Scenario `ugui-edit`: key events to the InputField at `target`, which an earlier click selected."""
        receipt = self.session.ui_text(target, actions, self._timeout(deadline))
        if receipt['status'] != 'processed':
            raise RuntimeError(f'uGUI key events blocked after {receipt["processedEventCount"]} events: {receipt["errorCode"]}')
        return receipt

    def invoke(self, target, args, deadline):
        """Call a project QA hook (public static method taking strings) inside the running game; returns its result."""
        return self.session.send('invoke', self._timeout(deadline), name=target, targets=list(args)).get('result')

    def capture_sequence(self, name, step, deadline):
        """Scenario `capture-sequence`: fixed-step frames, optionally after a click on `target`; copied to evidence."""
        sequence = self.session.capture_sequence(name, step['frames'], step.get('fps', 60), step.get('crop'), step.get('target'),
                                                 step.get('startPath'), step.get('startFrames'), self._timeout(deadline),
                                                 step.get('track'), step.get('members'), step.get('images', True),
                                                 step.get('timeScale'), step.get('pace', False), step.get('unscaledClock'),
                                                 step.get('invoke'), step.get('invokeArgs'))
        target = self.evidence / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(sequence['folder'], target)
        return dict(sequence, folder=str(target))

    def capture(self, name, deadline):
        response = self.session.send('snapshot', self._timeout(deadline), name=name)
        if not response.get('image'):
            raise RuntimeError('Frame capture unavailable')
        self.evidence.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.session.stage / response['snapshot'], self.evidence / (name + '.json'))
        return self.session.stage / response['image']


def run(project, scenarios, out, editor, scene=None, idle_seconds=600, keep_storage=False, viewport=(750, 1334),
        server=None, route=None):
    """Run scenarios in order, each in a fresh Editor, sharing one isolated persistent-data folder.

    server=(binary, bundle) starts a GREA local-profile server for each scenario on one data folder in the output, and
    route (a project route spec) connects the recovered client's HTTP and WebSocket to it. Restarting both between
    scenarios makes each later scenario a cold start over the same saved client and server state.
    """
    from grea.development.qa_scenario import read_scenario, run_scenario
    from grea.development.unity import editor_path

    project = safe(project)
    editor = editor_path(editor)
    docs = [(Path(path), read_scenario(path, sha256)) for path, sha256 in scenarios]
    if (server is None) != (route is None):
        fail('PLAY_PROBE_ROUTE', 'route', 'A local server and a route spec go together')
    route_spec = read_route(route) if route else None
    if not docs:
        fail('PLAY_PROBE_SCENARIO', 'scenario', 'At least one scenario required')
    out = new_output(out, [project])
    helper = install(project)
    report = dict(contract=CONTRACT, project=str(project), editor=str(editor), helper=helper['status'],
                  viewport=list(viewport) if viewport else None, scenarios=[], status='running')
    try:
        with isolated_storage(project, out, keep=keep_storage) as storage:
            report['storage'] = storage
            for index, (path, doc) in enumerate(docs, 1):
                stage = out / f'{index:02d}-{doc["id"]}'
                stage.mkdir()
                entry = dict(id=doc['id'], scenario=str(path), output=str(stage / 'scenario'))
                report['scenarios'].append(entry)
                companion = route_file = None
                if server:
                    companion = Companion(server[0], server[1], out / 'server-data', stage / 'server.log')
                session = None
                try:
                    if companion:
                        ready = companion.start()
                        entry['server'] = dict(url=ready['url'], configVersion=ready.get('configVersion'))
                        route_file = stage / 'route.json'
                        write_json(route_file, dict(route_spec, baseUrl=ready['url'], credentialFile=ready['credentialFile']))
                    session = Session(editor, project, stage / 'editor', scene, idle_seconds, viewport, route_file)
                    entry['hello'] = session.start()
                    result = run_scenario(doc, Adapter(session, doc, stage / 'scenario'), stage / 'scenario')
                    entry['status'] = result['status']
                except Exception as error:
                    entry.update(status='failed', error=f'{type(error).__name__}: {error}')
                finally:
                    entry['editorExit'] = session.close() if session else None
                    if companion:
                        entry['serverExit'] = companion.stop()
                write_json(out / 'play-run.json', report)
                if entry['status'] != 'passed':
                    break
            report['status'] = 'passed' if all(e['status'] == 'passed' for e in report['scenarios']) and len(report['scenarios']) == len(docs) else 'failed'
    finally:
        write_json(out / 'play-run.json', report)
    return dict(status=report['status'], report=str(out / 'play-run.json'),
                scenarios=[dict(id=e['id'], status=e['status']) for e in report['scenarios']])


# ---- Comparison --------------------------------------------------------------------------------------------------

def _visible(snapshot, ignore=()):
    width, height = snapshot['screen']
    nodes = {}
    for node in snapshot['nodes']:
        if any(pattern.search(node['p']) for pattern in ignore):
            continue
        rect = node.get('r')
        if rect is None or node.get('a', 1) <= .01:
            continue
        if rect[2] <= 0 or rect[3] <= 0 or rect[0] >= width or rect[1] >= height or rect[2] - rect[0] < .5 or rect[3] - rect[1] < .5:
            continue
        nodes[node['p']] = node
    return nodes


def _bag(nodes, key):
    bag = {}
    for node in nodes.values():
        if node.get(key):
            bag[node[key]] = bag.get(node[key], 0) + 1
    return bag


def _bag_delta(before, after):
    keys = sorted(set(before) | set(after))
    return {k: after.get(k, 0) - before.get(k, 0) for k in keys if after.get(k, 0) != before.get(k, 0)}


def _image_delta(before, after):
    from PIL import Image, ImageChops

    with Image.open(before) as a, Image.open(after) as b:
        if a.size != b.size:
            return dict(sizeBefore=list(a.size), sizeAfter=list(b.size))
        diff = ImageChops.difference(a.convert('RGB'), b.convert('RGB')).convert('L')
        histogram = diff.histogram()
        total = a.size[0] * a.size[1]
        return dict(size=list(a.size), meanDifference=round(sum(i * n for i, n in enumerate(histogram)) / total, 3),
                    changedFraction=round(sum(histogram[17:]) / total, 5))


def compare_snapshots(before, after, tolerance=2.0, limit=40, ignore=()):
    a, b = _visible(before, ignore), _visible(after, ignore)
    common = sorted(set(a) & set(b))
    moved = [dict(path=p, before=a[p]['r'], after=b[p]['r']) for p in common
             if max(abs(x - y) for x, y in zip(a[p]['r'], b[p]['r'])) > tolerance]
    texts = [dict(path=p, before=a[p].get('t'), after=b[p].get('t')) for p in common if a[p].get('t') != b[p].get('t')]
    sprites = [dict(path=p, before=a[p].get('s'), after=b[p].get('s')) for p in common if a[p].get('s') != b[p].get('s')]
    missing, added = sorted(set(a) - set(b)), sorted(set(b) - set(a))
    result = dict(visibleBefore=len(a), visibleAfter=len(b), missing=len(missing), added=len(added),
                  moved=len(moved), textChanged=len(texts), spriteChanged=len(sprites),
                  textBag=_bag_delta(_bag(a, 't'), _bag(b, 't')), spriteBag=_bag_delta(_bag(a, 's'), _bag(b, 's')),
                  errorsBefore=before.get('errors', 0) + before.get('exceptions', 0),
                  errorsAfter=after.get('errors', 0) + after.get('exceptions', 0),
                  examples=dict(missing=missing[:limit], added=added[:limit], moved=moved[:limit], text=texts[:limit], sprite=sprites[:limit]))
    result['same'] = not (missing or added or moved or texts or sprites)
    return result


def compare(before, after, out, tolerance=2.0, ignore=()):
    """Pair snapshots by their path under each run and report visible differences; `ignore` lists node-path
    regular expressions for values that differ on every run (an account id, a clock)."""
    ignore = [re.compile(pattern) for pattern in ignore]
    before, after = safe(before), safe(after)
    out = new_output(out, [before, after])
    pairs, unpaired = [], []
    for path in sorted(before.rglob('*.json')):
        rel = path.relative_to(before)
        if 'scenario' not in rel.parts or rel.name == 'result.json':
            continue
        other = after / rel
        if not other.exists():
            unpaired.append(rel.as_posix())
            continue
        a, b = json.loads(path.read_text(encoding='utf-8')), json.loads(other.read_text(encoding='utf-8'))
        if a.get('contract') != CONTRACT or b.get('contract') != CONTRACT:
            continue
        entry = dict(snapshot=rel.as_posix(), **compare_snapshots(a, b, tolerance, ignore=ignore))
        png_a, png_b = path.with_suffix('.png'), other.with_suffix('.png')
        if png_a.exists() and png_b.exists():
            entry['image'] = _image_delta(png_a, png_b)
        pairs.append(entry)
    # A snapshot only the second run has was compared with nothing.
    added = [path.relative_to(after).as_posix() for path in sorted(after.rglob('*.json'))
             if 'scenario' in path.relative_to(after).parts and path.name != 'result.json' and not (before / path.relative_to(after)).exists()]
    report = dict(contract=CONTRACT + '#compare', before=str(before), after=str(after), tolerance=tolerance,
                  ignore=[p.pattern for p in ignore],
                  snapshots=pairs, unpaired=unpaired, onlyInAfter=added,
                  same=bool(pairs) and not unpaired and not added and all(p['same'] for p in pairs))
    write_json(out / 'play-compare.json', report)
    return dict(status='not_checked' if not pairs else 'same' if report['same'] else 'different', report=str(out / 'play-compare.json'),
                snapshots=[dict(snapshot=p['snapshot'], same=p['same'], missing=p['missing'], added=p['added'],
                                moved=p['moved'], text=p['textChanged'], sprite=p['spriteChanged'],
                                image=p.get('image', {}).get('changedFraction')) for p in pairs],
                unpaired=unpaired, onlyInAfter=added)
