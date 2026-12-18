import hashlib
from io import BytesIO

import pytest

from grea.recovery.code.wasm.wasm_csharp_views import CHUNK, extract, selected_digest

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
    assert full == dict(bytes=len(source), selectedSha256=selected_digest(views))


def test_receipt_repeats_when_module_fields_change_order(tmp_path):
    # wasm2usharp 0.2.3 writes the fields of imported modules in a different order
    # on each run; the function texts and the receipt must stay the same (#17).
    body = native(3, [127], [127])
    method = b"int f(int a) {\nreturn a;\n}\n"
    receipts = []
    for order in ((b"m1", b"m5", b"m6"), (b"m6", b"m1", b"m5")):
        fields = b"".join(b"public class_" + name + b" " + name + b";\n" for name in order)
        directory = tmp_path / order[0].decode()
        directory.mkdir()
        receipts.append(extract(BytesIO(PREAMBLE + fields + method + b"}\n"), [body], {3: body}, directory))
    assert receipts[0] == receipts[1]
    assert receipts[0][0][3]["sha256"] == hashlib.sha256(method).hexdigest()


@pytest.mark.parametrize(("source", "message"), [
    (b"// other converter\n", "format"),
    (PREAMBLE + b"long a(int p) {\nreturn 0;\n}\n", "signature"),
    (PREAMBLE + b"int a(int p) {\nreturn 0;\n", "Incomplete"),
])
def test_reject_unrecognized_version_signature_and_truncated_body(tmp_path, source, message):
    body = native(1, [127], [127])
    with pytest.raises(ValueError, match=message):
        extract(BytesIO(source), [body], {1: body}, tmp_path)
