"""Recover shared loop guards and exits while preserving explicit gaps for divergent iteration bodies."""

from .wasm_exception_regions import flatten
from .wasm_metadata_guards import rewrite
from .wasm_method_variants import guard_normal_form
from .wasm_record_structures import instructions, tree
from .wasm_state_frames import extract, strip_dispatch_register


def _guarded_loop(body, abi, initializer, usage, globals_):
    spans = []
    code,locals_ = instructions(body,state_constants=True,typed_locals=True,object_abi=True,spans=spans)
    guard_normal_form(body,initializer,usage,globals_)
    stack = []
    loop = cut = close = None
    for i,row in enumerate(code):
        op = row[0]
        if op in (0x02,0x03,0x04):
            stack.append(i)
            if op==0x03 and loop is None:
                loop = i
        elif op==0x0d and loop is not None and cut is None and stack and stack[-1]==loop and 0<row[1]<len(stack):
            if code[stack[-1-row[1]]][0]==0x02:
                cut = i+1
        elif op==0x0b and stack:
            if stack.pop()==loop:
                close = i
                break
    if cut is None or close is None or cut>=close:
        raise ValueError('Generic loop does not have a separable nonempty iteration')
    # A block/loop has no jumps into its interior. Retain the original header, exit edge, and
    # complete suffix. Only the fall-through edge of the loop condition goes to the explicit gap.
    begin,end = spans[cut][0],spans[close][0]
    program = body[:begin]+b'\x00'+body[end:]
    rows,_ = instructions(program,state_constants=True,typed_locals=True,object_abi=True)
    rows[cut] = (0x00,'unrecovered-tail')
    rows,frame = extract(strip_dispatch_register(rows))
    effects = []
    nodes = rewrite(tree(rows),initializer,usage,effects)
    cells = {}
    normalized_effects = [dict(f,guard=dict(f['guard'],flag=cells.setdefault(f['guard']['flag'],len(cells)))) for f in effects]
    aliases = {}
    canonical = []
    for row in flatten(nodes):
        if row[0] not in (0x20,0x21,0x22):
            canonical.append(row)
            continue
        local = row[1]
        if local<len(abi['params']):
            identity = ('parameter',local)
        else:
            index = local-len(abi['params'])
            if index>=len(locals_):
                raise ValueError('Generic loop local lies outside the registered function')
            identity = ('frame',) if frame and local==frame['local'] else ('local',aliases.setdefault(local,len(aliases)),locals_[index])
        canonical.append((row[0],identity))
    shape = (canonical,normalized_effects,(frame['size'],frame['globalIndex']) if frame else None)
    return program,shape,dict(firstUnrecoveredInstruction=cut,omittedBytes=[begin,end],loopInstruction=loop,
                              resumeInstruction=close,metadataGuardCells=list(cells),frame=frame)


def common_loop_entry(entries, functions, initializer, usage, bindings):
    expected = first_program = None
    proofs = []
    for (spec,slot,sh,fn),shadowed in sorted(entries.items()):
        original,data,effective_sh = functions[slot]
        if sh!=effective_sh or fn!=original['functionIndex']:
            raise ValueError('Generic loop entry does not own its original slot')
        body = data[original['offset']:original['offset']+original['bytes']]
        program,shape,proof = _guarded_loop(body,original['typeSignature'],initializer(sh),usage,bindings[sh]['globals'])
        identity = sh,original['typeSignature'],shape
        if expected is None:
            expected,first_program = identity,program
        elif identity!=expected:
            raise ValueError('Specializations have different generic loop guards or exits')
        proofs.append(dict(proof,methodSpecIndex=spec,slot=slot,segmentSha256=sh,functionIndex=fn,
                           sha256=original['sha256'],shadowedForwarders=shadowed))
    if not proofs:
        raise ValueError('Generic loop has no registered implementation')
    return first_program,proofs


def conditional_iteration(body, loop):
    """Retain the loop's first conditional and its else branch, marking only the unknown then branch."""
    spans = []
    code,_ = instructions(body,state_constants=True,typed_locals=True,object_abi=True,spans=spans)
    start,stop = loop['firstUnrecoveredInstruction'],loop['resumeInstruction']
    depth = 0
    condition = None
    for i in range(start,stop):
        op = code[i][0]
        if op in (0x02,0x03,0x04):
            if not depth and op==0x04:
                condition = i
            depth += 1
        elif op==0x05 and depth==1 and condition is not None:
            if condition+1>=i:
                break
            begin,end = spans[condition+1][0],spans[i][0]
            return body[:begin]+b'\x00'+body[end:],dict(conditionInstruction=condition,firstUnrecoveredInstruction=condition+1,
                omittedBytes=[begin,end],resumeInstruction=i)
        elif op==0x0b:
            depth -= 1
            if depth<=0 and condition is not None:
                break
    raise ValueError('Generic iteration has no separable conditional arm')


def common_iteration(implementations, functions, lower):
    """Lower each surviving path at its registered ABI and require identical managed operations and source."""
    first = expected = None
    proofs = []
    for row in implementations:
        record,module,segment = functions[row['slot']]
        if record['functionIndex']!=row['functionIndex'] or segment!=row['segmentSha256'] or record['sha256']!=row['sha256']:
            raise ValueError('Generic iteration lost its original function binding')
        body = module[record['offset']:record['offset']+record['bytes']]
        program,arm = conditional_iteration(body,row)
        lifted,context = lower(row,program,arm)
        operations = lifted['stateIR']['operations']
        simple = {'call','class-initialization','typed-variable-write','single-reaching-definition','typed-local-write',
                  'jump','branch','conditional-jump','loop','block'}
        if (any(op['kind'] not in simple for op in operations) or 'grea-gap' not in lifted['requiredRuntimeSupport']
                or lifted['source'].count('throw new Grea.Recovery.GreaGapException(')!=1):
            raise ValueError('Generic iteration has unverified managed effects')
        # Context table spills carry implementation-local instruction and register numbers.
        # The context rewriter has already proved reaching definitions for each read.
        calls = [v for v in context if v['kind']!='method-context-table-local']
        effects = [{k:v for k,v in op.items() if k!='instruction'} for op in operations if op['kind'] in ('call','class-initialization')]
        shape = (lifted['source'],[op['kind'] for op in operations],effects,calls,
                 lifted['dependenciesNotClaimedRestored'],lifted['requiredRuntimeSupport'])
        if expected is None:
            expected,first = shape,lifted
        elif shape!=expected:
            raise ValueError('Registered generic iterations differ in managed source, calls or control flow')
        proofs.append(dict(row,loopEntry={k:row[k] for k in ('firstUnrecoveredInstruction','omittedBytes','resumeInstruction')},
                           **arm,context=context))
    if first is None:
        raise ValueError('Generic iteration has no registered implementation')
    return first,proofs
