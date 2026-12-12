"""Bind straight-line native marshalling to verified JavaScript receiver calls."""
import json
import re

from grea.kernel.io import encoded, sha


def wrapper(ops, local_types, native, imported, helpers, declaration, *, buffer_contract=False, values=False):
    head, _, tail = declaration.partition('(')
    modifiers = head.split()
    result = modifiers[-2]
    if values and result == 'bool' and 'extern' in modifiers and 'static' in modifiers:
        # A parameterless query: the wrapper compares the import's i32 with zero and returns that.
        abi = dict(params=[], results=[0x7f])
        if (tail.partition(')')[0].strip() or local_types or imported['signature'] != abi
                or native not in (abi, dict(abi, params=[0x7f]))
                or ops != [(0x10, imported['functionIndex']), (0x41, 0), (0x47,), (0x0f,), (0x0b,)]):
            raise ValueError('Unsupported optional host value wrapper')
        return dict(parameters=[], result='bool')
    if ('extern' not in modifiers or 'static' not in modifiers or result not in ('int','void')
            or len(ops)>128 or ops[-1:]!=[(0x0b,)]):
        raise ValueError('Unsupported optional host declaration')
    args = []
    parameters = tail.partition(')')[0].strip()
    kinds = r'int|float|string|byte\[\]' if buffer_contract else r'int|float|string'
    for index, part in enumerate(parameters.split(',') if parameters else ()):
        match = re.fullmatch(r'('+kinds+r')(?:\s+@?([A-Za-z_]\w*))?', part.strip())
        if not match or index>=8:
            raise ValueError('Unsupported optional host parameter')
        args.append(dict(type=match[1], name=match[2] or 'greaArg'+str(index)))
    if len({a['name'] for a in args})!=len(args):
        raise ValueError('Duplicate optional host parameter')
    types = [0x7d if a['type']=='float' else 0x7f for a in args]
    abi = dict(params=types, results=[0x7f] if result=='int' else [])
    if imported['signature']!=abi or native not in (abi,dict(abi,params=types+[0x7f])):
        raise ValueError('Optional host ABI differs')
    local_abi = list(native['params']) + list(local_types)
    values = {i:('argument',i) for i in range(len(args))}
    strings = [i for i,a in enumerate(args) if a['type']=='string']
    arrays = [i for i,a in enumerate(args) if a['type']=='byte[]']
    expected = [('pointer' if i in strings else 'array-data' if i in arrays else 'argument', i)
                for i in range(len(args))]
    if strings and (helpers.get('stringToUtf8') is None or helpers.get('freeUtf8') is None
                    or len({helpers['stringToUtf8'],helpers['freeUtf8'],imported['functionIndex']})!=3):
        raise ValueError('Distinct reviewed UTF-8 helpers required')
    stack, encoded_args, released = [], [], []
    invoked = False
    rows = ops[:-1]
    if rows[-1:]==[(0x0f,)]:
        rows=rows[:-1]
    at = 0
    while at < len(rows):
        row = rows[at]
        op=row[0]
        pointer = values.get(row[1]) if op==0x20 else None
        if (pointer and pointer[0]=='argument' and pointer[1] in arrays and not invoked
                and rows[at:at+6]==[row, (0x41,16), (0x6a,), (0x41,0), row, (0x1b,)]):
            # IL2CPP wasm32 byte[] passes zero for null, or the bytes after
            # its array header. No managed length or implicit copy is passed.
            stack.append(('array-data', pointer[1]))
            at += 6
            continue
        if op==0x20 and row[1] in values:
            stack.append(values[row[1]])
        elif op==0x21 and stack and row[1]<len(local_abi):
            value=stack.pop()
            kind=types[value[1]] if value[0]=='argument' else 0x7f
            if local_abi[row[1]]!=kind:
                raise ValueError('Optional host temporary type differs')
            values[row[1]]=value
        elif row==(0x10,imported['functionIndex']) and not invoked and stack==expected:
            invoked=True
            stack=[('result',0)] if result=='int' else []
        elif strings and row==(0x10,helpers['stringToUtf8']) and not invoked and stack:
            kind,index=stack.pop()
            if kind!='argument' or index not in strings or index in encoded_args:
                raise ValueError('Optional host string conversion differs')
            encoded_args.append(index)
            stack.append(('pointer',index))
        elif strings and row==(0x10,helpers['freeUtf8']) and invoked and stack:
            kind,index=stack.pop()
            if kind!='pointer':
                raise ValueError('Optional host release is not the marshalled pointer')
            released.append(index)
        else:
            raise ValueError('Unsupported optional host wrapper instruction or argument order')
        at += 1
    if (not invoked or encoded_args!=strings or released!=strings
            or stack!=([('result',0)] if result=='int' else [])):
        raise ValueError('Optional host return or string lifetime differs')
    layout = [dict(parameter=i, payloadOffset=16, nullPointer=0, elementBytes=1) for i in arrays]
    return dict(parameters=args, result=result, **({'arrayMarshalling':layout} if layout else {}))


def consumers(mapping, program, save):
    cls='SourceHostCalls'+sha(encoded([mapping['sourceSha256'],mapping['imports']]))[:20]
    calls, fields, entries, web = {}, {}, [], []
    for i,row in enumerate(mapping['imports']):
        entry=cls+'Call'+str(i)
        types=row['parameters']
        args=['arg'+str(n) for n in range(len(types))]
        signature=', '.join(t+' '+a for t,a in zip(types,args))
        raw=', '.join(args)
        required='requiredCalls' in row
        if 'optionalValue' in row:
            # `!!receiver && receiver.member`: no receiver or no member is false, as the import's i32 was zero.
            member='Read_'+row['optionalValue']
            if fields.setdefault(member,'System.Func<bool>')!='System.Func<bool>':
                raise ValueError('One host member has incompatible signatures')
            entries.extend(['#if UNITY_WEBGL && !UNITY_EDITOR',
                            '        [System.Runtime.InteropServices.DllImport("__Internal")]',
                            '        private static extern int '+entry+'();',
                            '#endif','        public static bool Call'+str(i)+'() {',
                            '#if UNITY_WEBGL && !UNITY_EDITOR','            return '+entry+'() != 0;','#else',
                            '            var read = Current?.'+member+';',
                            '            return read != null && read();','#endif','        }'])
            key=row['module']+'.'+row['name']
            web.append(entry+': function(){return ('+program.decode().strip()+')['+json.dumps(key)+']();}')
            calls[row['module'],row['name']]='Call'+str(i)
            continue
        sequence=row['requiredCalls'] if required else [
            dict(member=row['optionalMember'],arguments=list(range(len(types))))]
        converted=args.copy()
        managed=[]
        if required:
            for index in row['decodedArguments']:
                converted[index]='text'+str(index)
                managed.append('            var '+converted[index]+' = Decode('+args[index]+');')
        else:
            converted=['Decode('+a+')' if t=='string' else a for t,a in zip(types,args)]
        for call in sequence:
            member='On_'+call['member']
            indices=call['arguments']
            parameters=', '.join(types[n] for n in indices)
            action='System.Action'+('<'+parameters+'>' if parameters else '')
            if fields.setdefault(member,action)!=action:
                raise ValueError('One host member has incompatible signatures')
            values=', '.join(converted[n] for n in indices)
            if required:
                managed.append('            Current.'+member+'('+values+');')
            else:
                managed.extend(['            var callback = Current?.'+member+';',
                                '            if (callback != null) callback('+values+');'])
        result=row['result']
        ret='return ' if result=='int' else ''
        entries.extend(['#if UNITY_WEBGL && !UNITY_EDITOR',
                        '        [System.Runtime.InteropServices.DllImport("__Internal")]',
                        '        private static extern '+result+' '+entry+'('+signature+');',
                        '#endif','        public static '+result+' Call'+str(i)+'('+signature+') {',
                        '#if UNITY_WEBGL && !UNITY_EDITOR','            '+ret+entry+'('+raw+');','#else',
                        *managed])
        if result=='int':
            entries.append('            return 0;')  # The source wrapper falls through with undefined; the WASM import coerces it to i32.
        entries.extend(['#endif','        }'])
        key=row['module']+'.'+row['name']
        web.append(entry+': function('+raw+'){'+ret+'('+program.decode().strip()+')['+json.dumps(key)+']('+raw+');}')
        calls[row['module'],row['name']]='Call'+str(i)
    lines=['namespace Grea.Recovery {','    public static class '+cls+' {','        public sealed class Callbacks {']
    lines.extend('            public '+action+' '+name+';' for name,action in sorted(fields.items()))
    lines.extend(['        }','        public static Callbacks Current;'])
    if any('string' in row['parameters'] for row in mapping['imports']):
        lines.extend(['        private static string Decode(string value) {'])
        if mapping.get('decoderWarning'):
            lines.extend(['            if (!warned) { warned = true; UnityEngine.Debug.LogWarning('+json.dumps(mapping['decoderWarning'])+'); }'])
        lines.extend(['            if (value == null) return string.Empty;',
                      "            int end = value.IndexOf('\\0');",
                      '            string text = end < 0 ? value : value.Substring(0, end);',
                      '            return System.Text.Encoding.UTF8.GetString(System.Text.Encoding.UTF8.GetBytes(text));',
                      '        }'])
        if mapping.get('decoderWarning'):
            lines.append('        private static bool warned;')
    lines+=entries+['    }','}','']
    support=save(cls+'.cs','\n'.join(lines).encode())
    plugin=save(cls+'.jslib',('mergeInto(LibraryManager.library,{\n'+',\n'.join(web)+'\n});\n').encode())
    return cls,calls,support,plugin
