"""Fixed compiler references gate the original types and members selected by the lifter."""
import hashlib
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace

import pytest

from dotnet_sdk import describe, run_compiler
from features.code.test_corpus_closure import library, toolchain
from grea.development.csharp import build_roslyn_tool
from grea.recovery.code.wasm.provider_reference import ProviderReferences, TOOL, inventory
from grea.recovery.code.wasm.wasm_state_ir import lower

VOID = dict(identity='void', type='void', storage='void')
INT = dict(identity='int', type='int', storage='int')
REFERENCE = dict(identity='18:0', type='Vendor.Endpoint', storage='reference', typeDefinitionIndex=0)


def source(index, *, pointer=False, instance_send=False, global_owner=False):
    names = {0: ('Vendor', 'Endpoint'), 1: ('Vendor', 'Callback')}
    if global_owner:
        names[0] = ('', 'Endpoint')
    kinds = (18, 18, 18, 18, 1, 8, 28, 24, 15)
    spellings = ('Vendor.Endpoint', 'Vendor.Callback', 'System.MulticastDelegate',
                 'object', 'void', 'int', 'object', 'IntPtr', 'void*')
    values = [dict(typeKind=kind, name=name, byRef=False) for kind, name in zip(kinds, spellings)]
    values[0].update(typeDefinitionIndex=0, name='Endpoint' if global_owner else 'Vendor.Endpoint')
    values[1]['typeDefinitionIndex'] = 1
    values[8]['element'] = values[4]
    for definition, name in enumerate(('Consumer', 'Sibling', 'Child', 'Unrelated'), 2):
        names[definition] = ('', name)
        values.append(dict(typeKind=18, name=name, typeDefinitionIndex=definition, byRef=False))
    resolver = SimpleNamespace(names=names, registered_type=values.__getitem__)
    raw = bytearray(256)
    struct.pack_into('<II', raw, 8 + 10 * 8, 136, 5 * 12)
    for n, type_index in enumerate((5, 5, 6, 7, 8 if pointer else 5)):
        struct.pack_into('<i', raw, 136 + n * 12 + 8, type_index)
    types = [dict(flags=1, parentTypeIndex=3, byvalTypeIndex=0, methodStart=0, methodCount=2),
             dict(flags=1, parentTypeIndex=2, byvalTypeIndex=1, methodStart=2, methodCount=2)]
    types += [dict(parentTypeIndex=parent) for parent in (0, 0, 9, -1)]
    methods = [dict(index=i, name=name, declaringType=owner, parameterStart=start, parameterCount=count,
                    returnTypeIndex=4, genericContainerIndex=-1, flags=flags)
               for i, (name, owner, start, count, flags) in enumerate((
                   ('.ctor', 0, 0, 1, 0x1806), ('Send', 0, 1, 1, 6 if instance_send else 0x16),
                   ('.ctor', 1, 2, 2, 0x1806), ('Invoke', 1, 4, 1, 0x46),
                   ('OnMessage', 2, 4, 1, 0x16), ('Before', 2, 0, 0, 0x16)))]
    return ProviderReferences(index, raw, dict(types=types, methods=methods), resolver)


@pytest.fixture(scope='module')
def compiled_surfaces(tmp_path_factory):
    root = tmp_path_factory.mktemp('provider-references')
    tools, references = toolchain()
    fixture = {
        'present': 'public class Endpoint { public Endpoint(int port) {} public static void Send(int n) {} }'
                   'public delegate void Callback(int value);',
        'missing_type': 'public class Another {}',
        'missing_member': 'public class Endpoint { public Endpoint(int port) {} }',
        'wrong_overload': 'public class Endpoint { public Endpoint(long port) {} public static void Send(long n) {} }',
        'wrong_result': 'public class Endpoint { public Endpoint(int port) {} public static long Send(int n) => 0; }',
        'wrong_delegate': 'public delegate void Callback(long value);',
        'wrong_kind': 'public class Callback {}',
        'pointer': 'public unsafe delegate void Callback(void* value);',
        'protected': 'public class Endpoint { protected void Send(int n) {} }',
    }
    temp, binary, identity = build_roslyn_tool(TOOL.read_text(), TOOL.name)
    def run_tool(text, request):
        subprocess.run([identity['dotnet'], str(binary), str(request)], capture_output=True, check=True, timeout=120)
    def pin(path):
        return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    try:
        surfaces = {}
        dlls = {}
        for name, code in fixture.items():
            if name == 'pointer':
                directory = root/name
                directory.mkdir()
                source_path = directory/'Provider.cs'
                source_path.write_text('namespace Vendor { '+code+' }')
                dll = directory/'Provider.dll'
                done = run_compiler([tools['dotnet'], tools['compiler'], '-nologo', '-target:library', '-unsafe',
                                     '-out:'+str(dll), *['-r:'+str(r) for r in references], str(source_path)], timeout=120)
                assert done.returncode == 0, describe(done)
            else:
                dll = library(tools, references, root/name, 'Provider', 'namespace Vendor { '+code+' }')
            policy = SimpleNamespace(names={0:('Vendor','Endpoint'),1:('Vendor','Callback')},
                                     provider_owners={0:('Provider', True),1:('Original', False)})
            surfaces[name] = inventory(root, [pin(p) for p in [*references, dll]], policy, run_tool)
            dlls[name] = dll
        global_type = library(tools, references, root/'global', 'Provider',
                              fixture['present'] + '\nnamespace Vendor { public class Endpoint {} }')
        renamed = global_type.with_name('Renamed.dll')
        global_type.rename(renamed)
        policy = SimpleNamespace(names={0: ('', 'Endpoint')}, provider_owners={0: ('Provider', True)})
        surfaces['global'] = inventory(root, [pin(p) for p in [*references, renamed]], policy, run_tool)
        surfaces['namespace_only'] = inventory(root, [pin(p) for p in [*references, dlls['present']]], policy, run_tool)
        policy = SimpleNamespace(names={0: ('Vendor', 'Endpoint'), 1: ('Vendor', 'Callback'), 6: ('Vendor', 'Code')},
                                 provider_owners={0: ('Provider', True), 1: ('Original', True), 6: ('Provider', True)})
        closure_dll = library(tools, references, root/'declarations', 'Provider',
                              'namespace Vendor { '+fixture['present']+' public enum Code { Ready } }')
        # An original context can lack a loadable core library. The declaration
        # renderer still has the CLI primitive and enum base identities.
        declaration_context = [pin(p) for p in references if p.name == 'System.Console.dll']
        profile = dict(assemblies=[pin(closure_dll)], references=declaration_context)
        surfaces['closure'] = inventory(root, [pin(p) for p in references], policy, run_tool, profile)
        replacement = library(tools, references, root/'binary', 'Replacement',
                              'namespace Vendor { '+fixture['wrong_overload']+' }')
        surfaces['binary_over_closure'] = inventory(root, [pin(p) for p in [*references, replacement]], policy, run_tool, profile)
        yield surfaces
    finally:
        temp.cleanup()


def lift(check, action, *, partial=False, target_owner='Vendor.Endpoint'):
    owner = 1 if action == 'delegate' else 0
    constructor = dict(metadataMethodIndex=0, name='.ctor', owner='Vendor.Endpoint', static=False,
                       parameters=[INT], result=VOID, evidence={}, constructor=True,
                       receiverIdentity='18:0', receiverTypeIndex=0)
    target = dict(metadataMethodIndex=1, name='Send', owner=target_owner, static=True,
                  parameters=[INT], result=VOID, evidence={})
    before = dict(target, metadataMethodIndex=5, name='Before', owner='Consumer', parameters=[])
    calls = {('direct', 6, 0): target, ('direct', 4, 0): before}
    sigs = {4: dict(params=[127], results=[]), 6: dict(params=[127,127], results=[])}
    result = VOID
    if action == 'construct':
        calls[('direct', 6, 0)] = constructor
        result = REFERENCE
        body = '01017f 4164 280200 1005 2201 4102 4100 1006 2001 0b'
    elif action == 'delegate':
        ctor = dict(constructor, metadataMethodIndex=2, owner='Vendor.Callback',
                    receiverIdentity='18:1', receiverTypeIndex=1, delegateConstructor=True,
                    parameters=[dict(identity='object', storage='reference', type='object'),
                                dict(identity='method-pointer', storage='method-pointer', type='System.IntPtr')])
        calls[('direct', 6, 0)] = ctor
        result = dict(REFERENCE, identity='18:1', type='Vendor.Callback', typeDefinitionIndex=1)
        body = '01017f 4164 280200 1005 2201 4100 4120 280200 4100 1006 2001 0b'
    else:
        body = '00 4100 1004 4102 4100 1006 0b'
    # 0x64 as signed LEB is -28, which is also the synthetic metadata address.
    types = {-28: dict(kind='type-info', type=dict(name=result['type'] if owner else 'Vendor.Endpoint',
                                                   typeDefinitionIndex=owner)),
             32: dict(kind='method-definition', metadataMethodIndex=4)}
    group = dict(metadataMethodIndex=4, owner='Consumer', name='OnMessage', static=True, declaringType=2)
    return lower(bytes.fromhex(body), {}, [], result, static=True, object_abi=True, calls=calls,
                 resolve_usage=types.__getitem__, method_group=lambda _:group,
                 allocation_facts=lambda _:dict(valueType=False, abstract=False, generic=False),
                 allocators={('direct',5,0):dict(sourceHelper={})}, owner_index=2,
                 target_unavailable=check, diagnostic=partial, partial=partial,
                 function_signature=sigs.get)


@pytest.mark.parametrize(('action','expected'), [
    ('construct', 'new Vendor.Endpoint('), ('call', 'Vendor.Endpoint.@Send('),
    ('delegate', 'new Vendor.Callback(Consumer.@OnMessage)'),
])
def test_fixed_reference_shape_allows_emission(compiled_surfaces, action, expected):
    assert expected in lift(source(compiled_surfaces['present']), action)['source']


@pytest.mark.parametrize(('variant','action','reason'), [
    ('missing_type', 'construct', 'provider_surface_missing_type'),
    ('missing_member', 'call', 'provider_surface_missing_member'),
    ('wrong_overload', 'construct', 'provider_surface_member_signature'),
    ('wrong_overload', 'call', 'provider_surface_member_signature'),
    ('wrong_result', 'call', 'provider_surface_member_signature'),
    ('wrong_delegate', 'delegate', 'provider_surface_delegate_signature'),
    ('wrong_kind', 'delegate', 'provider_surface_type_kind'),
])
def test_unavailable_surface_stops_the_emitter(compiled_surfaces, variant, action, reason):
    check = source(compiled_surfaces[variant])
    with pytest.raises(ValueError, match=reason):
        lift(check, action)
    if action == 'call':
        body = lift(check, action, partial=True)
        assert body['kind'] == 'partial-object-ir'
        assert 'Consumer.@Before()' in body['source'] and 'Vendor.Endpoint.@Send' not in body['source']
        assert any(gap['root'] and gap['reason'].startswith(reason) for gap in body['gaps'])


def test_matching_pointer_delegate_uses_a_local_unsafe_context(compiled_surfaces):
    check = source(compiled_surfaces['pointer'], pointer=True)
    body = lift(check, 'delegate')['source']
    assert 'unsafe {' in body and 'new Vendor.Callback(Consumer.@OnMessage)' in body
    assert ' = greaObject' in body and 'return greaStateValue' in body


def test_global_provider_metadata_name_is_exact(compiled_surfaces):
    exact = source(compiled_surfaces['global'], global_owner=True)
    assert exact.index[0]['surface']['assembly'] == 'Provider'
    assert 'Endpoint.@Send(' in lift(exact, 'call', target_owner='Endpoint')['source']
    same_short_name = source(compiled_surfaces['namespace_only'], global_owner=True)
    with pytest.raises(ValueError, match='provider_surface_missing_type'):
        lift(same_short_name, 'call', target_owner='Endpoint')


def test_exact_closure_declaration_can_supply_a_missing_provider(compiled_surfaces):
    check = source(compiled_surfaces['closure'])
    assert check.index[0]['surface']['declarationOnly']
    assert check.index[6]['surface']['kind'] == 'Enum'
    assert 'Vendor.Endpoint.@Send(' in lift(check, 'call')['source']
    # A matching full type name in the wrong declaration assembly is insufficient.
    assert check.type_reason(1).startswith('provider_surface_missing_type')
    binary = source(compiled_surfaces['binary_over_closure'])
    assert not binary.index[0]['surface']['declarationOnly']
    with pytest.raises(ValueError, match='provider_surface_member_signature'):
        lift(binary, 'call')


@pytest.mark.parametrize(('caller', 'receiver', 'qualifier', 'expected'), [
    (2, None, None, 'this.@Send'),
    (2, None, 'base', 'base.@Send'),
    (2, 4, None, '@other.@Send'),
    (2, 0, None, None),       # base-typed expression within a derived class
    (2, 3, None, None),       # sibling-typed expression within a derived class
    (2, None, 'cast', None),  # exact declaring-type qualifier inserted by the emitter
    (5, 0, None, None),       # caller outside the inheritance chain
])
def test_protected_provider_call_uses_the_emitted_receiver(compiled_surfaces, caller, receiver, qualifier, expected):
    check = source(compiled_surfaces['protected'], instance_send=True)
    names = {index: '.'.join(filter(None, parts)) for index, parts in check.resolver.names.items()}
    target = dict(metadataMethodIndex=1, name='Send', owner=names[0], static=False, parameters=[INT],
                  result=VOID, evidence={}, receiverIdentity='18:0', receiverTypeIndex=0)
    if qualifier:
        target['hiddenBaseCall'] = dict(base=qualifier == 'base', cast=qualifier == 'cast')
    parameters = [] if receiver is None else [dict(REFERENCE, name='other', type=names[receiver],
                                                     identity=f'18:{receiver}', typeDefinitionIndex=receiver)]
    body = bytes.fromhex('00 2000 4102 4100 1006 0b' if receiver is None else '00 2001 4102 4100 1006 0b')
    def emit():
        return lower(body, {}, parameters, VOID, object_abi=True, calls={('direct', 6, 0): target},
                     owner_type=names[caller], owner_index=caller, receiver_compatible=check.derives_from,
                     target_unavailable=check)
    if expected is None:
        with pytest.raises(ValueError, match='provider_surface_member_signature'):
            emit()
    else:
        result = emit()
        assert expected in result['source']
        assert result['stateIR']['operations'][-1]['providerAccess']['callerTypeIndex'] == caller
