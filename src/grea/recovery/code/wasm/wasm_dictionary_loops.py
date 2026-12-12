"""Decode a source-bound, delegate-fed List-to-Dictionary loop."""
from collections import defaultdict
import json
import re
import struct

from .owner_declarations import method_rows
from .wasm_exception_regions import flatten
from .wasm_generic_facts import arguments_key, closed, type_key
from .wasm_metadata_guards import rewrite
from .wasm_record_structures import instructions, tree
from .wasm_shared_constructors import bound_specializations, template_layout
from .wasm_shared_events import effective_entries
from .wasm_shared_virtuals import dispatch_slots, vtable_reader
from .wasm_state_frames import extract, strip_dispatch_register
from .wasm_state_ir import csharp_type


def get(index):
    return (0x20,index)


def put(index):
    return (0x21,index)


def word(value):
    return (0x41,value)


def read_word(offset):
    return (0x28,2,offset)


def write_word(offset):
    return (0x36,2,offset)


CONTEXT = [get(2),read_word(16),read_word(96)]
# A value key stays in its own unboxed stack cell when it is used by ToString.
KEY_MEMORY = {
    5: (1,0x3A,0x2D,0), 7: (2,0x3B,0x2F,1),
    8: (4,0x36,0x28,2), 9: (4,0x36,0x28,2), 11: (8,0x37,0x29,3),
}


class Shape:
    def __init__(self, code):
        self.rows = code
        self.at = 0
        self.calls = defaultdict(list)

    def take(self,*rows):
        if self.rows[self.at:self.at+len(rows)] != list(rows):
            raise ValueError('Expected collection operation at '+str(self.at))
        self.at += len(rows)

    def operand(self,op):
        if self.at >= len(self.rows) or self.rows[self.at][0]!=op:
            raise ValueError('Missing collection operand at '+str(self.at))
        row = self.rows[self.at]
        self.at += 1
        return row

    def local(self):
        return self.operand(0x21)[1]

    def call(self,role,params,results):
        if self.rows[self.at][0] == 0x10:
            key = ('direct',self.operand(0x10)[1],0)
        else:
            slot = self.operand(0x41)[1]
            shape = self.operand(0x11)
            if shape[2]!=0:
                raise ValueError('Unexpected collection helper table')
            key = ('indirect',slot,shape[1])
        self.calls[role].append((key,dict(params=params,results=results)))

    def indirect(self,role,params,results):
        _, index, table = self.operand(0x11)
        if table!=0:
            raise ValueError('Unexpected context table')
        self.calls[role].append((index,dict(params=params,results=results)))

    def field(self,owner):
        self.take(get(owner))
        op, align, offset = self.operand(0x28)
        if align != 2 or offset % 4:
            raise ValueError('Unaligned collection reference field')
        return offset

    def usage(self):
        address = self.operand(0x41)[1]
        self.take(read_word(0))
        return address

    def context(self, *, adjusted=False):
        self.take(*CONTEXT)
        if adjusted and self.rows[self.at][0] == 0x41:
            offset = -self.operand(0x41)[1]
            self.take((0x6B,),read_word(0))
        else:
            _, align, offset = self.operand(0x28)
            if align != 2:
                raise ValueError('Unaligned collection context record')
        if not 0 <= offset < 4096 or offset%4:
            raise ValueError('Collection context slot outside record')
        return offset//4

    def klass(self):
        self.take(*CONTEXT)
        slot = self.operand(0x41)[1]
        self.call('class-lookup',[127,127],[127])
        return slot

    def method(self,role,params,results,*,adjusted=False):
        slot=self.context(adjusted=adjusted)
        if self.context(adjusted=adjusted)!=slot:
            raise ValueError('Collection method and pointer use different entries')
        self.take(read_word(4))
        self.indirect(role,params,results)
        return slot


def program(code, frame, kind, locals_):
    p = Shape(code)
    if kind not in KEY_MEMORY and (kind!=28 or frame):
        raise ValueError('Unknown source dictionary key representation')
    key_abi=0x7e if kind==11 else 0x7f
    memory = None
    if frame:
        size,write,read,memory_align = KEY_MEMORY[kind]
        fp = frame['local']
        if not 3 <= fp < 3+len(locals_) or locals_[fp-3]!=127:
            raise ValueError('Collection stack pointer overwrites a managed argument')
        p.take(get(fp),((0x42 if size==8 else 0x41),0))
        memory = p.operand(write)
        key_offset = memory[2]
        if memory[1]!=memory_align or key_offset%size or not 0 <= key_offset <= frame['size']-size:
            raise ValueError('The key does not fit its aligned private frame')
    elif kind != 28:
        raise ValueError('Value dictionary keys require an unboxed source frame')
    key_handle = p.context()
    handle = p.local()
    type_usage = p.usage()
    p.call('type-init',[127],[])
    p.take((0x02,),get(handle),word(0))
    p.call('runtime-type',[127,127],[127])
    type_field = p.field(0)
    p.take((0x46,),(0x04,),word(0))
    p.call('comparer',[127],[127])
    comparer = p.local()
    dictionary_class = p.klass()
    p.call('object-allocation',[127],[127])
    dictionary = p.local()
    comparer_ctor = p.context()
    p.take(read_word(4))
    pointer = p.local()
    if min(handle,comparer,dictionary,pointer)<3:
        raise ValueError('Collection initialization overwrites an incoming argument')
    p.take(get(dictionary),get(comparer))
    comparer_class = p.klass()
    p.call('checked-cast',[127,127],[127])
    if p.context()!=comparer_ctor:
        raise ValueError('Collection constructor MethodInfo differs from saved table target')
    p.take(get(pointer))
    p.indirect('comparerConstructor',[127,127,127],[])
    p.take((0x0c,1),(0x0b,))
    if p.klass()!=dictionary_class:
        raise ValueError('Constructor branches allocate different dictionary classes')
    p.call('object-allocation',[127],[127])
    p.take(put(dictionary),get(dictionary))
    plain_ctor = p.method('constructor',[127,127],[])
    p.take((0x0b,),get(0),get(dictionary))
    _,align,dictionary_field = p.operand(0x36)
    if align!=2 or dictionary_field%4:
        raise ValueError('Unaligned dictionary field')
    interface_slot = p.operand(0x41)[1]
    interface_class = p.klass()
    p.take(get(1))
    p.call('list-interface',[127]*3,[127])
    source_list = p.local()
    p.take(word(0))
    index = p.local()
    p.take((0x03,),get(source_list))
    count = p.method('count',[127,127],[127])
    p.take(get(index),(0x4a,),(0x04,),get(source_list),get(index))
    item_at = p.method('item',[127]*3,[127])
    item = p.local()
    filter_field = p.field(0)
    filter_obj = p.local()
    p.take((0x02,),get(filter_obj),(0x04,),get(filter_obj),get(item))
    filter_call = p.method('filter',[127]*3,[127])
    p.take((0x45,),(0x0d,1),(0x0b,))
    convert_field = p.field(0)
    p.take(get(item))
    convert = p.method('convert',[127]*3,[key_abi],adjusted=True)
    key = p.local()
    if frame:
        p.take(get(fp),get(key),memory)
    if p.field(0)!=dictionary_field:
        raise ValueError('Membership reads another dictionary field')
    p.take(get(key))
    contains = p.method('contains',[127,key_abi,127],[127])
    p.take((0x04,))
    object_array = p.usage()
    p.take(word(2))
    p.call('array-allocation',[127,127],[127])
    args = p.local()
    item_handle = p.context()
    item_type = p.local()
    if p.usage()!=type_usage:
        raise ValueError('Runtime Type initialization differs between paths')
    p.call('type-init',[127],[])
    to_string_slot = p.operand(0x41)[1]
    p.take(get(item_type),word(0))
    p.call('runtime-type',[127,127],[127])
    p.call('virtual-string',[127,127],[127])
    display = p.local()
    p.take(get(args),get(display))
    p.call('array-store-check',[127,127],[])
    p.take(get(args),get(display),write_word(16))
    constrained = None
    if frame:
        p.take(get(fp),word(key_offset),(0x6a,))
        constrained = p.context()
        p.call('value-string',[127,127],[127])
    else:
        p.take(word(to_string_slot),get(key))
        p.call('virtual-string',[127,127],[127])
    key_text = p.local()
    p.take(get(args),get(key_text))
    p.call('array-store-check',[127,127],[])
    p.take(get(args),get(key_text),write_word(20))
    logger = p.usage()
    p.call('logger-init',[127],[])
    text = p.usage()
    p.take(get(args),word(0))
    p.call('logger',[127]*3,[])
    p.take((0x0c,1),(0x0b,))
    if p.field(0)!=dictionary_field:
        raise ValueError('Insert writes another dictionary field')
    if frame:
        p.take(get(fp),(read,memory_align,key_offset))
    else:
        p.take(get(key))
    p.take(get(item))
    add = p.method('add',[127,key_abi,127,127],[])
    p.take((0x0b,),get(index),word(1),(0x6a,),put(index),(0x0c,1),(0x0b,),(0x0b,),
           get(source_list),(0x0f,),(0x0b,))
    if p.at!=len(code):
        raise ValueError('Trailing collection operations')
    # All locals are set only at the points consumed above. At each path we
    # hold distinct values until their final use (the logger path exits early).
    lifetimes = [
        (handle,), (comparer,dictionary,pointer), (dictionary,),
        (source_list,index,item), (source_list,index,item,filter_obj),
        (source_list,index,item,key), (source_list,index,args,item_type),
        (source_list,index,args,display), (source_list,index,args,key_text),
    ]
    if not frame:
        lifetimes.extend([(source_list,index,args,item_type,key),(source_list,index,args,display,key)])
    for live in lifetimes:
        if len(set(live))!=len(live) or any(n in (0,2) or n>=3+len(locals_) or frame and n==fp for n in live):
            raise ValueError('Collection local lifetime overlaps')
    non_key_uses = [handle,comparer,dictionary,pointer,source_list,index,item,filter_obj,args,item_type,display,key_text]
    if any(locals_[n-3]!=127 for n in non_key_uses if n>=3):
        raise ValueError('Collection reference or counter is not a wasm32 local')
    if key<3 or locals_[key-3]!=key_abi:
        raise ValueError('Collection key local has the wrong ABI')
    return dict(calls=dict(p.calls),context=dict(keyHandle=key_handle,dictionary=dictionary_class,comparer=comparer_class,
                 comparerConstructor=comparer_ctor,constructor=plain_ctor,interface=interface_class,count=count,item=item_at,
                 filter=filter_call,convert=convert,contains=contains,itemHandle=item_handle,constrained=constrained,add=add),
                fields=dict(type=type_field,dictionary=dictionary_field,filter=filter_field,convert=convert_field),
                usages=dict(type=type_usage,objectArray=object_array,logger=logger,text=text),interfaceSlot=interface_slot,
                toStringSlot=to_string_slot,keyFrameSlot=key_offset if frame else None)


def recover(method, owner, *, resolver, blocks, registrations, slots, functions, modules, data, types, imports,
            bindings, specifications, method_spec, sharing, variants, reference, context, initializer, initializer_alias,
            substitute, ancestors, scalar_width, assembly, property_of, primitive_types, bind_helpers):
    """Join all registered key ABIs only when the recovered managed operations coincide."""
    if (not registrations or owner['genericContainerIndex'] < 0 or method['genericContainerIndex'] >= 0
            or method['flags']&0x2450 != 0x40 or method['parameterCount'] != 1 or owner['declaringIl2CppTypeIndex'] >= 0):
        return None
    md, raw = resolver.metadata, resolver.raw_metadata
    index, owner_index = method['index'], owner['index']
    def require(ok, reason):
        if not ok:
            raise ValueError('Shared dictionary loop: '+reason)

    core = ('mscorlib.dll','System.Private.CoreLib.dll','System.Collections.dll','System.Runtime.dll')
    def builtin(td,name):
        definition = td.get('definition',td).get('typeDefinitionIndex')
        return definition is not None and resolver.name(definition)==name and assembly(definition) in core

    # Cheap declaration filter before opening each specialization.
    result = resolver.registered_type(method['returnTypeIndex'])
    if not builtin(result,'System.Collections.Generic.List`1') or len(result.get('arguments',()))!=1:
        return None
    item, = result['arguments']
    if item.get('genericContainerIndex') != owner['genericContainerIndex'] or item.get('number') != 1:
        return None
    inputs, size = struct.unpack_from('<II',raw,8+10*8)

    def signature(m,args=()):
        start, count = m['parameterStart'],m['parameterCount']
        require(not count or 0<=start and (start+count)*12<=size,'parameters outside original metadata')
        ps = [struct.unpack_from('<i',raw,inputs+12*(start+i)+8)[0] for i in range(count)]
        info = [resolver.registered_type(i) for i in [*ps,m['returnTypeIndex']]]
        require(not any(t.get('byRef') or t.get('pinned') for t in info),'indirect managed parameter')
        values = [substitute(t,(args,[])) for t in info] if args else info
        return values[:-1],values[-1]

    (input_type,), _ = signature(method)
    interface = input_type.get('definition',{}).get('typeDefinitionIndex')
    if (interface is None or not md['types'][interface]['flags']&0x20
            or arguments_key(input_type['arguments']) != arguments_key([item])):
        return None
    declaration = method_rows(md,owner,blocks[owner_index])[index-owner['methodStart']]['signature']
    p_name = re.fullmatch(r'[^()]+\([^()]+\s+(@?[A-Za-z_]\w*)\)\s*\{\s*\}',declaration)
    require(p_name is not None,'unrepresentable input argument')
    entries = effective_entries(registrations,slots,functions,modules,data,types,imports,bindings,
                                abi=dict(params=[127]*3,results=[127]))
    implementations = []
    source = None
    deps = set()
    for (spec,slot,sh,fn), shadowed in sorted(entries.items()):
        cb = modules[sh][fn]
        require(cb['bytes']<=2048,'loop exceeds source proof budget')
        mi, arguments, method_args = method_spec(spec)
        require(mi==index and not method_args and len(arguments)==2 and all(map(closed,arguments))
                and reference(arguments[1]),'item specialization is not a reference')
        concrete_key = arguments[0]
        kind = concrete_key['typeKind'] if not reference(concrete_key) else 28
        ops, locals_ = instructions(data[sh][cb['offset']:cb['offset']+cb['bytes']],state_constants=True,
                                     typed_locals=True,object_abi=True)
        find = bindings[sh]['globals']
        for reg, entry in enumerate(find):
            if entry==dict(module='wasm_split',name='__wasm_split_waitTableId',type=127,mutable=1):
                ops = strip_dispatch_register(ops,reg)
        code, frame = extract(ops)
        if frame:
            reg = frame['globalIndex']
            require(reg<len(find) and find[reg].get('type')==127 and find[reg].get('mutable')==1
                    and (find[reg].get('module'),find[reg].get('name')) in (('env','__stack_pointer'),('primary','global$0')),
                    'spill uses an unproved stack pointer')
            stack = get(frame['local'])
            restore = [stack,word(frame['size']),(0x6A,),(0x24,reg)]
            require(ops[-7:-3]==restore and ops[-3][0]==0x20 and ops[-2:]==[(0x0F,),(0x0B,)]
                    and ops.count((0x24,reg))==2,'private key frame does not dominate the loop and final return')
        initial = []
        nodes = rewrite(tree(code),initializer(sh),resolver.usage,initial,lambda call:initializer_alias(sh,**call))
        shape = program(flatten(nodes)+[(0x0B,)],frame,kind,locals_)
        guard = {row['address']:row['usage'] for row in initial if row['guard']['path']==[0]}
        require(all(at in guard for at in shape['usages'].values()),'metadata usage is not initialized')
        usage = {name:guard[at] for name,at in shape['usages'].items()}
        require(all(usage[role]['kind']=='type-info' for role in ('type','objectArray','logger')),
                'runtime class operands are not original type-info slots')
        ctx_proof = {}

        def from_context(role, expected):
            td, proof = context(owner_index,shape['context'][role],expected)
            ctx_proof[role] = proof
            return td

        key = from_context('keyHandle','type')
        require(key.get('genericContainerIndex')==owner['genericContainerIndex'] and key.get('number')==0,
                'type token does not identify the declaring key parameter')
        require(type_key(from_context('itemHandle','type'))==type_key(item),'type token is not the loop item')
        dictionary = from_context('dictionary','class')
        require(builtin(dictionary,'System.Collections.Generic.Dictionary`2')
                and arguments_key(dictionary['arguments'])==arguments_key([key,item]),'dictionary class does not use the original key and item')
        comparison = from_context('comparer','class')
        require(builtin(comparison,'System.Collections.Generic.IEqualityComparer`1')
                and arguments_key(comparison['arguments'])==arguments_key([key]),'comparer is not for the original key')
        require(type_key(from_context('interface','class'))==type_key(input_type),'list receiver interface differs from the method parameter')
        chain = dict(ancestors(owner_index,arguments))
        layout = template_layout(resolver,blocks,owner,specialize=lambda i,td:substitute(td,(chain[i],[])),scalar_width=scalar_width)
        fields = {}
        for role, offset in shape['fields'].items():
            matches = [f for f in layout if f['typeIndex']==owner_index and f['offset']==offset and f['width']==4]
            require(len(matches)==1,'ambiguous original collection field')
            f = md['fields'][matches[0]['fieldIndex']]
            require(re.fullmatch(r'[A-Za-z_]\w*',f['name']),'unrepresentable field name')
            fields[role] = (f['index'],f['name'],resolver.registered_type(f['typeIndex']))
            type_table = resolver.image.word(resolver.registration+28)
            attrs = resolver.image.word(resolver.image.word(type_table+4*f['typeIndex'])+4)&0xffff
            require(not attrs&0x50 and (role!='dictionary' or not attrs&0x20),'collection field cannot be accessed directly')
        for role,expected in (('type',usage['type']['type']),('dictionary',dictionary)):
            require(type_key(fields[role][2])==type_key(expected),'registered collection field differs from its use')
        require(builtin(fields['type'][2],'System.Type') and usage['text']['kind']=='string-literal'
                and usage['objectArray']['type'].get('typeKind')==29
                and usage['objectArray']['type']['element']['typeKind']==28,'type guard or logging operands differ')

        members = {}
        def member(role,receiver,name,args,returns):
            callee_spec = from_context(role,'method')
            mid,cargs,margs = method_spec(callee_spec)
            f = md['methods'][mid]
            expected_owner = receiver.get('definition',{}).get('typeDefinitionIndex')
            ps,ret = signature(f,cargs)
            require(expected_owner==f['declaringType'] and not margs and f['genericContainerIndex']<0
                    and not f['flags']&0x10 and f['flags']&7==6
                    and arguments_key(cargs)==arguments_key(receiver['arguments']) and f['name']==name
                    and arguments_key(ps)==arguments_key(args)
                    and (ret['typeKind']==returns if isinstance(returns,int) else type_key(ret)==type_key(returns)),
                    'rgctx member identity or signature differs for '+role)
            require(all(types[sh].get(type_index)==abi for type_index,abi in shape['calls'][role]),'native context ABI differs for '+role)
            members[role] = mid
        integer = dict(typeKind=8,name='int')
        member('comparerConstructor',dictionary,'.ctor',[comparison],1)
        member('constructor',dictionary,'.ctor',[],1)
        member('count',result,'get_Count',[],8)
        member('item',result,'get_Item',[integer],item)
        member('contains',dictionary,'ContainsKey',[key],2)
        member('add',dictionary,'Add',[key,item],1)
        for role,returns in (('filter',2),('convert',key)):
            delegate = fields[role][2]
            definition = delegate.get('definition',{}).get('typeDefinitionIndex')
            require(definition is not None and resolver.registered_type(md['types'][definition]['parentTypeIndex'])['name']=='System.MulticastDelegate',
                    'callback field is not the original delegate')
            member(role,delegate,'Invoke',[item],returns)
        candidates = [m for m in md['methods'][md['types'][interface]['methodStart']:
                      md['types'][interface]['methodStart']+md['types'][interface]['methodCount']]
                      if m['slot']==shape['interfaceSlot'] and m['flags']&0x40 and m['flags']&7==6]
        require(len(candidates)==1,'list interface slot is ambiguous')
        get_list, = candidates
        ps, ret = signature(get_list,input_type['arguments'])
        prop = property_of(get_list,get_list['index'],[])
        require(not ps and type_key(ret)==type_key(result) and prop is not None,'list interface slot is not its original property')
        members['sourceList'] = get_list['index']
        vtable = vtable_reader(raw,md['types'])
        string_entry = vtable(primitive_types['object'],shape['toStringSlot'])
        require(string_entry and string_entry[0]==3,'Object string slot missing')
        to_string = md['methods'][string_entry[1]]
        require(to_string['name']=='ToString' and to_string['declaringType']==primitive_types['object']
                and to_string['slot']==shape['toStringSlot'] and signature(to_string)[1]['typeKind']==14
                and not to_string['parameterCount'],
                'virtual display target differs from Object.ToString')
        if frame:
            constrained = from_context('constrained','constrained-method')
            require(type_key(constrained['receiver'])==type_key(key)
                    and constrained['target']['metadataMethodIndex']==to_string['index'],'value display uses another constrained method')
        helpers = bind_helpers(owner_index,sh,shape,usage,concrete_key,to_string['index'])
        comparer = helpers['comparer']
        logger = helpers['logger']
        deps.update([*members.values(), comparer['metadataMethodIndex'],logger['metadataMethodIndex'],to_string['index']])
        if frame:
            deps.add(helpers['value-string']['metadataMethodIndex'])
        params = p_name[1].lstrip('@')
        name = {role:'this.@'+f[1] for role,f in fields.items()}
        key_name, item_name = key['name'],item['name']
        dict_name = csharp_type(dictionary['name'])
        compare_name = csharp_type(comparison['name'])
        require(dict_name and compare_name and all(re.fullmatch(r'[A-Za-z_]\w*',x) for x in (key_name,item_name)),
                'unrepresentable open collection types')
        require(not {params,key_name,item_name} & {'greaRows','greaIndex','greaItem','greaFilter','greaKey'},
                'local names clash with the original declaration')
        comparer_name = comparer['owner']+'.@'+comparer['propertyName']
        logger_name = logger['owner']+'.@'+logger['name']
        current = (
            f'{name["dictionary"]} = object.ReferenceEquals(typeof({key_name}), {name["type"]})\n'
            f'    ? new {dict_name}(({compare_name})(object){comparer_name})\n'
            f'    : new {dict_name}();\n'
            f'var greaRows = @{params}.@{prop["propertyName"]};\n'
            'for (int greaIndex = 0; greaIndex < greaRows.Count; greaIndex = unchecked(greaIndex + 1)) {\n'
            '    var greaItem = greaRows[greaIndex];\n'
            f'    var greaFilter = {name["filter"]};\n'
            '    if (!object.ReferenceEquals(greaFilter, null) && !greaFilter(greaItem)) continue;\n'
            f'    var greaKey = {name["convert"]}(greaItem);\n'
            f'    if ({name["dictionary"]}.ContainsKey(greaKey)) {{\n'
            f'        {logger_name}({json.dumps(usage["text"]["text"],ensure_ascii=True)}, new object[] {{ typeof({item_name}).ToString(), greaKey.ToString() }});\n'
            '    } else {\n'
            f'        {name["dictionary"]}.Add(greaKey, greaItem);\n'
            '    }\n}\nreturn greaRows;'
        )
        require(source is None or current==source,'registered key ABIs have different managed effects')
        source = current
        implementations.append(dict(methodSpecIndex=spec,slot=slot,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],
                                    keyType=concrete_key['name'],frame=frame,keyFrameSlot=shape['keyFrameSlot'],
                                    context=ctx_proof,metadataInitializers=initial,fields={role:f[0] for role,f in fields.items()},
                                    interfaceSlot=shape['interfaceSlot'],methodDefinitions=members,helpers=helpers,shadowedForwarders=shadowed))
    bindings_proof = bound_specializations([n for n,_ in specifications],{row['methodSpecIndex'] for row in implementations},
                                          method_spec,sharing,variants)
    first = implementations[0]
    return dict(type=md['qualifiedNames'][owner_index],typeIndex=owner_index,metadataMethodIndex=index,token=method['token'],
                signature=declaration,qualifiedSignature=declaration,kind='shared-generic-dictionary-loop',source=source,
                **{k:first[k] for k in ('slot','segmentSha256','functionIndex','sha256')},sharedImplementations=implementations,
                sharedSpecifications=bindings_proof,virtualDispatch=dispatch_slots(raw,md['types'],method,
                    {row['methodSpecIndex'] for row in bindings_proof},registered_owner=True),
                fields=[],fieldBindings=[],parameterBindings=[],dependenciesNotClaimedRestored=sorted(deps),
                requiredRuntimeSupport=[],fragment=f'fragments/{index}.cs.txt')
