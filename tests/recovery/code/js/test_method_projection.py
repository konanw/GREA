import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from grea.recovery.code.js.method_projection import extract
from grea.recovery.sources.compiled import ParseError


class MethodProjectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.package = self.root/'package'
        self.index = self.package/'Analysis/Code/code-index.json'
        self.index.parent.mkdir(parents=True)
        self.source = self.package/'factory.js'
        self.selector = self.root/'selection.json'
        self.output = self.root/'out'
        self.body = b'function(t){return env(t)}'
        self.record = {'module':'example', 'member':'done', 'name':'Bound', 'parameters':['env']}
        self.select([self.record])
        self.factory('function() { const label="风🍃"; handler["done"]=' + self.body.decode() + '; }')

    def factory(self, source):
        raw = source.encode()
        self.source.write_bytes(raw)
        doc = dict(name='example', sourceEvidence='factory.js', sourceFile='bundle.js',
                   sha256=hashlib.sha256(raw).hexdigest(), source_bytes={'start':44,'end':44+len(raw)})
        self.index.write_text(json.dumps({'modules':[doc]}))

    def select(self, rows):
        self.selector.write_text(json.dumps({'schemaVersion':1,'methods':rows}))

    def run_projection(self):
        return extract(self.package,self.selector,self.output)

    def test_unicode_byte_span_and_existing_output(self):
        result = self.run_projection()
        generated = (self.output/'methods.js').read_bytes()
        self.assertIn(self.body,generated)
        self.assertEqual(result['sourceSha256'],hashlib.sha256(generated).hexdigest())
        row, = json.loads((self.output/'source-methods.json').read_bytes())
        start = row['start'] - 44
        self.assertEqual(self.source.read_bytes()[start:start+row['length']],self.body)
        self.assertEqual(row['bodySha256'],hashlib.sha256(self.body).hexdigest())
        with self.assertRaisesRegex(ParseError,'OUTPUT_EXISTS'):
            self.run_projection()
        self.assertEqual((self.output/'methods.js').read_bytes(),generated)

    def test_changed_and_ambiguous_methods(self):
        self.source.write_bytes(self.source.read_bytes()+b' ')
        with self.assertRaisesRegex(ParseError,'FACTORY_BYTES_CHANGED'):
            self.run_projection()
        self.factory('function(){ a.done=function(){}; b.done=function(){} }')
        with self.assertRaisesRegex(ParseError,'Expected one function assignment'):
            self.run_projection()
        self.assertFalse(self.output.exists())

    def test_validates_identifiers_and_pinned_index(self):
        self.select([{**self.record, 'parameters':['x){}; arbitrary()']}])
        with self.assertRaisesRegex(ParseError,'INVALID_METHOD_SELECTION'):
            self.run_projection()
        with self.assertRaisesRegex(ParseError,'CODE_INDEX_CHANGED'):
            extract(self.package,self.selector,self.output,'0'*64)
        self.assertFalse(self.output.exists())
