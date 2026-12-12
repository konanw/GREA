"""Values, constants and def/use webs shared by the WASM state IR lowering."""

import re
from dataclasses import dataclass

from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION


@dataclass(frozen=True)
class Value:
    text: str
    identity: str
    storage: str
    members: object = None
    root: int | None = None
    constant: int | None = None
    writable_receiver: bool = False
    type: str | None = None
    delegate: object = None
    reference_key: int | tuple[str, int] | None = None
    dispatch: object = None
    source_type_index: int | None = None
    allocation: object = None
    method_usage: object = None
    interior: int | None = None
    scaled: tuple | None = None
    element: object = None
    generic_definition: int | None = None
    generic_arguments: object = None
    rgctx: tuple | None = None
    parameter_location: object = None
    reaching_references: tuple = ()
    reaching_results: tuple = ()
    open_identity: str | None = None
    type_token_address: int | None = None
    virtual_receiver: object = None
    dictionary_field: int | None = None
    rectangular_rank: int | None = None
    value_parameter: int | None = None
    method_choices: tuple = ()
    boxed_value: dict | None = None
    nullable_word_web: tuple | None = None
    selected_offsets: tuple[int, ...] = ()
    selected_receiver: "Value | None" = None
    location_arms: tuple = ()
    merged_reference_read: int | None = None
    location_guarded: bool = False
    array_element_type: dict | None = None
    location_frame_writes: frozenset = frozenset()
    location_web: tuple | None = None
    location_displacement: int = 0

# IL2CPP SZArray on wasm32: klass, monitor, bounds, max_length, then data at 16.
ARRAY_LENGTH={12:dict(identity='int',storage='int',type='int',target='Length',readOnly=True)}

# IL2CPP String: klass, monitor, length at 8, UTF-16 chars from 12; immutable.
STRING_LENGTH={8:dict(identity='int',storage='int',type='int',target='Length',readOnly=True)}

STRING_CHAR=dict(identity='char',storage='char',type='char',readOnly=True)

NUMERIC_EXTRA=frozenset((0x67,0x68,0x69,0x6d,0x6e,0x6f,0x70,0x77,0x78,0x79,0x7a,0x7b,0x7f,0x80,0x81,0x82,0x89,0x8a,0x8d,0x8e,0x8f,0x90,0x96,0x97,0x98)
    +tuple(range(0x61,0x67))+tuple(range(0x99,0xa7))+(0xa8,0xa9,0xaa,0xab,0xae,0xaf,0xb0,0xb1)+tuple(range(0xb4,0xc5)))

ELEMENT_SIZES={'bool':1,'byte':1,'sbyte':1,'char':2,'short':2,'ushort':2,'int':4,'uint':4,'enum':4,'float':4,'reference':4,'long':8,'ulong':8,'double':8}

# Nested branches deeper than this are emitted flat (see the branch lowering).
FLATTEN_BRANCH_DEPTH=48

def _brace_depth(lines):
    depth=best=0
    for line in lines:
        for ch in line:
            if ch=='{':
                depth+=1
                if depth>best:best=depth
            elif ch=='}':depth-=1
    return best

def csharp_type(name):
    """Render a resolver type name as C# source; None when not representable."""
    import re
    from .wasm_closed_value_layouts import DICTIONARY_VIEWS

    head, _, arguments = name.partition('<')
    if head in DICTIONARY_VIEWS and arguments:
        from .iterator_owners import field_type

        try:
            return field_type(name)
        except ValueError:
            return None
    if re.fullmatch(r'System\.Collections\.Generic\.Dictionary<.+>\.(?:KeyCollection|ValueCollection)', name):
        # Re-normalize the enclosing arguments, retaining the nested view suffix.
        outer, _, view = name.rpartition('.')
        rendered = csharp_type(outer)
        return rendered + '.' + view if rendered else None
    text=re.sub(r',\s*',', ',re.sub(r'`\d+','',name))
    text=re.sub(r'\[(?:,\s*)+\]', lambda m: '['+','*m[0].count(',')+']', text)
    return text if re.fullmatch(r'[A-Za-z_][\w.]*(?:<[\w.<>, \[\]]+>)?(?:\[,{0,31}\])*',text) else None

def rectangular_element_accessor(name, array_type, element_type, rank):
    """Address a physical row-major element, including arrays with nonzero lower bounds."""
    lines = [f'ref {element_type} {name}({array_type} array, int linearIndex)', '{',
             '    if ((uint)linearIndex >= (uint)array.Length) throw new System.IndexOutOfRangeException();']
    for axis in reversed(range(1,rank)):
        lines.extend([f'    int length{axis} = array.GetLength({axis});',
                      f'    int index{axis} = array.GetLowerBound({axis}) + linearIndex % length{axis};',
                      f'    linearIndex /= length{axis};'])
    indices = ['array.GetLowerBound(0) + linearIndex']+[f'index{i}' for i in range(1,rank)]
    lines.extend(['    return ref array['+', '.join(indices)+'];','}'])
    return '\n'.join(lines)

CONTROL_FLOW_GAPS=('Object IR out parameter jump assignment requires path proof','Object IR block exit shape is unproved','Object IR block has additional jump targets','Conditional block exit prefix has another jump',
    'State dispatch exits/fallthrough are unproved','State dispatch case has another jump target','State IR unsupported instruction 0x3',
    'State IR unsupported instruction 0xc','State IR unsupported instruction 0xd','State IR unsupported instruction 0xe',
    'State IR unreachable tail requires separate control-flow proof','Object IR branch local identity merge is unproved',
    'Object IR managed frame needs structured definite assignment','Object IR inlined arguments require reaching definitions',
    'Object IR saved unbox address requires reaching definitions','State IR select operands lack a common source type')

def local_webs(nodes, ignored_reads=frozenset(), *, zero_entries=frozenset(), zero_writes=frozenset()):
    """Reaching definitions over structured WASM, split into def/use webs.

    Returns (use_web, def_web, webs): webs[w] contains local, defs and an optional
    crossesScope flag for a single definition used outside its C# block. A def is
    'entry' (parameter value or wasm zero) or the id() of a local.set/tee row.
    Coalesced locals with disjoint live ranges become separate webs.
    A zero entry or a proved literal-zero write can feed several webs.
    """
    uses={}
    def join(states):
        states=[x for x in states if x is not None]
        if not states:return None
        # An absent key denotes the parameter/zero entry definition, not an
        # unreachable path. Keep it when only some predecessors write a local.
        return {k:frozenset().union(*(read(state,k)for state in states))
                for k in set().union(*states)}
    def read(state,local):return state.get(local,frozenset({('entry',local)}))
    def walk(rows,state,labels):
        region=None
        for index,row in enumerate(rows):
            op=row[0]
            if region is not None and op==0x02:
                # The finally block of the try block before it. It runs however the try block is left: its entry
                # state joins the fall-through with every branch or return that left; control goes on after it
                # only when the try block fell through.
                after,label,fault_entry=region;region=None
                if fault_entry is not None:
                    # A fault cleanup reads the captured frame through its stable frame pointer and rethrows.
                    walk(row[1],fault_entry,labels+[dict(kind=0x02,states=[])])
                    state=after
                    continue
                entered=join([after]+label['leaving'])
                left=walk(row[1],dict(entered),labels+[dict(kind=0x02,states=[])])if entered is not None else None
                state=left if after is not None else None
                continue
            if state is None:return None
            if op==0x20 and id(row)not in ignored_reads:uses[id(row)]=(row[1],uses.get(id(row),(row[1],frozenset()))[1]|read(state,row[1]))
            elif op in (0x21,0x22):state=dict(state);state[row[1]]=frozenset({id(row)})
            elif op==0x02 and index and rows[index-1][0]==FINALLY_REGION:
                label=dict(kind=0x02,states=[],leaving=[]);after=walk(row[1],dict(state),labels+[label])
                fault_entry = dict(state) if rows[index-1][2:] == ('fault',) else None
                region=(join([after]+label['states']),label,fault_entry);state={}
            elif op==0x02:
                label=dict(kind=0x02,states=[]);after=walk(row[1],dict(state),labels+[label]);state=join([after]+label['states'])
            elif op==0x03:
                entry=dict(state);label=dict(kind=0x03,states=[])
                for _ in range(64):
                    label['states']=[];after=walk(row[1],dict(entry),labels+[label])
                    widened=join([entry]+label['states'])
                    if widened==entry:break
                    entry=widened
                else:raise ValueError('Object IR loop reaching definitions did not converge')
                state=after
            elif op==0x04:
                label=dict(kind=0x04,states=[])
                yes=walk(row[1],dict(state),labels+[label]);no=walk(row[2],dict(state),labels+[label])
                state=join([yes,no]+label['states'])
            elif op in (0x0c,0x0d,0x0e):
                for depth in (list(row[1])+[row[2]]if op==0x0e else[row[1]]):
                    if depth>len(labels):raise ValueError('Object IR branch depth outside function')
                    if depth<len(labels):labels[-1-depth]['states'].append(dict(state))
                    for crossed in labels[len(labels)-min(depth,len(labels)):]:
                        if 'leaving'in crossed:crossed['leaving'].append(dict(state))
                if op!=0x0d:state=None
            elif op==0x0f:
                for crossed in labels:
                    if 'leaving'in crossed:crossed['leaving'].append(dict(state))
                state=None
            elif op==0x00:state=None
        return state
    walk(nodes,{},[])
    parent={}
    def find(x):
        parent.setdefault(x,x)
        while parent[x]!=x:parent[x]=parent[parent[x]];x=parent[x]
        return x
    def union(a,b):parent[find(a)]=find(b)
    def collect(rows):
        for row in rows:
            if row[0]in (0x21,0x22):find(id(row))
            elif row[0]in (0x02,0x03,0x04):collect(row[1]);collect(row[2])
    collect(nodes)
    def linked_definitions(local, definitions):
        linked = definitions - zero_writes if zero_writes else definitions
        if local in zero_entries:
            linked = linked - {('entry',local)}
        return linked or definitions

    for site,(local,defs) in uses.items():
        defs=list(linked_definitions(local,defs));find(defs[0])
        for d in defs[1:]:union(defs[0],d)
    webs={};use_web={};def_web={};local_of={}
    for site,(local,defs) in uses.items():
        for d in defs:local_of[d]=local
    def register(d,local):
        w=find(d);webs.setdefault(w,dict(local=local,defs=set()))['defs'].add(d);return w
    def label_defs(rows):
        for row in rows:
            if row[0]in (0x21,0x22):def_web[id(row)]=register(id(row),row[1])
            elif row[0]in (0x02,0x03,0x04):label_defs(row[1]);label_defs(row[2])
    label_defs(nodes)
    for site,(local,defs) in uses.items():
        linked=linked_definitions(local,defs)
        for d in linked:register(d,local)
        web=find(next(iter(linked)))
        webs[web]['defs'].update(defs-linked)
        use_web[site]=web
    if zero_writes:
        for w in webs.values():
            w['sharedZeros'] = w['defs'] & zero_writes
    for w in webs.values():w['defs']={('entry'if isinstance(d,tuple)else d)for d in w['defs']}
    # Web ids must be stable across re-decoded attempts (typing retries): renumber each web by
    # the preorder position of its first instruction instead of object identities.
    pos={};scopes={}
    def number(rows,scope=()):
        for row in rows:
            pos[id(row)]=len(pos);scopes[id(row)]=scope
            if row[0]in (0x02,0x03,0x04):
                number(row[1],scope+((pos[id(row)],0),));number(row[2],scope+((pos[id(row)],1),))
            elif row[0]==0x100:
                for case in row[1]:number(case)
    number(nodes)
    for site,w in use_web.items():
        for d in webs[w]['defs']-{'entry'} if len(webs[w]['defs'])==1 else ():
            scope=scopes[d]
            if scopes[site][:len(scope)]!=scope:webs[w]['crossesScope']=True
    first={}
    for site,w in list(use_web.items())+list(def_web.items()):first[w]=min(first.get(w,1<<60),pos.get(site,1<<59))
    canon={w:('web',first.get(w,1<<60),webs[w]['local'])for w in webs}
    use_web={k:canon[w]for k,w in use_web.items()};def_web={k:canon[w]for k,w in def_web.items()}
    webs={canon[w]:dict(v,defs={d if d=='entry'else ('def',pos.get(d,-1))for d in v['defs']},reads={},writes={})for w,v in webs.items()}
    for site,(_,defs)in uses.items():
        webs[use_web[site]]['reads'][site]={('entry'if isinstance(d,tuple)else('def',pos[d]))for d in defs}
    for site,w in def_web.items():webs[w]['writes'][site]=('def',pos[site])
    return use_web,def_web,webs

def literal_zero_writes(nodes):
    """Only a pure i32.const 0 immediately consumed by local.set can be duplicated."""
    sites = set()
    for i, row in enumerate(nodes):
        if row[0] == 0x21 and i and nodes[i-1] == (0x41,0):
            sites.add(id(row))
        elif row[0] in (0x02,0x03,0x04):
            sites.update(literal_zero_writes(row[1]))
            sites.update(literal_zero_writes(row[2]))
    return sites

class _RetryLocalType(Exception):
    def __init__(self,index,declaration):
        self.index,self.declaration=index,declaration

class _Dependencies(set):
    """The original methods a body relies on. One the target does not provide is refused where it is used."""
    def __init__(self,unavailable):
        super().__init__();self.unavailable=unavailable
    def require(self,index):
        reason=self.unavailable(index)if self.unavailable else None
        if reason:raise ValueError(reason)
    def add(self,index):
        self.require(index)
        super().add(index)
    def add_call(self, index, caller, receiver, via_base):
        check = getattr(self.unavailable, 'call_reason', None)
        if check is None:
            self.add(index)
            return False
        if reason := check(index, caller, receiver, via_base):
            raise ValueError(reason)
        super().add(index)
        return bool(self.unavailable(index))
    def update(self, indices):
        for index in indices:
            self.add(index)
    def require_delegate(self,index):
        check=getattr(self.unavailable,'delegate',None)
        reason=check(index)if check else None
        if reason:raise ValueError(reason)
    def delegate_uses_pointer(self,index):
        check=getattr(self.unavailable,'delegate_uses_pointer',None)
        return bool(check and check(index))
    def require_construct(self,index):
        check=getattr(self.unavailable,'construct',None)
        if not check:
            self.require(index)
        elif reason:=check(index):
            raise ValueError(reason)
    def require_type(self,index):
        check=getattr(self.unavailable,'type_reason',None)
        reason=check(index)if check else None
        if reason:raise ValueError(reason)
    def require_descriptor(self,descriptor):
        self.require_type(descriptor.get('typeDefinitionIndex'))
        self.require_type(descriptor.get('genericDefinitionIndex'))
        for nested in ('definition','element'):
            if descriptor.get(nested):
                self.require_descriptor(descriptor[nested])
        for argument in descriptor.get('arguments') or descriptor.get('genericArguments') or ():
            self.require_descriptor(argument)
    def require_field(self,member):
        if member.get('targetApiAdapter') or not member.get('sourceName'):return
        check=getattr(self.unavailable,'field_reason',None)
        reason=check(member.get('declaringTypeIndex'),member['sourceName'])if check else None
        if reason:raise ValueError(reason)

def frame_aggregate_cell(desc, size):
    cell = dict(identity=desc['identity'],storage='managed-value',type=desc['type'],
                typeDefinitionIndex=desc['typeDefinitionIndex'],payloadBytes=size)
    if desc.get('enumeratorLayout'):
        cell.update(enumeratorLayout=desc['enumeratorLayout'],genericArguments=desc['genericArguments'])
    if desc.get('nullableFrameLayout') or desc.get('opaqueClosedValue'):
        cell['opaqueClosedValue'] = True
    return cell


# Results of the `_Lower.seq` opcode handlers besides None (the instruction was lowered).
OP_UNHANDLED = type('OpUnhandled', (), {'__repr__': lambda self: 'OP_UNHANDLED'})()  # no branch applied
OP_CONTINUE = type('OpContinue', (), {'__repr__': lambda self: 'OP_CONTINUE'})()  # go to the next instruction
