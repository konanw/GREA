"""Bind typed-array copies to a pinned static loader's WASM import keys."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

from grea.host.provider_tools import node_executable


def copy_bindings(loader, expected, memory_export):
    if type(memory_export) is not str or not memory_export:
        raise ValueError('Memory export name required')
    if loader.stat().st_size > 8*1024**2:
        raise ValueError('Host memory binding loader exceeds the byte budget')
    source=loader.read_bytes()
    if sha256(source).hexdigest() != expected:
        raise ValueError('Host memory loader identity differs')
    node=node_executable()
    if not node:
        raise ValueError('Host memory binding requires the installed static JS parser')
    worker=Path(__file__).parents[2]/'wasm-memory-host.cjs'
    env={k:v for k,v in os.environ.items() if k not in ('NODE_OPTIONS','NODE_PATH')}
    try:
        proc=subprocess.run([node,'--max-old-space-size=512',str(worker),memory_export],
                            input=source,capture_output=True,env=env,timeout=40)
    except subprocess.TimeoutExpired as error:
        raise ValueError('Host memory copy proof exceeded the parser time budget') from error
    if proc.returncode or len(proc.stdout)>1024**2:
        raise ValueError('Host memory copy proof could not parse the pinned loader')
    report=json.loads(proc.stdout)
    facts=report['bindings']
    if len(facts)>64 or len({(r['module'],r['name']) for r in facts})!=len(facts):
        raise ValueError('Ambiguous host memory copy bindings')
    spans=[row[key] for row in facts for key in ('copy','view','memoryExport','binding','instantiation')]
    spans.extend(site['source'] for site in report['writeSites'])
    for span in spans:
        offset,count=span['offset'],span['bytes']
        if not 0<=offset<offset+count<=len(source):
            raise ValueError('Malformed host memory source span')
        span['sha256']=sha256(source[offset:offset+count]).hexdigest()
    return dict(loaderSha256=expected,memoryExport=memory_export,sourceExecuted=False,**report)
