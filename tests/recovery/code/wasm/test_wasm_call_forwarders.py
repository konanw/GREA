from grea.recovery.code.wasm.wasm_call_forwarders import identify


def test_forwarding_requires_original_argument_order_and_no_other_effects():
    assert identify(bytes.fromhex('00200041071112000f0b'),1)==('indirect',7,18)
    assert identify(bytes.fromhex('002000200110070b'),2)==('direct',7,0)
    for b in ['002001200010070b','002000410010070b','002000100741010b','01017f200010070b']:
        assert identify(bytes.fromhex(b),2) is None
