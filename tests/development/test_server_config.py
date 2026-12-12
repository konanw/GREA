import json
import shutil

import pytest

from grea.development import server_config

pytestmark = pytest.mark.skipif(shutil.which('go') is None or shutil.which('protoc') is None, reason='needs Go and protoc')

SCHEMA = '''syntax = "proto3";
package sample.config.v1;
import "grea/config/v1/options.proto";

message Element {
  int32 id = 1 [(grea.config.v1.field) = {required: true}];
  string name = 2;
  int64 price = 3 [(grea.config.v1.field) = {server_only: true, has_min: true, min: 0}];
}
message Order {
  int32 id = 1;
  int32 element = 2 [(grea.config.v1.field) = {ref: "elements"}];
}
message Bundle {
  repeated Element elements = 1 [(grea.config.v1.table) = {key: "id"}];
  repeated Order orders = 2 [(grea.config.v1.table) = {key: "id"}];
}
'''


def project(tmp_path, elements):
    (tmp_path / 'schema').mkdir()
    (tmp_path / 'schema' / 'config.proto').write_text(SCHEMA, encoding='utf-8')
    data = tmp_path / 'data'
    data.mkdir()
    (data / 'elements.json').write_text(json.dumps(elements, ensure_ascii=False), encoding='utf-8')
    (data / 'orders.json').write_text('[{"id": 1, "element": 2}]', encoding='utf-8')
    return tmp_path


def test_build_writes_bundles_manifest_and_csharp(tmp_path):
    root = project(tmp_path, [{'id': 1, 'name': '苹果', 'price': '30'}, {'id': 2, 'name': 'pear', 'price': '40'}])
    r = server_config.build(root / 'schema', 'sample.config.v1.Bundle', root / 'data', root / 'out', csharp_out=root / 'cs')
    assert r['status'] == 'ok', r
    man = r['manifest']
    assert man['tables']['elements']['rows'] == 2 and man['clientVersion'] != man['serverVersion']
    assert (root / 'out' / 'client.bundle').is_file() and (root / 'out' / 'server.bundle').is_file()
    assert any(p.suffix == '.cs' for p in (root / 'cs').iterdir())


def test_build_reports_broken_references(tmp_path):
    root = project(tmp_path, [{'id': 1, 'name': 'apple', 'price': '30'}])
    r = server_config.build(root / 'schema', 'sample.config.v1.Bundle', root / 'data', root / 'out')
    assert r['status'] == 'failed' and 'is not a key of elements' in r['report']


def test_workbook_round_trip_keeps_types(tmp_path):
    data = tmp_path / 'data'
    data.mkdir()
    rows = [{'id': 1, 'name': '苹果', 'price': '30', 'tags': ['a', 'b'], 'on': True}, {'id': 2, 'name': 'pear', 'price': '40.5'}]
    (data / 'elements.json').write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    book = tmp_path / 'config.xlsx'
    assert server_config.excel_export(data, book)['tables'] == ['elements']
    back = tmp_path / 'back'
    server_config.excel_import(book, back)
    assert json.loads((back / 'elements.json').read_text(encoding='utf-8')) == rows


def test_unity_client_installs_package_and_locked_libraries_once(tmp_path, monkeypatch):
    from grea.development import server_config as sc
    import grea.host.provider_tools as pt
    project = tmp_path / 'Unity'
    (project / 'Assets').mkdir(parents=True)
    (project / 'Packages').mkdir()
    fake = tmp_path / 'lib'
    fake.mkdir()
    for name in ('Google.Protobuf.dll', 'System.Runtime.CompilerServices.Unsafe.dll'):
        (fake / name).write_bytes(b'dll')
    monkeypatch.setattr(pt, 'resolve', lambda tool: fake / ('Google.Protobuf.dll' if 'protobuf' in tool else 'System.Runtime.CompilerServices.Unsafe.dll'))
    existing = project / 'Packages' / 'com.other' / 'System.Runtime.CompilerServices.Unsafe.dll'
    existing.parent.mkdir()
    existing.write_bytes(b'other')
    r = sc.unity_client(project)
    assert r['installed'] == ['Google.Protobuf.dll']
    assert r['alreadyPresent'][0]['library'] == 'System.Runtime.CompilerServices.Unsafe.dll'
    assert (project / 'Packages/com.grea.server-client/Runtime/GreaClient.cs').is_file()
    assert (project / 'Assets/Plugins/GreaServerClient/Google.Protobuf.dll').is_file()
