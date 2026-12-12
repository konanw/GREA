"""Run pinned Test262 assertions through Node and the source-to-C# compiler."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

from recovery.code.js.test_code_draft_library import run_fixture


CORPUS = Path(__file__).with_name('test262')
LOCK = json.loads((CORPUS / 'manifest.json').read_bytes())
PREFIX = 'test/built-ins/TypedArray/prototype/'
CASES = [path.removeprefix(PREFIX) for path in LOCK['sha256'] if path.startswith(PREFIX)]


def locked_source(path):
    data = (CORPUS / path).read_bytes()
    assert hashlib.sha256(data).hexdigest() == LOCK['sha256'][path], path
    return data.decode('utf-8')


@pytest.fixture(scope='module')
def jint_command(tmp_path_factory):
    if os.environ.get('GREA_TEST262_JINT') != '1':
        return None
    output = tmp_path_factory.mktemp('jint')
    project = Path(__file__).with_name('jint') / 'ConformanceReference.csproj'
    subprocess.run(['dotnet', 'build', str(project), '-o', str(output),
                    '-p:BaseIntermediateOutputPath=' + str(output / 'obj') + '/',
                    '--nologo'], check=True, timeout=150)
    return ['dotnet', str(output / 'ConformanceReference.dll')]


@pytest.mark.parametrize('case', CASES)
@pytest.mark.parametrize('strict', (False, True), ids=('script', 'strict'))
def test_typed_array_prototype(tmp_path, case, strict, jint_command):
    source = locked_source(PREFIX + case)
    metadata = source.split('/*---', 1)[1].split('---*/', 1)[0]
    # These pinned cases are synchronous, positive scripts with both language modes.
    assert not re.search(r'^(?:flags|negative):', metadata, re.M)
    includes = re.search(r'^includes: \[([^\]]+)\]', metadata, re.M)
    helpers = ['sta.js', 'assert.js', *(name.strip() for name in includes[1].split(','))]
    body = '\n'.join(locked_source('harness/' + name) for name in helpers)
    directive = '"use strict";\n' if strict else ''
    script = directive + source
    payload = json.dumps({'harness': body, 'test': script})
    run_node = '''const vm = require('node:vm');
      const scripts = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
      vm.runInThisContext(scripts.harness);
      vm.runInThisContext(scripts.test);'''
    subprocess.run(['node', '-e', run_node], input=payload, text=True, check=True, timeout=30)
    if jint_command:
        subprocess.run(jint_command, input=payload, text=True, check=True, timeout=30)
    # The compiler takes a named function as its entry. Keep the harness in its own
    # non-strict scope and preserve the script's global receiver in both modes.
    fixture = ('function check(){\n' + body + '\nreturn (function(){\n' + script +
               '\nreturn true;\n}).call(globalThis);\n}')
    run_fixture(tmp_path, fixture)


def test_corpus_integrity():
    license_file = Path(__file__).resolve().parents[4] / LOCK['licensePath']
    assert hashlib.sha256(license_file.read_bytes()).hexdigest() == LOCK['licenseSha256']
    for path in LOCK['sha256']:
        locked_source(path)


def test_numeric_sort_uses_view_bounds_and_array_sort_stays_lexical(tmp_path):
    run_fixture(tmp_path, """function check() {
      var buffer = new Uint8Array([99, 10, 2, 1, 88]);
      var view = buffer.subarray(1, 4);
      var copy = view.toSorted();
      var same = view.sort() === view;
      return [same, Array.from(buffer), Array.from(copy), [10, 2, 1].sort(),
              Array.from(view.sort(function(a, b) { return b - a; }))];
    }""")


def test_factories_share_the_intrinsic_and_honor_the_constructor_and_mapper(tmp_path):
    run_fixture(tmp_path, """function check() {
      var intrinsic = Object.getPrototypeOf(Int8Array);
      var ctx = { offset: 3 };
      var mapped = intrinsic.from.call(Uint8Array, {length: 2, 0: 6, 1: 9},
        function(value, index) { return this.offset + value + index; }, ctx);
      var made = intrinsic.of.call(Int16Array, -1, 256);
      var iterable = {};
      var gets = 0;
      Object.defineProperty(iterable, Symbol.iterator, {get: function() {
        gets++;
        return function() { return [2, 4].values(); };
      }});
      var iter = Uint16Array.from(iterable);
      return [Uint8Array.from === Float64Array.from, Uint8Array.hasOwnProperty("from"),
              Array.from(mapped), made instanceof Int16Array, Array.from(made),
              gets, Array.from(iter)];
    }""")
