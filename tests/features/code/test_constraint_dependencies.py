from types import SimpleNamespace

from grea.recovery.code.wasm import constraint_dependencies as deps


def test_closed_operands_require_a_consumed_methodinfo():
    usage = dict(metadataMethodIndex=12, methodSpecIndex=30, kind='generic-method', token='token',
                 classArguments=[dict(typeKind=18)], methodArguments=[])
    source = dict(methodSpecIndex=30, methodInfoAddress=800, token='token')
    op = dict(kind='construct', metadataMethodIndex=12, source=source, instruction=5)

    def sites(*operations):
        return deps.closed_operands(dict(stateIR=dict(metadataInitializers=[dict(address=800, usage=usage)],
                                                      operations=operations)))

    assert sites(op) == sites(dict(op, kind='call')) == ((12, 30, 800, 5),)
    assert not sites()
    assert not sites(dict(op, source=dict(source, methodInfoAddress=804)), dict(op, metadataMethodIndex=13),
                     dict(op, source=dict(source, token='wrong')), dict(op, kind='class-initialization'))


def test_both_new_constraints_and_the_consumed_interface_slot_are_required(monkeypatch):
    methods = [dict(index=i, declaringType=0, genericContainerIndex=-1) for i in range(10)]
    methods[2].update(genericContainerIndex=7)
    methods[4].update(declaringType=1)
    md = dict(methods=methods, types=[dict(index=0), dict(index=1, byvalTypeIndex=35)])
    params = [dict(flags=16, position=0, constraintTypeIndices=[35])]
    monkeypatch.setattr(deps, 'method_parameters', lambda raw, m: params if m['index']==2 else [])
    monkeypatch.setattr(deps, 'type_parameters', lambda raw, t: params if t['index']==0 else [])
    arg = dict(typeKind=30, byRef=False, pinned=False, number=0, genericContainerIndex=7)
    keys = []

    def specification(site):
        keys.append(site)
        return ([], [arg]) if site==(3,10,None) else ([dict(typeKind=18, typeDefinitionIndex=6)], [])

    factories = SimpleNamespace(md=md, resolver=SimpleNamespace(raw_metadata=b''), activate={3},
                                specification=specification, constructor=lambda arg, component: 5)
    site = (4, 'interface', 2, 'token')
    producer = (3, 10, 'method-var:7:0', 1, 9, 12, site, None)
    contracts = deps.contract_sites([2], lambda i: [producer], factories)

    def dispatch(current_site, receiver):
        if current_site==site and receiver in (6,8):
            yield dict(implementation=receiver+1, receiverTypeIndex=receiver, declaration=4, slot=2)

    virtual = SimpleNamespace(implementations=dispatch)
    operands = lambda caller: [(0,20,800,13), (0,20,800,37)]
    targets = list(deps.closed_targets([1], operands, contracts, factories, virtual, {6}))
    assert [(s,p['constructor'],p['implementation'],p['instruction']) for s,p in targets] == [
        (site,5,7,13), (site,5,7,37)]
    assert keys.count((0,20,800))==1
    assert not list(deps.closed_targets([1], operands, contracts, factories, virtual, {8}))
    calls = lambda i: [(9,27,'call'), (8,20,'call'), (9,21,'virtual-declaration')] if i==7 else [(9,30,'call')]
    closed = list(deps.nested_targets([(7,site)], calls, virtual, {8:(8,None),9:(8,None)}, {8}))
    assert [(p['caller'],p['implementation'],p['instruction']) for p in closed]==[(7,9,27),(9,9,30)]
    params[0]['flags'] = 0
    assert not deps.contract_sites([2], lambda i: [producer], factories)
    assert not list(deps.closed_targets([1], operands, contracts, factories, virtual, {6}))
