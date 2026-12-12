import hashlib
from io import BytesIO

import pytest

from grea.recovery.code.wasm.wasm_csharp_views import CHUNK, extract

PREAMBLE = b"// Converted from WebAssembly with wasm2usharp 0.2.3\n"


def native(index, params, results):
    return dict(functionIndex=index, typeSignature=dict(params=params, results=results))


def test_original_order_skips_imports_and_keeps_only_selected_verbatim(tmp_path):
    first, second, third = [native(i, [127], [127]) for i in (7, 8, 9)]
    middle = (b"public int Renamed(int local) {\n"
              b'if (local == 0) { throw new Exception("}"); }\n'
              b"return local + 2; // }\n}\n")
    source = (PREAMBLE + b"object[] table = { " + b"a," * CHUNK + b"};\n"
              + b"int first(int a) {\nreturn a + 1;\n}\n" + middle
              + b"int third(int a) {\nreturn a + 3;\n}\n"
              + b"public void w2us_init() {\n}\n}\n")
    views, full = extract(BytesIO(source), [first, second, third], {8: second}, tmp_path)
    assert list(views) == [8]
    assert views[8] == dict(name="Renamed", file="8.wasm.cs.txt", sha256=hashlib.sha256(middle).hexdigest())
    assert (tmp_path / views[8]["file"]).read_bytes() == middle
    assert full == dict(bytes=len(source), sha256=hashlib.sha256(source).hexdigest())


@pytest.mark.parametrize(("source", "message"), [
    (b"// other converter\n", "format"),
    (PREAMBLE + b"long a(int p) {\nreturn 0;\n}\n", "signature"),
    (PREAMBLE + b"int a(int p) {\nreturn 0;\n", "Incomplete"),
])
def test_reject_unrecognized_version_signature_and_truncated_body(tmp_path, source, message):
    body = native(1, [127], [127])
    with pytest.raises(ValueError, match=message):
        extract(BytesIO(source), [body], {1: body}, tmp_path)
