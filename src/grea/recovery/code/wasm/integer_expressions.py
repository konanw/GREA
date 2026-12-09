"""Translate bounded straight-line i32 stack fragments without running WASM.

Caller must pin the full source body, prove span boundaries/control flow and
review the explicit object/array layout. This is not a function decompiler.
"""
import re
from grea.recovery.code.wasm.wasm_code_semantics import _sleb
from grea.recovery.code.wasm.wasm_code_sources import _u32


def emit_i32(raw, parameters, *, array=None):
    """Return C# temporaries and one result for an exact expression fragment.

    `parameters` maps local indices to C# int parameter names. Optional `array`
    maps one object local / field byte offset / array payload offset to a named
    int[] field. No calls, memory writes, branches or inferred layout. Assignments
    to named int locals are tracked as temporary values, never owner pointers.
    """
    ident = re.compile(r'@?[A-Za-z_][A-Za-z_0-9]*\Z')
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= 16384:
        raise ValueError('Expected bounded i32 instruction bytes')
    if (not isinstance(parameters, dict) or len(parameters) > 32 or
            any(type(k) is not int or not 0 <= k <= 1024 or not isinstance(v,str) or not ident.fullmatch(v)
                for k,v in parameters.items()) or len({v.lstrip('@') for v in parameters.values()}) != len(parameters)):
        raise ValueError('Explicit distinct i32 local names required')
    if array is not None:
        if not isinstance(array,dict) or set(array) != {'objectLocal','fieldOffset','dataOffset','field'}:
            raise ValueError('Explicit array layout required')
        if (any(type(array[k]) is not int or not 0 <= array[k] <= 65536 for k in ('objectLocal','fieldOffset','dataOffset'))
                or array['objectLocal'] in parameters or not isinstance(array['field'],str) or not ident.fullmatch(array['field'])
                or array['fieldOffset'] % 4 or array['dataOffset'] % 4):
            raise ValueError('Invalid array layout or owner local')
    names=set(parameters.values()) | ({array['field']} if array else set())
    if any(n.lstrip('@').startswith('_grea_') for n in names):
        raise ValueError('Reserved temporary prefix')
    cursor=0;stack=[];statements=[];operations=[];counter=0;locals_=dict(parameters)
    def pop(kind):
        if not stack or stack[-1][0] != kind:
            raise ValueError('Typed i32 stack mismatch')
        return stack.pop()[1]
    def value(expression):
        nonlocal counter
        name='_grea_i'+str(counter);counter+=1
        statements.append('int '+name+' = '+expression+';');stack.append(('int',name))
    while cursor<len(raw):
        start=cursor;op=raw[cursor];cursor+=1
        if len(operations)>=1024 or len(stack)>128:
            raise ValueError('Expression budget exceeded')
        if op==0x20:
            index,cursor=_u32(raw,cursor,len(raw))
            if index in locals_:stack.append(('int',locals_[index]))
            elif array and index==array['objectLocal']:stack.append(('owner',None))
            else:raise ValueError('Unmapped local in expression')
        elif op in (0x21,0x22):
            index,cursor=_u32(raw,cursor,len(raw))
            if index not in locals_:raise ValueError('Assignment to unmapped or owner local')
            result=pop('int');locals_[index]=result
            if op==0x22:stack.append(('int',result))
        elif op==0x41:
            constant,cursor=_sleb(raw,cursor,5)
            if not -(2**31)<=constant<2**31:raise ValueError('i32 literal out of range')
            stack.append(('int',str(constant)))
        elif op==0x28:
            alignment,cursor=_u32(raw,cursor,len(raw));offset,cursor=_u32(raw,cursor,len(raw))
            if not array or alignment>2:raise ValueError('Unreviewed memory access')
            if stack and stack[-1][0]=='owner':
                pop('owner')
                if offset!=array['fieldOffset']:raise ValueError('Unexpected object field offset')
                name='_grea_a'+str(counter);counter+=1
                statements.append('int[] '+name+' = '+array['field']+';');stack.append(('array',(name,0)))
            else:
                ref,bias=pop('array');delta=offset+bias-array['dataOffset']
                if delta<0 or delta%4 or delta//4>65535:raise ValueError('Invalid int[] payload offset')
                value(ref+'['+str(delta//4)+']')
        elif op in (0x6a,0x6b,0x6c,0x71,0x72,0x73,0x74,0x75,0x76,0x77,0x78):
            right=pop('int')
            if op==0x6a and stack and stack[-1][0]=='array':
                ref,bias=pop('array')
                if not re.fullmatch(r'0|[1-9][0-9]*',right) or int(right)+bias>65536:
                    raise ValueError('Only bounded constant array address additions are supported')
                stack.append(('array',(ref,bias+int(right))))
                operations.append(dict(offset=start,bytes=cursor-start,opcode=op))
                continue
            left=pop('int')
            symbol={0x6a:'+',0x6b:'-',0x6c:'*',0x71:'&',0x72:'|',0x73:'^'}.get(op)
            if symbol:expression='('+left+' '+symbol+' '+right+')'
            elif op in (0x74,0x75):expression='('+left+(' << 'if op==0x74 else' >> ')+'('+right+' & 31))'
            elif op==0x76:expression='(int)((uint)'+left+' >> ('+right+' & 31))'
            else:
                first,second=('<<','>>')if op==0x77 else('>>','<<')
                expression='(int)(((uint)'+left+' '+first+' ('+right+' & 31)) | ((uint)'+left+' '+second+' ((-('+right+')) & 31)))'
            value('unchecked('+expression+')')
        else:
            raise ValueError('Unsupported i32 fragment opcode: '+hex(op))
        operations.append(dict(offset=start,bytes=cursor-start,opcode=op))
    result=pop('int')
    if stack:raise ValueError('Expression leaves extra stack values')
    return dict(statements=statements,result=result,operations=operations,sourceExecuted=False,
                limitations='Expression span only; caller must prove full function control flow, metadata identity and array layout.')
