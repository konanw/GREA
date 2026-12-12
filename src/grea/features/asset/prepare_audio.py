"""Create an independent Unity audio candidate from pinned extracted payloads."""
import argparse
import hashlib
import json
import math
import re
import subprocess
import wave
from pathlib import Path
from grea.kernel.io import new_output, safe, write_json
from grea.recovery.layout import LayoutPlanner


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(args):
    source, receipt, ffmpeg = safe(args.source), safe(args.receipt), safe(args.ffmpeg)
    if digest(receipt) != args.expected_receipt or digest(ffmpeg) != args.expected_ffmpeg:
        raise ValueError('Receipt or decoder identity changed')
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+[abfp][0-9]+', args.editor_version):
        raise ValueError('An exact Unity Editor version is required')
    data = json.loads(receipt.read_bytes()); rows = data['records']; seen = set()
    if data.get('failures') or not 1 <= len(rows) <= 10000:
        raise ValueError('A complete bounded extraction receipt is required')
    for row in rows:
        if not 1 <= row['channels'] <= 32 or not 1000 <= row['frequency'] <= 384000 or not math.isfinite(row['length']) or row['length'] <= 0:
            raise ValueError('Invalid source audio dimensions')
        path = safe(source / row['target'])
        if not path.is_relative_to(source) or path in seen or digest(path) != row['sha256']:
            raise ValueError('Duplicate, escaped or changed audio payload')
        seen.add(path)
    out = new_output(args.output, [source, receipt, ffmpeg]); project = out/'Unity'
    (project/'Packages').mkdir(parents=True); (project/'ProjectSettings').mkdir()
    write_json(project/'Packages/manifest.json', {'dependencies':{'com.unity.modules.audio':'1.0.0'}})
    (project/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: '+args.editor_version+'\n', newline="\n")
    planner = LayoutPlanner('unity'); results = []; total = 0
    for row in rows:
        path = safe(source/row['target'])
        if digest(path) != row['sha256']: raise ValueError('Payload changed during preparation')
        target = planner.path(row['identity'], 'cc.AudioClip', '.wav', metadata={'sourceName':row['name']})
        output = project/target; output.parent.mkdir(parents=True, exist_ok=True)
        with (out/'decode.log').open('ab') as log:
            try:
                result = subprocess.run([str(ffmpeg),'-nostdin','-v','error','-i',str(path),'-map','0:a:0','-vn','-c:a','pcm_s16le','-f','wav',str(output)],stdout=log,stderr=log,timeout=120)
            except subprocess.TimeoutExpired as error:
                raise ValueError('Audio decode timed out; inspect decode.log') from error
        if result.returncode: raise ValueError('Audio decode failed; inspect decode.log')
        with wave.open(str(output)) as audio:
            channels, frequency, samples = audio.getnchannels(), audio.getframerate(), audio.getnframes()
            if channels != row['channels'] or frequency != row['frequency'] or audio.getsampwidth()!=2:
                raise ValueError('PCM format differs from source channels/frequency')
            duration = samples/frequency
            if abs(duration-row['length']) > max(.05,2048/frequency):
                raise ValueError('Decoded duration exceeds two AAC frames of source length')
        total += output.stat().st_size
        if total > 8*1024**3: raise ValueError('PCM output exceeds 8 GiB')
        results.append(dict(row,target=target,sha256=digest(output),sourcePayloadSha256=row['sha256'],sourcePayloadPath=row['target'],samples=samples,decodedLength=duration,bytes=output.stat().st_size))
    plan = dict(schemaVersion=1,sourceReceiptSha256=args.expected_receipt,decoderSha256=args.expected_ffmpeg,records=results,native='not_run',routing='not_verified')
    write_json(out/'audio-plan.json',plan)
    return dict(status='prepared',project=str(project),report=str(out/'audio-plan.json'),audio=len(results),bytes=total,native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('source','receipt','expected-receipt','ffmpeg','expected-ffmpeg','editor-version','output'):parser.add_argument('--'+name,required=True)
    return Command('asset','prepare-unity-audio',(),parser,{'command':'asset','action':'prepare-unity-audio'},'Decode source-pinned audio to editable PCM in an isolated Unity candidate.',structured(lambda a:development_result(a,operation=prepare)))
