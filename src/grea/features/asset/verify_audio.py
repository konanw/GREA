"""Bounded native import, cold readback and Play Mode audio verification."""
import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

from grea.kernel.io import new_output, safe, write_json
from grea.kernel.unity_version import require_project


def verify(args):
    project, editor, plan = safe(args.project), safe(args.unity_editor), safe(args.plan)
    if not (project / 'ProjectSettings/ProjectVersion.txt').is_file() or not editor.is_file():
        raise ValueError('Installed Unity Editor and project required')
    if (project / 'Temp/UnityLockfile').exists():
        raise ValueError('Close the candidate before audio verification')
    if not 30 <= args.budget_seconds <= 7200:
        raise ValueError('Editor budget must be 30..7200 seconds')
    content = plan.read_bytes()
    if hashlib.sha256(content).hexdigest() != args.expected_plan:
        raise ValueError('Audio plan identity changed')
    records = json.loads(content)['records']
    if not 1 <= len(records) <= 10000:
        raise ValueError('A bounded nonempty audio plan is required')
    targets = [row['target'] for row in records]
    if len(targets) != len(set(targets)):
        raise ValueError('Duplicate audio target')
    for row in records:
        target = safe(project / row['target'])
        if not row['target'].startswith('Assets/') or not target.is_relative_to(project / 'Assets'):
            raise ValueError('Audio target escaped Assets')
        if hashlib.sha256(target.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError('Prepared audio changed')
    mixer = getattr(args, 'mixer', None)
    mixer_plan = None
    if mixer:
        target = safe(project / mixer)
        if not mixer.startswith('Assets/') or not target.is_relative_to(project / 'Assets') or not target.is_file():
            raise ValueError('Invalid Mixer asset')
        if not args.mixer_plan or not args.expected_mixer_plan:
            raise ValueError('Mixer requires its source-validated plan and hash')
        mixer_plan = safe(args.mixer_plan)
        mixer_content = mixer_plan.read_bytes()
        if hashlib.sha256(mixer_content).hexdigest() != args.expected_mixer_plan:
            raise ValueError('Mixer plan changed')
        mixer_data = json.loads(mixer_content)
        if mixer_data['target'] != mixer or hashlib.sha256(target.read_bytes()).hexdigest() != mixer_data['sha256']:
            raise ValueError('Mixer candidate differs from its validated plan')
    probe = project / 'Assets/Game/Editor/Validators/GreaAudioReadback.cs'
    if probe.exists() or Path(str(probe) + '.meta').exists():
        raise ValueError('Temporary audio probe path is occupied')
    source = Path(__file__).with_name('AudioReadback.cs.txt').read_bytes()
    created = []
    parent = probe.parent
    while not parent.exists():
        if Path(str(parent) + '.meta').exists():
            raise ValueError('Orphan metadata occupies temporary probe path')
        created.append(parent)
        parent = parent.parent
    out = new_output(args.output, [project, editor, plan, *([mixer_plan] if mixer_plan else [])])
    (out / 'plan.json').write_bytes(content)
    if mixer_plan:
        (out / 'mixer-plan.json').write_bytes(mixer_content)
    owned = False
    try:
        for folder in reversed(created):
            folder.mkdir()
        with probe.open('xb') as stream:
            stream.write(source)
        owned = True
        require_project(project)
        command = [str(editor), '-batchmode', '-projectPath', str(project), '-logFile', str(out / 'unity.log')]
        # Audio DSP requires the normal audio device; never use -nographics for Play Mode.
        if args.phase != 'play':
            command += ['-nographics', '-quit']
        command += ['-executeMethod', 'Grea.AudioRecovery.AudioReadback.' + ('Play' if args.phase == 'play' else 'Inspect')]
        with (out / 'process.log').open('wb') as process_log:
            run = subprocess.run(command, env=dict(os.environ, GREA_AUDIO_OUT=str(out),
                GREA_AUDIO_PLAN=str(out / 'plan.json'), GREA_AUDIO_PHASE=args.phase,
                GREA_AUDIO_MIXER=mixer or '', GREA_MIXER_PLAN=str(out / 'mixer-plan.json')),
                stdout=process_log, stderr=subprocess.STDOUT, timeout=args.budget_seconds)
        report = out / ('audio-playback.json' if args.phase == 'play' else 'audio-native.json')
        if run.returncode:
            raise ValueError(f'Unity exited {run.returncode}; inspect {out / "unity.log"}')
        data = json.loads(report.read_bytes())
        rows = data['rows']
        if not rows or any(row.get('error') for row in rows):
            raise ValueError('Empty or failing audio verification')
        if args.phase != 'play':
            if [row['path'] for row in rows] != targets or data['failures']:
                raise ValueError('Incomplete native audio readback')
            if any(not row['guid'] or not row['dataRead'] or not row['pcmHash'] for row in rows):
                raise ValueError('Missing persistent identity or PCM readback')
        elif mixer_plan:
            expected = sorted(row['name'] for row in mixer_data['verified']['groups'])
            if sorted(row['group'] for row in rows) != expected:
                raise ValueError('Incomplete Mixer group playback')
        result = dict(status='ok', phase=args.phase, audio=len(records), verifiedRows=len(rows),
            nativeReadback='audio-play-mode-clock' if args.phase == 'play' else 'audio-identity-and-pcm-prefix',
            report=str(report), scope='Native audio and explicit test playback; original routing and business triggers not verified')
        write_json(out / 'result.json', result)
        return result
    except subprocess.TimeoutExpired as error:
        raise ValueError(f'Unity timed out; inspect {out / "unity.log"}') from error
    finally:
        if owned and probe.exists() and probe.read_bytes() == source:
            probe.unlink()
            Path(str(probe) + '.meta').unlink(missing_ok=True)
        for folder in created:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                Path(str(folder) + '.meta').unlink(missing_ok=True)


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for name in ('project', 'plan', 'expected-plan', 'unity-editor', 'output'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--phase', choices=('import', 'cold', 'play'), required=True)
    parser.add_argument('--mixer', help='Optional Assets/... Mixer path for explicit group playback tests')
    parser.add_argument('--mixer-plan', help='Source-validated Mixer plan; required with --mixer')
    parser.add_argument('--expected-mixer-plan', help='Pinned Mixer plan SHA-256')
    parser.add_argument('--budget-seconds', type=int, default=1800)
    return Command('asset', 'verify-unity-audio', (), parser,
        {'command': 'asset', 'action': 'verify-unity-audio'},
        'Verify pinned AudioClips in native Unity import, cold read or Play Mode.',
        structured(lambda a: development_result(a, operation=verify)))
