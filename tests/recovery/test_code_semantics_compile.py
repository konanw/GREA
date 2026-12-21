"""Actual C# compiler/runtime check; original JS is never executed."""
import json
import tempfile
import unittest
from pathlib import Path

from dotnet_sdk import require_sdk
from grea.recovery.code.js.code_modules import emit
from grea.recovery.io import sha,write_json
from .test_code_modules import fixture,SOURCE


class CodeSemanticsCompileTests(unittest.TestCase):
    def test_generated_loop_exception_cross_class_and_binary64_index_division(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp).resolve()
            raw=SOURCE.replace(b'return x/2;',b'return x/2;').replace(b'var total=0;',b'var total=0;')
            # Directly exercise int-index arithmetic promoted to JS Number.
            raw=raw.replace(b'e.sum=function',b'e.ratio=function(xs){return xs.length/(xs.length+xs.length);};e.sum=function')
            source,contract=fixture(root,raw);spec=json.loads(contract.read_bytes())
            for module in spec['modules']:
                for method in module['methods']:
                    if method['name']=='ratio':method['parameters']=['List<Number>']
            write_json(contract,spec);emit(source,contract,root/'candidate')
            harness=root/'Check.cs';harness.write_text('''using System;using System.Collections.Generic;using Game.Domain.Recovered;
class Check {static int Main(){var xs=new List<double>{2,3,5};
if(MathRules.sum(xs)!=10 || MathRules.ratio(xs)!=0.5 || OrderRules.price(8)!=5)return 1;
try {MathRules.half(-1);return 2;}catch(InvalidOperationException e){if(e.Message!="negative")return 3;}
return 0;}}''')
            sources=[harness,*sorted((root/'candidate/Assets').rglob('*.cs'))]
            sdk=require_sdk();sdk.run(sdk.compile(root/'Check.dll',*sources))


if __name__=='__main__':unittest.main()
