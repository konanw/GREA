from grea.recovery.code.wasm.wasm_call_forwarders import identify


def test_parameterless_getter_forwards_only_the_original_managed_call():
    from grea.recovery.code.wasm.wasm_call_forwarders import private_getter_call
    assert private_getter_call(bytes.fromhex('00410010070f0b'))==('direct',7,0)
    assert private_getter_call(bytes.fromhex('00410041071102000b'))==('indirect',7,2)
    for body in ('00410110070b','004100100710080b','00410041071102010b','0041001007450b','00200010070b'):
        assert private_getter_call(bytes.fromhex(body)) is None


def test_lazy_reference_reader_reloads_the_same_guarded_field_after_allocation():
    from grea.recovery.code.wasm.wasm_call_forwarders import lazy_reference_source

    guard = [(0x41, 64), (0x28, 2, 0), (0x10, 11)]
    fields = [*guard[:2], (0x28, 2, 92)]
    load = (0x28, 2, 4)
    allocate = [(0x41, 80), (0x28, 2, 0), (0x10, 12), (0x21, 0)]
    on_null = [*allocate, *guard, *fields, (0x20, 0), (0x36, 2, 4)]
    nodes = [*guard, *fields, load, (0x45,), (0x04, on_null, []), *guard, *fields, load]

    def prove(rows, allow_allocation=True):
        return lazy_reference_source(rows, lambda address, fn: (address, fn) if (address, fn)==(64, 11) else None,
                                     lambda address, fn: (address, fn)
                                     if allow_allocation and (address, fn)==(80, 12) else None)

    assert prove(nodes+[(0x0f,)]) == dict(address=64, fieldOffset=4, classInitialization=(64,11),
                                            allocation=(80,12))
    assert prove([*guard, (0x41,0), (0x10,15)]) == dict(forwarded=15, classInitialization=(64,11))
    assert prove(nodes, allow_allocation=False) is None
    assert prove(nodes[:-1]+[(0x28,2,8)]) is None
    assert prove(nodes[:8]+[(0x04, on_null[:-1]+[(0x36,2,8)], [])]+nodes[9:]) is None


def test_forwarding_requires_original_argument_order_and_no_other_effects():
    assert identify(bytes.fromhex('00200041071112000f0b'),1)==('indirect',7,18)
    assert identify(bytes.fromhex('002000200110070b'),2)==('direct',7,0)
    for b in ['002001200010070b','002000410010070b','002000100741010b','01017f200010070b']:
        assert identify(bytes.fromhex(b),2) is None


def test_static_extern_wrapper_names_the_import_it_forwards_to():
    from grea.recovery.code.wasm.wasm_call_forwarders import identify_import
    body = lambda text: bytes.fromhex('00' + text + '0b')
    imported = {110: dict(module='a', name='cb')}
    assert identify_import(body('106e'), 0, imported) == ('direct', 110, 0)
    assert identify_import(body('106e0f'), 0, imported) == ('direct', 110, 0)
    assert identify_import(body('20002001106e'), 2, imported) == ('direct', 110, 0)
    # A defined function, reordered or dropped arguments, marshalling and result changes are other wrappers.
    assert identify_import(body('1070'), 0, imported) is None
    assert identify_import(body('20012000106e'), 2, imported) is None
    assert identify_import(body('2000106e'), 2, imported) is None
    assert identify_import(body('20001007106e'), 1, imported) is None
    assert identify_import(body('106e410047'), 0, imported) is None
    assert identify_import(bytes.fromhex('01017f' + '106e' + '0b'), 0, imported) is None
    assert identify_import(body('106e'), 9, imported) is None


def test_a_parameterless_body_is_a_forwarder_only_for_an_internal_call_stub():
    stub = bytes.fromhex('0041c8fe161111000f0b')
    assert identify(stub, 0) is None
    assert identify(stub, 0, allow_empty=True) == ('indirect', 376648, 17)
    assert identify(bytes.fromhex('0010070b'), 0, allow_empty=True) == ('direct', 7, 0)
    # Anything besides the one call is refused.
    assert identify(bytes.fromhex('00410010070b'), 0, allow_empty=True) is None
    assert identify(bytes.fromhex('001007450b'), 0, allow_empty=True) is None
