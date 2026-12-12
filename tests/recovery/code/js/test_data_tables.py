"""Batch 4: data tables of published namespaces become typed C# classes shaped like the source classes."""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from grea.recovery.code.js import data_tables

SOURCE = (
    '!function(){var ns,hidden;'
    '!function(e){'
    'var a=function(){function e(){this.id=0,this.title="",this.lock=1,this.parts=[];}'
    'return e.getById=function(t){return e.map.get(t);},e.decode=function(t,i){for(var n in i||(e.list.length=0,'
    'e.map.clear()),t){var o=t[n],r=e.map.get(o.id),a=r||new e();Object.assign(a,o),r||(e.list.push(a),e.map.set(a.id,a));}},'
    'e.link=function(){for(var t=0;t<e.list.length;t++)e.list[t].parts=[];},'
    'e.list=[],e.map=new Map(),e;}();e.Item=a;'
    'var b=function(){function e(){this.rate=2.5,this.names=new Map();}return e.decode=function(t,i){for(var n in!i&&'
    '(e.config=new e()),t)e.config[n]=t[n];},e;}();e.Settings=b;'
    'var c=function(){function e(){this.key="",this.level=0;}return e.getByID=function(t){return e.map.get(t);},'
    'e.decode=function(t,i){for(var n in i||(e.list.length=0,e.map.clear(),e.sheetMap.clear()),t){var o=t[n],'
    'a=new e();Object.assign(a,o),e.list.push(a),e.map.set(a.key,a);}},e.list=[],e.map=new Map(),e.sheetMap=new Map(),e;}();'
    'e.Sheet=c;'
    'var d=function(){function e(){this.type=Kind.A;}return e.getById=function(t){return e.map.get(t);},'
    'e.decode=function(t){for(var n in t){var a=new e();Object.assign(a,t[n]),e.list.push(a),e.map.set(a.type,a);}},'
    'e.list=[],e.map=new Map(),e;}();e.ByKind=d;'
    '}(ns||(ns={}));'
    '!function(e){var x=function(){function e(){this.id=0;}return e.decode=function(t){},e;}();e.Other=x;}(hidden||(hidden={}));'
    'window.config=ns;}();'
)


FRAMEWORK = Path(__file__).parents[4] / 'tools/unity/framework/packages/com.grea.framework/Runtime/Game/Contracts'


def framework(out):
    """The framework sources the keyed tables build on."""
    for name in ('Json.cs', 'ConfigTables.cs'):
        (out / name).write_bytes((FRAMEWORK / name).read_bytes())


@pytest.fixture
def found(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(SOURCE)
    return data_tables.tables(path)


def test_tables_of_published_namespaces_are_recognized_by_shape(found):
    tables, gaps = found
    by = {t['name']: t for t in tables}
    assert set(by) == {'Item', 'Settings', 'Sheet'} and {t['namespace'] for t in tables} == {'config'}
    item = by['Item']
    assert item['kind'] == 'keyed' and item['key'] == 'id' and item['lookups'] == ['getById'] and not item['sheets']
    assert [(f['name'], f['type']) for f in item['fields']] == [('id', 'double'), ('title', 'string'), ('lock', 'double'), ('parts', 'value')]
    assert by['Settings']['kind'] == 'single' and [f['type'] for f in by['Settings']['fields']] == ['double', 'value']
    # Sheet groups stay in the host; the flat list, map and its own lookup name move.
    assert by['Sheet']['sheets'] and by['Sheet']['lookups'] == ['getByID'] and by['Sheet']['key'] == 'key'
    # A key from an expression has no proven type; an unpublished namespace is not data.
    assert [{k: v for k, v in g.items() if k != 'classStart'} for g in gaps] == \
        [dict(namespace='config', name='ByKind', reason='key field is not a declared number or string')]
    # The framework reads Item and Settings with the source decode's own template; Sheet's decode is no template.
    assert by['Item']['fill'] == dict(form='flat', keyField='id', transforms=[])
    assert by['Settings']['fill'] == dict(form='single', keyField=None, transforms=[])
    assert by['Sheet']['fillGap'] == 'decode is not a template ConfigTables reads'


def test_generated_classes_keep_source_names_and_compile(found, tmp_path):
    tables, _ = found
    writes = data_tables.files(tables)
    item = writes[data_tables.DATA_PREFIX + 'config/Item.cs'].decode()
    assert 'namespace Grea.Gameplay.Data.config' in item
    assert 'public double @lock = 1.0;' in item and 'public object parts;' in item and 'public string title = "";' in item
    # Records live in the framework's keyed table; a repeated key finds the last record, as the source map.set does.
    assert ('public static readonly KeyedTable<double, Item> Table =\n'
            '            new KeyedTable<double, Item>("config.Item", record => record.id, DuplicateKeys.KeepLast);') in item
    assert 'public static readonly IReadOnlyList<Item> list = Table.Records;' in item and ' map' not in item
    assert 'public static Item getById(double id) => Table.Get(id);' in item
    assert 'public static Settings config;' in writes[data_tables.DATA_PREFIX + 'config/Settings.cs'].decode()
    assert 'public static Sheet getByID(string id)' in writes[data_tables.DATA_PREFIX + 'config/Sheet.cs'].decode()
    asmdef = json.loads(writes[data_tables.DATA_PREFIX + data_tables.DATA_ASSEMBLY + '.asmdef'])
    assert asmdef['references'] == ['Grea.Game.Contracts']
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    for path, data in writes.items():
        if path.endswith('.cs'):
            (out / Path(path).name).write_bytes(data)
    framework(out)
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


VALUES_STUB = (
    'namespace Ns { public static class Values { public static dynamic Index(object v, object k) => null;'
    ' public static dynamic Length(object v) => 0; public static double ToNumber(object v) => 0;'
    ' public static bool IsNullish(object v) => v == null; public static bool IsUndefined(object v) => false; } }')


def draft(offset):
    return (f'x = /* source-function:method@{offset} */ ((dynamic)new HostFunction(2, (dynamic r1, object[] a2, '
            'HostFunction f3) => {\n    work();\nreturn Undefined;\n}, true));\n')


def test_each_decode_also_rebuilds_its_csharp_table(tmp_path):
    raw = SOURCE.encode()
    # The drafts mark a method at its assignment `e.decode=`; the unpublished namespace has a decode too.
    offsets = [m.start() for m in __import__('re').finditer(rb'e\.(?:decode|link)=', raw)]
    writes = {f'Assets/Game/Scripts/SourcePackage/Generated/Modules/M{i}.cs': draft(o).encode() for i, o in enumerate(offsets)}
    writes['Assets/Game/Scripts/SourcePackage/GreaRecovery.SourcePackage.asmdef'] = b'{"name": "GreaRecovery.SourcePackage"}'
    tables, gaps, dispatchers = data_tables.lower(writes, raw, 'Ns.Values')
    assert dispatchers == []
    assert {t['name'] for t in tables} == {'Item', 'Settings', 'Sheet'}
    wrapped = [p for p, data in writes.items() if b'DataTableMirror' in data and p.endswith('.cs') and 'Modules' in p]
    # Item's link step rewrites records after decode, so the C# table is rebuilt after it as well.
    assert len(wrapped) == 4 and [w[0] for w in next(t for t in tables if t['name'] == 'Item')['writers']] == ['decode', 'link']
    text = writes['Assets/Game/Scripts/SourcePackage/Generated/Modules/M0.cs'].decode()
    assert '=> {\ntry {\n    work();\nreturn Undefined;\n} finally { global::Grea.DataTableMirror.config_Item(r1); }\n}, true));' in text
    mirror = writes[data_tables.MIRROR].decode()
    assert 'record.@lock = Number(Ns.Values.Index(source, "lock"), record.@lock, "config.Item.lock");' in mirror
    assert 'record.parts = (object)Ns.Values.Index(source, "parts");' in mirror
    assert 'global::Grea.Gameplay.Data.config.Item.Table.Clear();' in mirror
    assert 'global::Grea.Gameplay.Data.config.Item.Table.Add(Copy_config_Item((object)Ns.Values.Index(list, i)));' in mirror
    # The mirror fills each table's KeyedTable: Unity needs the framework assembly referenced directly as well.
    assert json.loads(writes['Assets/Game/Scripts/SourcePackage/GreaRecovery.SourcePackage.asmdef'])['references'] == \
        [data_tables.DATA_ASSEMBLY, 'Grea.Game.Contracts']
    report = data_tables.report(tables, gaps)
    assert report['counts'] == dict(tables=3, gaps=1, fields=8, typedFields=6, fills=2)
    # A table whose decode the drafts do not contain fails the export rather than leaving the C# table empty.
    with __import__('pytest').raises(ValueError, match='lack the decode'):
        data_tables.lower({}, raw, 'Ns.Values')
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    for path, data in data_tables.files(tables).items():
        if path.endswith('.cs'):
            (out / Path(path).name).write_bytes(data)
    framework(out)
    (out / 'Mirror.cs').write_text(mirror)
    (out / 'Stub.cs').write_text(VALUES_STUB)
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'build', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:]


DISPATCH = (
    '!function(){var ns;'
    '!function(e){'
    'var f=function f(e,t,i){return e;};'
    'var a=function(){function e(){this.id=0,this.title="",this.parts=[],this.content=new Map();}'
    'return e.getById=function(t){return e.map.get(t);},e.decode=function(t,i){for(var n in i||(e.list.length=0,e.map.clear()),t)'
    '{var o=t[n],r=e.map.get(o.id),a=r||new e();Object.assign(a,o),o.content&&(a.content=f(o.content,[1],0)),'
    'r||(e.list.push(a),e.map.set(a.id,a));}},e.link=function(){},e.list=[],e.map=new Map(),e;}();e.Item=a;'
    'var b=function(){function e(){this.rate=2.5,this.name="";}return e.decode=function(t,i){for(var n in!i&&'
    '(e.config=new e()),t)e.config[n]=t[n];},e;}();e.Settings=b;'
    'var c=function(){function e(){this.stage=0,this.label="";}return e.getById=function(t){return e.map.get(t);},'
    'e.decode=function(t,i){for(var n in i||(e.list.length=0,e.map.clear(),e.sheetMap.clear(),e.sheetList.clear()),t)'
    '{var o=n,r=e.sheetList.get(o)||[],a=e.sheetMap.get(o)||new Map();for(var s in e.sheetList.set(o,r),'
    'e.sheetMap.set(o,a),t[n]){var l=t[n][s],c=e.map.get(l.stage),d=c||new e();Object.assign(d,l),'
    'c||(e.list.push(d),e.map.set(d.stage,d),r.push(d),a.set(d.stage,d));}}},'
    'e.list=[],e.map=new Map(),e.sheetMap=new Map(),e.sheetList=new Map(),e;}();e.Stage=c;'
    'var d=function(){function e(){this.type=Kind.A;}return e.getById=function(t){return e.map.get(t);},'
    'e.decode=function(t){for(var n in t){var a=new e();Object.assign(a,t[n]),e.list.push(a),e.map.set(a.type,a);}},'
    'e.list=[],e.map=new Map(),e;}();e.ByKind=d;'
    'e.decodeConfig=function(e,t){for(var i in void 0===t&&(t=!1),e)"Item"===i&&a.decode(e[i],t),'
    '"Settings"===i&&b.decode(e[i],t),"stages"===i&&c.decode(e[i],t),"kinds"===i&&d.decode(e[i],t);a.link();};'
    '}(ns||(ns={}));'
    'window.config=ns;config.decodeConfig(bon.decode(buffer));}();'
)

PROGRAM = r"""using System; using System.Collections.Generic; using Grea.Game.Contracts; using Grea.Gameplay.Data.config;
public static class Program
{
    static object Read(JsonObject doc, string key) => doc.TryGet(key, out var value) ? value : null;
    public static void Main()
    {
        var tables = DecodeConfigTables.Register(new ConfigTables());
        var doc = (JsonObject)Json.Parse("{\"Item\":[{\"id\":1,\"title\":\"a\",\"parts\":[1],\"content\":{\"x\":1}},{\"id\":2,\"title\":5}," +
            "{\"id\":1,\"title\":\"b\"}],\"Settings\":{\"rate\":4},\"stages\":{\"s1\":[{\"stage\":3,\"label\":\"x\"}]," +
            "\"s2\":{\"k\":{\"stage\":3,\"label\":\"y\"},\"j\":{\"stage\":4}}},\"kinds\":[]}");
        Console.WriteLine("missing:" + string.Join(",", tables.LoadDocuments(key => Read(doc, key))));
        Console.WriteLine(Item.list.Count + " " + Item.getById(1).title + " [" + Item.getById(2).title + "] " + ((List<object>)Item.getById(1).parts).Count +
                          " " + ((List<object>)Item.getById(2).parts).Count + " " + (Item.getById(2).content == null) + " " + string.Join(",", DecodeConfigTables.Initials));
        Console.WriteLine(string.Join("|", DecodeConfigTables.Mismatches) + " / " + string.Join("|", DecodeConfigTables.Untransformed) + " / " +
                          string.Join(",", DecodeConfigTables.HostKeys) + " / " + string.Join(",", DecodeConfigTables.After));
        Console.WriteLine(Settings.config.rate + " [" + Settings.config.name + "]");
        Console.WriteLine(string.Join(",", DecodeConfigTables.StageSheets.Sheets) + " " + DecodeConfigTables.StageSheets.RecordsOf("s1").Count + " " +
                          Stage.getById(3).label + " " + DecodeConfigTables.StageSheets.RecordsOf("s2").Count);
        var lang = (JsonObject)Json.Parse("{\"Settings\":{\"name\":\"zh\"},\"Item\":[{\"id\":2,\"title\":\"B\"}]}");
        Console.WriteLine("missing:" + string.Join(",", tables.LoadDocuments(key => Read(lang, key), merge: true)));
        Console.WriteLine(Settings.config.rate + " " + Settings.config.name + " " + Item.list.Count + " " + Item.getById(2).title + " " + Stage.list.Count);
    }
}
"""


def test_a_dispatcher_becomes_framework_registrations_that_read_documents_as_the_source_decodes(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(DISPATCH)
    raw = DISPATCH.encode()
    scanned = data_tables.exports(path)
    tables, gaps = data_tables.tables(path, found=scanned)
    by = {t['name']: t for t in tables}
    assert by['Item']['fill'] == dict(form='flat', keyField='id', transforms=[dict(field='content', expression='f(o.content,[1],0)')])
    assert by['Stage']['fill'] == dict(form='sheets', keyField='stage', transforms=[])
    (group,) = data_tables.dispatch(scanned, tables, gaps, raw)
    assert (group['namespace'], group['dispatcher'], group['spec']) == ('config', 'decodeConfig', True)
    assert [(k['key'], k['table']) for k in group['keys']] == [('Item', 'Item'), ('Settings', 'Settings'), ('stages', 'Stage'), ('kinds', None)]
    assert group['keys'][3]['reason'] == 'table stays in the host: key field is not a declared number or string'
    assert group['after'] == [dict(method='link', className='Item', table=True)]
    # The call site that hands the dispatcher its decoded document.
    assert [(raw[c['offset']:c['offset'] + 20], c['argument']) for c in group['callSites']] == [(b'config.decodeConfig(', 'bon.decode(buffer)')]
    writes = data_tables.files(tables, [group])
    spec = writes[data_tables.DATA_PREFIX + 'config/DecodeConfigTables.cs'].decode()
    assert 'tables.Keyed("Item", Item.Table, "id", Fill_Item);' in spec
    assert 'tables.Single<Settings>("Settings", () => Settings.config, value => Settings.config = value, Fill_Settings);' in spec
    assert 'tables.Keyed("stages", Stage.Table, "stage", Fill_Stage, StageSheets);' in spec
    assert '// Source: f(o.content,[1],0)\n        static partial void Transform_Item_content(ref object value, ref bool done);' in spec
    assert '// Source constructor: new Map()\n        static partial void Initial_Item_content(ref object value);' in spec
    report = data_tables.report(tables, gaps, [group])
    assert report['dispatchers'][0]['counts'] == dict(keys=4, registered=3, transforms=1, initials=1)
    assert report['dispatchers'][0]['initials'] == {'config.Item.content': 'new Map()'}
    assert report['dispatchers'][0]['transformKinds'] == {'f(X,[1],0)': 1}
    assert report['dispatchers'][0]['spec'] == data_tables.DATA_PREFIX + 'config/DecodeConfigTables.cs'
    dotnet = shutil.which('dotnet')
    if not dotnet:
        pytest.skip('dotnet SDK unavailable')
    out = Path(tempfile.mkdtemp(dir=tmp_path))
    for name, data in writes.items():
        if name.endswith('.cs'):
            (out / Path(name).name).write_bytes(data)
    framework(out)
    (out / 'Program.cs').write_text(PROGRAM)
    (out / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
                                      '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
    result = subprocess.run([dotnet, 'run', '--project', str(out / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(out / 'NuGet.Config')],
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
    assert result.stdout.splitlines()[-7:] == [
        'missing:',
        # A repeated key updates the first record in place; a number where the source declares a string keeps the default.
        # A new record starts with the constructor's empty array; `new Map()` waits for its Initial_ method.
        '2 b [] 1 0 True config.Item.content',
        'config.Item.title: Double / config.Item.content / kinds / config.Item.link',
        '4 []',
        # The first sheet that brings a key keeps the record; a later sheet updates it.
        's1,s2 1 y 1',
        # A merging load updates and adds; tables without a document keep their records.
        'missing:stages',
        '4 zh 2 B 2',
    ]
