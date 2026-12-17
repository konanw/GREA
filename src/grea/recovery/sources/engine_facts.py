"""Bounded source-version declarations from a static AST, never source execution."""
from grea.host.provider_tools import node_executable
import os,subprocess
from pathlib import Path
from ..io import safe,read,sha,load
from .code import parser_timeout
from .compiled import fail


def inspect(source,include_settings=False,*,include_masks=False):
    source=safe(source);raw=read(source);node=node_executable()
    if not node:fail('DEPENDENCY_MISSING','Node','Static source version parser required')
    env={k:v for k,v in os.environ.items()if k not in ('NODE_OPTIONS','NODE_PATH')}
    # Minified bundles have many more AST nodes per byte than ordinary source.
    # Reserve old space in proportion to the input while keeping the existing AST bounds.
    source_mib = (len(raw) + 1024**2 - 1) // 1024**2
    heap_mib = max(256, min(2048, 96 * source_mib))
    with source.open('rb')as stream:
        flags = (['--settings'] if include_settings else []) + (['--mask-factories'] if include_masks else [])
        try:
            run=subprocess.run([node,f'--max-old-space-size={heap_mib}',str(Path(__file__).with_name('engine-facts.cjs')),*flags],
                               stdin=stream,capture_output=True,timeout=parser_timeout(len(raw)),env=env)
        except subprocess.TimeoutExpired as error:
            fail('AST_TIMEOUT',str(source),f'Static engine parser did not finish within {error.timeout} s')
    if run.returncode:
        message = ('Static engine parser exceeded its memory budget' if b'heap out of memory' in run.stderr.lower()
                   else 'Engine declarations could not be statically parsed')
        fail('SOURCE_ENGINE_AST_FAILED',str(source),message)
    result=load(run.stdout)
    if result.get('source')!={'sha256':sha(raw),'bytes':len(raw)}or result.get('sourceCodeExecuted')is not False:
        fail('SOURCE_ENGINE_IDENTITY',str(source),'Static input identity differs')
    for fact in [*result['facts'],*result.get('settings',[]),*result.get('maskFactories',[])]:
        start,end=fact['sourceBytes']['start'],fact['sourceBytes']['end']
        if not 0<=start<end<=len(raw)or sha(raw[start:end])!=fact['sha256']:fail('SOURCE_ENGINE_IDENTITY',str(source),'Version span differs')
    return result
