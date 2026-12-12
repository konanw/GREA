"""Local declarations, aliases, assignment, jumps, WASM effects and numeric extras for the state IR.

Mixin of ``wasm_state_ir._Lower``; methods share the per-call state set by ``wasm_state_ir._lower``.
"""

from dataclasses import replace

from grea.recovery.code.wasm.wasm_catch_regions import CAUGHT_EXCEPTION
from grea.recovery.code.wasm.wasm_enclosing_cleanup import CLEANUP_CAPTURE, CLEANUP_RELEASE, CLEANUP_RESET, CLEANUP_RETHROW
from grea.recovery.code.wasm.wasm_enumerator_fields import COPY_TO_ENUMERATOR_FIELD
from grea.recovery.code.wasm.wasm_enumerator_loops import ENUMERATOR_BEGIN, ENUMERATOR_CURRENT, ENUMERATOR_DISPOSE, ENUMERATOR_NEXT
from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION
from grea.recovery.code.wasm.wasm_finally_regions import FINALLY_REGION
from grea.recovery.code.wasm.wasm_lookup_tables import LOOKUP_TABLE
from grea.recovery.code.wasm.wasm_location_choices import ZERO_TESTS, local_consumers, local_zero_test
from grea.recovery.code.wasm.wasm_state_ir_values import Value, _RetryLocalType


class LocalMethods:
    def reads(self, nodes):
        found=set()
        for row in nodes:
            if row[0]==0x20:found.add(row[1])
            elif row[0]in (0x02,0x03,0x04):found.update(self.reads(row[1]));found.update(self.reads(row[2]))
            elif row[0]==0x100:
                for case in row[1]:found.update(self.reads(case))
        return found

    def declaration_of(self, v):
        if v.storage in ('pointer','metadata','pending')or v.storage=='struct':raise ValueError('Object IR control-flow local holds a non-value pointer')
        typename=v.type or self.names.get(v.storage)
        if not typename:raise ValueError('Object IR local merge lacks managed type')
        return dict(identity=v.identity,storage=v.storage,type=typename,members=v.members,typeDefinitionIndex=v.source_type_index,genericDefinitionIndex=v.generic_definition,genericArguments=v.generic_arguments)

    def entry_value(self, index):
        if index in self.explicit_zero_entries:return Value('0','i32','i32',constant=0)
        if index in self.entry_aliases:return self.entry_aliases[index]
        if self.hidden and index==0:return Value('greaResult','returnptr','pointer',self.result['components'],root=-1,writable_receiver=True)
        if index in self.local_slots:return replace(self.local_slots[index],constant=0)
        if index==self.this_index and not self.static:return Value('this','owner','reference',self.fields,writable_receiver=True,type=self.owner_type,source_type_index=self.owner_index)
        i=index-(0 if self.static else 1)-int(self.hidden)
        if not 0<=i<len(self.parameters):raise ValueError('State IR reads an unbound local or MethodInfo')
        p=self.parameters[i]
        if i in self.parameter_locations:return Value('@'+p['name'].lstrip('@'),'parameter-address','pointer',root=-5,writable_receiver=p['byRef']!='in',type=p.get('type'),parameter_location=self.parameter_locations[i])
        if self.object_abi and p.get('scalarAbiField'):
            f=p['scalarAbiField']
            return Value('@'+p['name'].lstrip('@')+'.@'+f['target'],f['identity'],f['storage'],type=f['type'])
        members = self.fields if p['identity']=='owner' else p.get('components')
        if self.object_abi and not members:
            members = (p.get('mixedRecord') or {}).get('fields')
        # The address of a registered multiword aggregate denotes the private
        # by-value parameter. Single-word records may use the scalar ABI.
        direct = (self.direct_value_parameters and p['storage']=='struct' and not p.get('byRef')
                  and p.get('typeDefinitionIndex') is not None and members and len(members)>1
                  and any(offset>=4 for offset in members))
        return Value('@'+p['name'].lstrip('@'),p['identity'],p['storage'],members,root=-5,type=p.get('type'),source_type_index=p.get('typeDefinitionIndex'),generic_definition=p.get('genericDefinitionIndex'),generic_arguments=p.get('genericArguments'),delegate=p.get('delegateContract'),reference_key=('parameter',index),value_parameter=i if direct else None)

    def copied(self, v,name):
        if v.text in self.this_names and v.identity=='owner' and v.storage=='reference' and v.interior is None:
            self.this_names.add(name)
        return replace(v,text=name)

    def bind_alias(self, w,v,out,name):
        if v.storage=='pointer'and v.interior is not None and self.webs[w].get('crossesScope'):
            facts=self.allocation_facts(v.source_type_index)if self.allocation_facts and v.source_type_index is not None else None
            if v.element is not None or not v.type or not facts or facts['valueType']:
                raise ValueError('Object IR interior address crosses scope without a managed reference root')
            # Keep the managed object alive at the original address calculation;
            # a field address itself has no standalone C# variable declaration.
            self.alias_declarations[name]=v.type
            out.append(name+' = '+v.text+';')
            return replace(v,text=name)
        if v.storage in ('pointer','metadata','pending'):return v
        if self.webs[w].get('crossesScope'):
            # Only the declaration moves. Evaluate and assign at the original
            # instruction, including each loop iteration. No invented initial
            # value: the compiler must prove this single definition dominates.
            self.alias_declarations[name]=self.declaration_of(v)['type']
            out.append(name+' = '+v.text+';')
        else:
            out.append('var '+name+' = '+v.text+';')
            return self.copied(v,name)
        return replace(v,text=name)

    def remember_definition(self, index,origin,v,d=None):
        if d is None:self.definition_values[index,origin]=v;return v
        if d.get('truthOnly'):
            value = Value(d['name'], 'bool', 'bool')
            self.definition_values[index,origin] = value
            return value
        if d['storage']=='reference' and v.storage=='i32' and v.constant==0:
            # A read reached by just this definition can still use the original zero bits.
            value=replace(v,text='0');self.definition_values[index,origin]=value;return value
        text='(('+v.type+')'+d['name']+')'if v.storage=='reference' and v.type and v.type!=d['type']else d['name']
        if v.storage=='bool' and d['storage'] in self.integral:
            text='('+d['name']+' != 0)'
        value=replace(v,text=text);self.definition_values[index,origin]=value;return value

    def web_name(self, index,local):
        if self.canonical_locals:
            return 'greaVar'+str(len(self.variables))+'_0'
        return 'greaVar'+str(local)+'_'+str(self.web_numbers[index])

    def has_zero_entry(self, index):
        web = self.webs[index]
        local = web['local']
        if 'entry' not in web['defs']:
            return False
        if local in self.explicit_zero_entries:
            return True
        return (local in self.local_slots and self.local_slots[local].storage == 'i32'
                and local not in self.entry_aliases)

    def declare(self, index,v):
        # index is a web id; its wasm local decides parameter/zero entry values.
        if index not in self.variables:
            local=self.webs[index]['local'];entry='entry'in self.webs[index]['defs']
            if index in self.known_types:d=dict(self.known_types[index])
            elif entry and local<self.first_local and local not in self.explicit_zero_entries:
                if local==self.this_index and not self.static:
                    if self.owner_type is None or self.owner_index is None:raise ValueError('Object IR receiver or MethodInfo reassignment requires a typed contract')
                    d=dict(self.declaration_of(self.entry_value(local)),initial='this')
                    self.variables[index]=dict(d,name=self.web_name(index,local));return self.variables[index]
                i=local-(0 if self.static else 1)-int(self.hidden)
                if not 0<=i<len(self.parameters) or (local==self.this_index and not self.static):raise ValueError('Object IR receiver or MethodInfo reassignment requires a typed contract')
                p=self.parameters[i];d=dict(identity=p['identity'],storage=p['storage'],type=p.get('type')or self.names.get(p['storage']),members=p.get('components'),typeDefinitionIndex=p.get('typeDefinitionIndex'),genericDefinitionIndex=p.get('genericDefinitionIndex'),genericArguments=p.get('genericArguments'),initial='@'+p['name'].lstrip('@'))
                if self.object_abi and p.get('scalarAbiField'):d=dict(self.declaration_of(self.entry_value(local)),initial=self.entry_value(local).text)
                if not d['type']:raise ValueError('Object IR local merge lacks managed type')
            elif self.diagnostic and v is not None and v.identity=='opaque':
                kind={'i32':'int','i64':'ulong','float':'float','double':'double'}.get(v.storage,'int') if self.partial else 'int'
                d=dict(identity=kind,storage=kind,type=kind);self.assumed.add(index)
            elif v is None:
                if not entry:raise ValueError('Object IR variable read precedes every definition')
                # A loop can read the entry zero before its first assignment. The
                # local declaration fixes the width and the floating-point kind.
                storage='i32' if local in self.explicit_zero_entries else self.local_slots[local].storage
                kind=self.names[storage]
                d=dict(identity=kind,storage=kind,type=kind)
                if storage=='i32':self.assumed.add(index)
            else:d=self.declaration_of(v)
            self.variables[index]=dict(d,name=self.web_name(index,local))
        return self.variables[index]

    def assign(self, index,d,v,materialized=None):
        self.variable_writes[index]=self.variable_writes.get(index,0)+1
        if d.get('truthOnly'):
            if v.interior is not None or v.allocation is not None or v.element is not None or v.identity == 'opaque':
                raise ValueError('Object IR control-flow local type differs')
            self.evidence.append(dict(instruction=self.ordinal,kind='local-zero-test-definition',
                                      local=self.webs[index]['local'],storage=v.storage))
            return self.truth(v)
        if self.diagnostic and v.identity=='opaque':
            if not self.partial:return 'greaGap'
            # Keep the typed throwing expression; if this web expects a managed
            # reference (or another incompatible type), report a cascade instead.
            if v.storage==d['storage'] and v.storage in ('float','double'):return v.text
            return self.cast(v,d)
        if v.interior is not None:raise ValueError('Object IR field address used as a value requires by-ref lowering')
        if v.identity==d['identity']:return v.text
        if d['storage']=='bool' and v.storage in self.integral and v.constant not in (0,1):
            # A comparison defines 0/1 bits. Another branch can store any i32 in
            # the same WASM local, so its later numeric uses must retain all bits.
            merged=dict(identity='int',storage='int',type='int')
            if d.get('initial'):merged['initial']='('+d['initial']+' ? 1 : 0)'
            raise _RetryLocalType(index,merged)
        if d['storage']in self.integral and v.storage in self.integral+('bool',) and d['storage']!='enum':return 'unchecked(('+d['type']+')('+self.integer(v)+'))'
        if d['storage']in ('i64','long','ulong')and v.storage in ('i64','long','ulong'):return 'unchecked(('+d['type']+')('+self.wide(v)+'))'
        if d['storage']=='float'==v.storage or d['storage']=='double'==v.storage:return v.text
        try:return self.cast(v,d)
        except ValueError:
            if (d['storage']=='i32' and v.storage=='reference'
                    and ('entry' not in self.webs[index]['defs'] or self.has_zero_entry(index))):
                # The constructor now publishes this exact pending allocation. Its previous
                # identity is not a second input to the null/reference type join.
                prior=[value for (web,_),value in self.definition_values.items() if web==index and value!=materialized]
                if (prior or self.has_zero_entry(index)) and all(value.storage=='i32' and value.constant==0 for value in prior):
                    raise _RetryLocalType(index,self.declaration_of(v))
            if self.common_reference and d['storage']==v.storage=='reference':
                joined=self.common_reference(d,self.declaration_of(v))
                if joined and joined.get('type')!=d['type']:
                    if d.get('initial'):joined=dict(joined,initial=d['initial'])
                    raise _RetryLocalType(index,joined)
            if ('reference' in (d['storage'], v.storage)
                    and (d['storage'] in self.integral_storage + ('bool',) or v.storage in self.integral_storage + ('bool',))
                    and local_consumers(self.nodes, self.webs[index], ZERO_TESTS, accepts=local_zero_test)):
                raise _RetryLocalType(index, dict(identity='bool', storage='bool', type='bool', truthOnly=True))
            if index in self.assumed:raise _RetryLocalType(index,self.declaration_of(v))
            raise ValueError('Object IR control-flow local type differs')

    def jump(self, depth):
        if depth>=len(self.labels):
            if depth!=len(self.labels):raise ValueError('Object IR branch depth outside function')
            if self.hidden:
                if set(self.result['components'])!=self.written_return:raise ValueError('Object IR incomplete hidden return')
                return 'return greaResult;'
            if self.result['identity']!='void':raise ValueError('Object IR value-returning branch needs operand proof')
            return 'return;'
        kind,name=self.labels[-1-depth];self.targets_hit.add(name)
        if kind!=0x03 and (self.frame or self.hidden):
            # A branch to the end of a block can skip a result-buffer write.
            # A loop back edge cannot initialize a read on the first iteration.
            previous = self.branch_writes.get(name)
            self.branch_writes[name] = (self.frame_written & previous[0], self.written_return & previous[1]) if previous else (
                self.frame_written.copy(), self.written_return.copy())
        return 'goto '+name+('_start;'if kind==0x03 else'_end;')

    def merge_branch_writes(self, name, fallthrough):
        incoming = self.branch_writes.pop(name,None)
        if incoming is not None:
            if fallthrough:
                self.frame_written.intersection_update(incoming[0])
                self.written_return.intersection_update(incoming[1])
            else:
                self.frame_written, self.written_return = incoming

    def wasm_effect(self, op,args):
        """(pops, result types) of one WASM instruction; None for structured control."""
        if op in self.LOADS:return 1,[self.LOADS[op]]
        if 0x36<=op<=0x3e:return 2,[]
        if op in (0x41,0x42,0x43,0x44):return 0,[{0x41:0x7f,0x42:0x7e,0x43:0x7d,0x44:0x7c}[op]]
        if op==0x20:return 0,[0x7f]
        if op==0x21:return 1,[]
        if op==0x22:return 1,[0x7f]
        if op==0x23 or op==EXCEPTION_REGION or op==CAUGHT_EXCEPTION:return 0,[0x7f]
        if op==LOOKUP_TABLE:return 1+int('alternateAddress' in self.lookup_tables[args[0]]),[0x7f]
        if op in (FINALLY_REGION,CLEANUP_CAPTURE,CLEANUP_RELEASE,CLEANUP_RESET,CLEANUP_RETHROW):return 0,[]
        if op==ENUMERATOR_BEGIN:return 1,[]
        if op==ENUMERATOR_NEXT:return 0,[0x7f]
        if op==ENUMERATOR_CURRENT:return 0,[args[2]]
        if op==ENUMERATOR_DISPOSE:return 0,[]
        if op==COPY_TO_ENUMERATOR_FIELD:return 1,[]
        if op==0x24:return 1,[]
        if op==0x1a:return 1,[]
        if op==0x1b:return 3,[0x7f]
        if op in (0x45,0x50):return 1,[0x7f]
        if 0x46<=op<=0x4f or 0x51<=op<=0x66:return 2,[0x7f]
        if op in (0x67,0x68,0x69):return 1,[0x7f]
        if 0x6a<=op<=0x78:return 2,[0x7f]
        if op in (0x79,0x7a,0x7b):return 1,[0x7e]
        if 0x7c<=op<=0x8a:return 2,[0x7e]
        if 0x8b<=op<=0x91:return 1,[0x7d]
        if 0x92<=op<=0x98:return 2,[0x7d]
        if 0x99<=op<=0x9f:return 1,[0x7c]
        if 0xa0<=op<=0xa6:return 2,[0x7c]
        if 0xa7<=op<=0xbf:return 1,[{0xa7:0x7f,0xa8:0x7f,0xa9:0x7f,0xaa:0x7f,0xab:0x7f,0xbc:0x7f,0xbd:0x7e,0xbe:0x7d,0xbf:0x7c}.get(op,0x7e if op in (0xac,0xad,0xae,0xaf,0xb0,0xb1)else 0x7d if op in (0xb2,0xb3,0xb4,0xb5,0xb6)else 0x7c)]
        if op in (0xc0,0xc1):return 1,[0x7f]
        if op in (0xc2,0xc3,0xc4):return 1,[0x7e]
        if op==0x10:
            sig=self.function_signature(args[0])if self.function_signature else None
            return (len(sig['params']),list(sig['results']))if sig else None
        if op==0x11:
            sig=(self.call_signatures or {}).get(args[0])
            return (len(sig['params'])+1,list(sig['results']))if sig else None
        if op==0x0d:return 1,[]
        if op==0x0f:return (0 if self.hidden or self.result['identity']=='void'else 1),[]
        if op in (0x04,0x0e,0x100):return 1,[]
        return None

    def f64(self, v):
        if v.storage!='double':raise ValueError('State IR f64 operand differs: '+self.describe(v))
        return v.text

    def f32(self, v):
        if v.storage!='float':raise ValueError('State IR f32 operand differs: '+self.describe(v))
        return v.text

    def numeric_extra(self, op,args,stack,out):
        # Exact C# forms of the remaining WASM MVP numeric instructions.
        if op==0x44:return Value('System.BitConverter.Int64BitsToDouble(unchecked((long)0x%016XUL))'%args[0],'double','double')
        if op in (0x6f, 0x81):
            # WASM rem_s(MIN, -1) is zero at both widths. Evaluate both operands in
            # source order and the remainder here, even when its result is dropped.
            right, left = stack.pop(), stack.pop()
            word = 'int' if op == 0x6f else 'long'
            dividend, divisor, remainder = (name + str(self.ordinal) for name in ('greaDividend', 'greaDivisor', 'greaRemainder'))
            def signed(value):
                return self.integer(value) if op == 0x6f else 'unchecked((long)(' + self.wide(value) + '))'
            out.append(f'{word} {dividend} = {signed(left)};')
            out.append(f'{word} {divisor} = {signed(right)};')
            out.append(f'{word} {remainder} = {divisor} == -1 ? 0 : {dividend} % {divisor};')
            return Value(remainder, 'i32', 'i32') if op == 0x6f else Value('unchecked((ulong)' + remainder + ')', 'i64', 'i64')
        if op in (0x6d,0x6e,0x70,0x77,0x78):
            b=self.integer(stack.pop());a=self.integer(stack.pop())
            if op in (0x6e,0x70):return Value('unchecked((int)(unchecked((uint)('+a+')) '+('/'if op==0x6e else'%')+' unchecked((uint)('+b+'))))','i32','i32')
            if op in (0x77,0x78):
                # C# masks uint shift counts to five bits, including zero and negative counts.
                left,right=('<<','>>')if op==0x77 else('>>','<<')
                return Value('unchecked((int)((unchecked((uint)('+a+')) '+left+' ('+b+')) | (unchecked((uint)('+a+')) '+right+' (-('+b+')))))','i32','i32')
            return Value('('+a+' / '+b+')','i32','i32')
        if op in (0x7f,0x80,0x82,0x89,0x8a):
            b=self.wide(stack.pop());a=self.wide(stack.pop())
            if op==0x7f:return Value('unchecked((ulong)(unchecked((long)('+a+')) / unchecked((long)('+b+'))))','i64','i64')
            if op in (0x80,0x82):return Value('('+a+' '+('/'if op==0x80 else'%')+' '+b+')','i64','i64')
            return Value('System.Numerics.BitOperations.'+('RotateLeft'if op==0x89 else'RotateRight')+'('+a+', unchecked((int)('+b+')))','i64','i64')
        if op in (0x67,0x68,0x69):
            a=self.integer(stack.pop());fn={0x67:'LeadingZeroCount',0x68:'TrailingZeroCount',0x69:'PopCount'}[op]
            return Value('System.Numerics.BitOperations.'+fn+'(unchecked((uint)('+a+')))','i32','i32')
        if op in (0x79,0x7a,0x7b):
            a=self.wide(stack.pop());fn={0x79:'LeadingZeroCount',0x7a:'TrailingZeroCount',0x7b:'PopCount'}[op]
            return Value('unchecked((ulong)System.Numerics.BitOperations.'+fn+'('+a+'))','i64','i64')
        if op in (0x8d,0x8e,0x8f,0x90):
            a=self.f32(stack.pop());fn={0x8d:'Ceiling',0x8e:'Floor',0x8f:'Truncate'}.get(op)
            return Value(('System.MathF.'+fn+'('+a+')')if fn else'System.MathF.Round('+a+', System.MidpointRounding.ToEven)','float','float')
        if op in (0x96,0x97,0x98):
            b=self.f32(stack.pop());a=self.f32(stack.pop())
            return Value('System.MathF.'+{0x96:'Min',0x97:'Max',0x98:'CopySign'}[op]+'('+a+', '+b+')','float','float')
        if 0x61<=op<=0x66:
            b=self.f64(stack.pop());a=self.f64(stack.pop())
            return Value('('+a+' '+{0x61:'==',0x62:'!=',0x63:'<',0x64:'>',0x65:'<=',0x66:'>='}[op]+' '+b+')','bool','bool')
        if 0x99<=op<=0x9f:
            a=self.f64(stack.pop())
            text={0x99:'System.Math.Abs('+a+')',0x9a:'(-'+a+')',0x9b:'System.Math.Ceiling('+a+')',0x9c:'System.Math.Floor('+a+')',0x9d:'System.Math.Truncate('+a+')',
                  0x9e:'System.Math.Round('+a+', System.MidpointRounding.ToEven)',0x9f:'System.Math.Sqrt('+a+')'}[op]
            return Value(text,'double','double')
        if 0xa0<=op<=0xa6:
            b=self.f64(stack.pop());a=self.f64(stack.pop())
            if op>=0xa4:return Value('System.Math.'+{0xa4:'Min',0xa5:'Max',0xa6:'CopySign'}[op]+'('+a+', '+b+')','double','double')
            temp='greaStateValue'+str(self.ordinal);return Value('('+a+' '+{0xa0:'+',0xa1:'-',0xa2:'*',0xa3:'/'}[op]+' '+b+')','double','double')
        if op in (0xa8,0xa9,0xaa,0xab):
            v=stack.pop();a=self.f32(v)if op in (0xa8,0xa9)else self.f64(v)
            return Value('unchecked((int)('+a+'))'if op in (0xa8,0xaa)else'unchecked((int)(uint)('+a+'))','i32','i32')
        if op in (0xae,0xaf,0xb0,0xb1):
            v=stack.pop();a=self.f32(v)if op in (0xae,0xaf)else self.f64(v)
            return Value('unchecked((ulong)(long)('+a+'))'if op in (0xae,0xb0)else'unchecked((ulong)('+a+'))','i64','i64')
        if op in (0xb4,0xb5):
            a=self.wide(stack.pop());return Value('((float)'+('unchecked((long)('+a+'))'if op==0xb4 else a)+')','float','float')
        if op==0xb6:return Value('((float)'+self.f64(stack.pop())+')','float','float')
        if op in (0xb7,0xb8):
            a=self.integer(stack.pop());return Value('((double)'+(a if op==0xb7 else'unchecked((uint)('+a+'))')+')','double','double')
        if op in (0xb9,0xba):
            a=self.wide(stack.pop());return Value('((double)'+('unchecked((long)('+a+'))'if op==0xb9 else a)+')','double','double')
        if op==0xbb:return Value('((double)'+self.f32(stack.pop())+')','double','double')
        if op==0xbc:return Value('System.BitConverter.SingleToInt32Bits('+self.f32(stack.pop())+')','i32','i32')
        if op==0xbd:return Value('unchecked((ulong)System.BitConverter.DoubleToInt64Bits('+self.f64(stack.pop())+'))','i64','i64')
        if op==0xbe:return Value('System.BitConverter.Int32BitsToSingle('+self.integer(stack.pop())+')','float','float')
        if op==0xbf:return Value('System.BitConverter.Int64BitsToDouble(unchecked((long)('+self.wide(stack.pop())+')))','double','double')
        if op in (0xc0,0xc1):
            a=self.integer(stack.pop());return Value('((int)unchecked(('+('sbyte'if op==0xc0 else'short')+')('+a+')))','i32','i32')
        if op in (0xc2,0xc3,0xc4):
            a=self.wide(stack.pop());return Value('unchecked((ulong)(long)('+{0xc2:'sbyte',0xc3:'short',0xc4:'int'}[op]+')('+a+'))','i64','i64')
        raise ValueError('State IR unsupported instruction '+hex(op))

    def publish_constructed(self, v,built,out,stack):
        for index,alias in list(self.aliases.items()):
            if alias==v:self.aliases[index]=built
        for w,alias in list(self.web_alias.items()):
            if alias==v:self.web_alias[w]=self.bind_alias(w,built,out,'greaAlias'+str(self.ordinal)+'_'+str(self.web_numbers[w]))if self.webs[w].get('crossesScope')else built
        written=set()
        for (w,origin),alias in list(self.definition_values.items()):
            if alias!=v:continue
            d=self.declare(w,built)
            if w not in written:out.append(d['name']+' = '+self.assign(w,d,built,materialized=v)+';');written.add(w)
            self.remember_definition(w,origin,built,d)
        for i,item in enumerate(stack):
            if item==v:stack[i]=built
        self.pending_allocations.pop(v.text,None)
