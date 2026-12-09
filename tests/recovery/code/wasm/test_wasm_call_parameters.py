from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter


def test_hidden_parameter_must_be_dead_on_every_path():
    assert unused_entry_parameter(bytes.fromhex('0020000b'), 1)
    assert unused_entry_parameter(bytes.fromhex('004110210120010b'), 1)
    assert not unused_entry_parameter(bytes.fromhex('0020010b'), 1)
    assert not unused_entry_parameter(bytes.fromhex('0020000440411021010b20010b'), 1)
    # A body that only traps never reads the hidden argument.
    assert unused_entry_parameter(bytes.fromhex('00000b'), 1)
    # Undecodable bodies (here a 0xfc-prefixed instruction) stay conservatively live.
    assert not unused_entry_parameter(bytes.fromhex('00fc000b'), 1)
    assert not unused_entry_parameter(bytes.fromhex('002001210120010b'), 1)


def test_hidden_parameter_overwrite_after_metadata_guard_is_definite():
    assert unused_entry_parameter(bytes.fromhex('004100044041001a0b4100210120010f0b'),1)
    assert not unused_entry_parameter(bytes.fromhex('00024041000d00410021010b20010b'),1)


def test_hidden_parameter_loop_and_jump_proof_keeps_first_iteration_and_bypass_paths():
    # A store on every path to the read, including the first iteration.
    assert unused_entry_parameter(bytes.fromhex('0003404107210120011a41000d000b0b'),1)
    # A back-edge assignment cannot erase the first iteration's entry read.
    assert not unused_entry_parameter(bytes.fromhex('00034020011a4107210141000d000b0b'),1)
    # Jumping past the assignment leaves the entry argument live after the block.
    assert not unused_entry_parameter(bytes.fromhex('00024020000d00410721010b20011a0b'),1)
    assert unused_entry_parameter(bytes.fromhex('0002404107210120000d0020011a0b0b'),1)
    # A terminating branch contributes no input to the following merge.
    assert unused_entry_parameter(bytes.fromhex('00200004400f05410721010b024020011a0c000b0b'),1)
    assert not unused_entry_parameter(bytes.fromhex('0002400c0320011a0b0b'),1)


def test_shared_body_alias_requires_exact_identity_signature_and_no_memory_effects():
    import struct
    from grea.recovery.code.wasm.wasm_call_parameters import pure_static_alias
    md={'types':[{'namespace':'Game','genericContainerIndex':-1},{'namespace':'Other','genericContainerIndex':-1}], 'methods':[{'name':'Abs','declaringType':i,'flags':150,'genericContainerIndex':-1,'parameterStart':0,'parameterCount':1,'returnTypeIndex':5}for i in range(2)]}
    raw=struct.pack('<iii',0,0,5);body=bytes.fromhex('0020008b0b');row={'offset':0,'bytes':len(body),'functionIndex':9,'sha256':'a'*64};fn={1:(row,body,'b'*64),2:(row,body,'b'*64)}
    proof=pure_static_alias([(0,1),(1,2)],0,md,raw,0,12,fn)
    assert proof['selected']==(0,1) and proof['metadataMethodIndices']==[0,1]
    md['methods'][1]['name']='Different';assert pure_static_alias([(0,1),(1,2)],0,md,raw,0,12,fn)is None
    md['methods'][1]['name']='Abs';effect=bytes.fromhex('0020002802000b');row=dict(row,bytes=len(effect));fn={1:(row,effect,'b'*64),2:(row,effect,'b'*64)}
    assert pure_static_alias([(0,1),(1,2)],0,md,raw,0,12,fn)is None
