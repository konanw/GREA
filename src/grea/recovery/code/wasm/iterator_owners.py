"""Source-bound IEnumerator state-machine declarations, never coroutine synthesis."""
import re,struct
from grea.recovery.code.wasm.source_signatures import split_arguments


def is_iterator_name(name):
    return bool(re.fullmatch(r'<[A-Za-z_]\w*>d__\d+|<<[A-Za-z_]\w*>g__[A-Za-z_]\w*\|\d+_\d+>d',name))


def iterator_header(header):
    match = re.fullmatch(r'private sealed class [^ ]+ : (.+)', header)
    return bool(match and sorted(part.strip() for part in match[1].split(',')) ==
                ['IDisposable', 'IEnumerator', 'IEnumerator<object>'])


def cleanup_name(method):
    if method['name'] == 'System.IDisposable.Dispose':
        return 'Dispose'
    if re.fullmatch(r'<>m__Finally\d+', method['name']):
        return 'GreaSourceMethod' + str(method['index'])
    return None


def managed_iterator_name(original, index):
    parent, _, _ = original.rpartition('.')
    return (parent + '.' if parent else '') + 'GreaSourceType' + str(index)


def cleanup_target(owner, method, block):
    """The callable name used by this original iterator's managed declaration."""
    name = cleanup_name(method)
    if (not name or not is_iterator_name(owner['name']) or owner['genericContainerIndex'] >= 0
            or method['declaringType'] != owner['index'] or method['parameterCount']
            or method['flags'] & (0x10 | 0x400) or method['flags'] & 7 != 1):
        return None
    header = re.search(r'^(private sealed class [^\n]+?) // TypeDefIndex: (\d+)$', block, re.M)
    if header and int(header[2]) == owner['index'] and iterator_header(header[1]):
        return name


def field_type(name,depth=0):
    """Place flattened CLR generic arguments on their declaring nested types."""
    if depth>=16:raise ValueError('Iterator field type nesting exceeds budget')
    if name.endswith('[]'):return field_type(name[:-2],depth+1)+'[]'
    if '<'not in name:
        if not re.fullmatch(r'[A-Za-z_][\w.]*',name):raise ValueError('Unsupported iterator field type')
        return name
    head,tail=name.split('<',1)
    if not tail.endswith('>'):raise ValueError('Unsupported iterator field type')
    args=[field_type(a,depth+1)for a in split_arguments(tail[:-1])]
    parts=head.split('.');arities=[int(m[1])if (m:=re.search(r'`(\d+)$',p))else 0 for p in parts]
    if not any(arities):arities[-1]=len(args)
    if not args or sum(arities)!=len(args):raise ValueError('Iterator field generic arity differs')
    result=[];start=0
    for part,count in zip(parts,arities):
        part=re.sub(r'`\d+$','',part)
        if not re.fullmatch(r'[A-Za-z_]\w*',part):raise ValueError('Unsupported iterator field type')
        result.append(part+('<'+', '.join(args[start:start+count])+'>'if count else''));start+=count
    return '.'.join(result)


def render(metadata,raw,owner,header,block,methods,bodies,resolve_type):
    name=owner['name']
    if not is_iterator_name(name):return None
    if not iterator_header(header):raise ValueError('Unsupported iterator interface declaration')
    if owner['genericContainerIndex']>=0:raise ValueError('Generic iterator requires separate lowering')
    fields=metadata['fields'][owner['fieldStart']:owner['fieldStart']+owner['fieldCount']]
    actual={metadata['methods'][r['metadataMethodIndex']]['name']:r for r in methods}
    expected={'.ctor','System.IDisposable.Dispose','MoveNext','System.Collections.Generic.IEnumerator<System.Object>.get_Current','System.Collections.IEnumerator.Reset','System.Collections.IEnumerator.get_Current'}
    extra=set(actual)-expected
    if not expected<=set(actual)or len(actual)!=len(methods)or any(not re.fullmatch(r'<>m__Finally\d+',n)for n in extra):raise ValueError('Iterator member set differs')
    if not {'<>1__state','<>2__current'}<={f['name']for f in fields}:raise ValueError('Iterator state/current identity missing')
    for n,row in actual.items():
        m=metadata['methods'][row['metadataMethodIndex']]
        expected_return='bool' if n=='MoveNext' else 'object' if n.endswith('.get_Current') else 'void'
        spelling=resolve_type(m['returnTypeIndex']).replace('System.Object','object').replace('System.Boolean','bool').replace('System.Void','void')
        if spelling!=expected_return or m['parameterCount']!=int(n=='.ctor') or m['flags']&0x10:raise ValueError('Iterator return/parameter/static identity differs')
        if n in extra and m['flags']&7!=1:raise ValueError('Iterator finally helper is not private')
        if n=='.ctor':
            po,ps=struct.unpack_from('<II',raw,8+10*8);at=m['parameterStart']
            if at<0 or(at+1)*12>ps or resolve_type(struct.unpack_from('<i',raw,po+at*12+8)[0]) not in ('int','System.Int32'):raise ValueError('Iterator constructor state is not original int32')
    native=managed_iterator_name(name,owner['index']);lines=['private sealed class '+native+' : System.Collections.Generic.IEnumerator<object> {'];mapping=[];missing=[]
    for f in fields:
        match=re.search(r'^\s*(public|private|internal|protected) ([^;\n]+) '+re.escape(f['name'])+r'; // 0x[0-9a-fA-F]+$',block,re.M)
        if not match:raise ValueError('Iterator field declaration missing')
        ft=field_type(resolve_type(f['typeIndex']))
        if not re.fullmatch(r'[A-Za-z_][\w.<> ,\[\]]*',ft):raise ValueError('Unsupported iterator field type')
        target=f['name']
        if re.fullmatch(r'<>[124578]__(?:[A-Za-z_]\w*|\d+)|<[A-Za-z_]\w*>5__\d+',target):target='recoveredField'+str(f['index'])
        if not re.fullmatch(r'[A-Za-z_]\w*',target):raise ValueError('Unsupported iterator field identity')
        lines.append('    '+match[1]+' '+ft+' '+target+';')
    def body(n):
        i=actual[n]['metadataMethodIndex']
        if i not in bodies:missing.append(i);return 'throw new System.NotSupportedException("GREA unrecovered source method '+str(i)+'");'
        return bodies[i]
    for original,signature,nativename in [('.ctor','public '+native+'(int greaState)','.ctor'),('System.IDisposable.Dispose','public void Dispose()','Dispose'),('MoveNext','public bool MoveNext()','MoveNext'),('System.Collections.IEnumerator.Reset','public void Reset()','Reset')]:
        row=actual[original];method=metadata['methods'][row['metadataMethodIndex']]
        if method['parameterCount']!=int(original=='.ctor')or method['flags']&0x10:raise ValueError('Iterator method shape differs')
        lines.append('    '+signature+' { '+body(original)+' }');mapping.append(dict(metadataMethodIndex=method['index'],sourceName=original,nativeName=nativename))
    generic='System.Collections.Generic.IEnumerator<System.Object>.get_Current';plain='System.Collections.IEnumerator.get_Current'
    # Keep separate explicit getters, not one guessed shared implementation.
    lines.append('    object System.Collections.Generic.IEnumerator<object>.Current { get { '+body(generic)+' } }')
    lines.append('    object System.Collections.IEnumerator.Current { get { '+body(plain)+' } }')
    for original in (generic,plain):mapping.append(dict(metadataMethodIndex=actual[original]['metadataMethodIndex'],sourceName=original,nativeName=original))
    for original in sorted(extra):
        i=actual[original]['metadataMethodIndex'];target=cleanup_name(metadata['methods'][i])
        lines.append('    private void '+target+'() { '+body(original)+' }')
        mapping.append(dict(metadataMethodIndex=i,sourceName=original,nativeName=target))
    lines.append('}');return '\n'.join(lines)+'\n',missing,mapping
