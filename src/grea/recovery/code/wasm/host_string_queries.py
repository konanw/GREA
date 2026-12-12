"""Prove the lifetime of a host-owned string and emit managed and browser consumers."""
import json
import re

from grea.kernel.io import encoded, sha


def validate_linkage(target, link, name_pattern):
    required = {'frameworkModule','importTable','initializerModule','optionsObject','serializedObject','stringEncoder'}
    services = {'snapshotCache','snapshotQuery'}
    if set(target) != {'platform'} or link.keys() not in (required, required | services):
        raise ValueError('Expected the original string getter, serializer, encoder and optional cached host query')
    names = {k:link[k] for k in set(link)-{'frameworkModule','importTable','initializerModule'}}
    if any(not isinstance(v,str) or not re.fullmatch(name_pattern+r'\.'+name_pattern,v,re.ASCII) for v in names.values()):
        raise ValueError('Expected named host string-query bindings')
    config, serialized = (names[k].split('.') for k in ('optionsObject','serializedObject'))
    roots = [config[0],names['stringEncoder'].split('.')[0],*(names[k].split('.')[0] for k in sorted(services & names.keys()))]
    if (config[0] != serialized[0] or config[1] == serialized[1] or len(set(roots)) != len(roots)
            or any(part in {'__proto__','constructor','prototype','JSON','HEAPU8','_malloc','lengthBytesUTF8',
                            'stringToUTF8','stringToUTF8Array'} for v in names.values() for part in v.split('.'))):
        raise ValueError('String query bindings overlap or shadow the source environment')


def return_wrapper(ops, locals_, native, imp, declaration, segment, segments, slots, tables, types):
    head, _, tail = declaration.partition('(')
    words = head.split()
    if (not {'extern','static'} <= set(words) or len(words)<3 or words[-2] not in ('string','System.String')
            or tail.partition(')')[0].strip() or imp['signature'] != dict(params=[],results=[127])
            or native not in (imp['signature'], dict(params=[127],results=[127]))):
        raise ValueError('Expected a static parameterless string import')
    values = native['params'] + list(locals_)
    if len(ops)<9 or ops[0]!=(0x10,imp['functionIndex']) or ops[1][0]!=0x21:
        raise ValueError('Expected the original string pointer from the host import')
    pointer = ops[1][1]
    if pointer>=len(values) or values[pointer]!=127 or ops[2]!=(0x20,pointer):
        raise ValueError('String pointer has no distinct i32 location')

    def helper(at, role):
        module = segment
        proof = {}
        if ops[at][0] == 0x10:
            fn = ops[at][1]
        elif (ops[at][0] == 0x41 and at+1<len(ops) and ops[at+1][0] == 0x11 and ops[at+1][2] == 0):
            slot = ops[at][1]
            targets = slots.get(slot, ())
            if len(targets) != 1:
                raise ValueError('Ambiguous string marshal helper table slot')
            module,fn = targets[0]
            if module != segment:
                from .wasm_shared_events import table_binding
                table_binding(tables[segment],tables[module])
            at += 1
            abi = types.get(ops[at][1])
            if abi != dict(params=[127],results=[127] if role=='utf8ToString' else []):
                raise ValueError('Indirect string marshal helper ABI differs')
            proof = dict(slot=slot,typeIndex=ops[at][1])
        else:
            raise ValueError('Expected a reviewed original string conversion or release')
        _, bodies, _, roles = segments[module]
        if roles.get(role) != fn or fn not in bodies:
            raise ValueError('String return uses a different marshal helper')
        return at+1, dict(proof,segmentSha256=module,functionIndex=fn,sha256=bodies[fn]['sha256'])

    pos, decode = helper(3,'utf8ToString')
    if pos+2>=len(ops) or ops[pos][0]!=0x21 or ops[pos+1]!=(0x20,pointer):
        raise ValueError('Converted string or release pointer changed')
    result = ops[pos][1]
    if result==pointer or result>=len(values) or values[result]!=127:
        raise ValueError('Managed result aliases the native string before release')
    pos, release = helper(pos+2,'freeUtf8')
    if ops[pos:] not in ([(0x20,result),(0x0f,),(0x0b,)],[(0x20,result),(0x0b,)]):
        raise ValueError('Expected the converted result after exactly one pointer release')
    return dict(decode=decode,release=release)


def consumers(mapping, program, save):
    config = mapping['stringConfiguration']
    cls = 'SourceStringQueries'+sha(encoded([mapping['sourceSha256'],config,mapping['imports']]))[:20]
    lines = ['namespace Grea.Recovery {','    public static class '+cls+' {',
             '        public static System.Collections.Generic.IDictionary<string,string> Options =',
             '            new System.Collections.Generic.Dictionary<string,string> {']
    for key, value in config['initialFields'].items():
        lines.append('                { '+json.dumps(key)+', '+json.dumps(value)+' },')
    lines += ['            };','        public static string Serialized = '+json.dumps(config['serialized'])+';',
              '        static string Field(System.Collections.Generic.IDictionary<string,string> owner, string key) {',
              '            string value;', '            return owner != null && owner.TryGetValue(key, out value) ? value : null;',
              '        }',
              '        static string Encoded(string value) {',
              '            if (value == null) throw new System.ArgumentNullException(nameof(value));',
              '            var output = new System.Text.StringBuilder(value.Length);',
              '            for (int index = 0; index < value.Length; ++index) {',
              '                char first = value[index];',
              "                if (first == '\\0') break;",
              '                if (char.IsSurrogate(first)) {',
              '                    int next = ++index < value.Length ? value[index] : 0;',
              '                    output.Append(char.ConvertFromUtf32(65536 + ((first & 1023) << 10) + (next & 1023)));',
              '                } else output.Append(first);',
              '            }','            return output.ToString();','        }']
    cached = any(r['stringQuery']['kind']=='cached-suffix' for r in mapping['imports'])
    if cached:
        lines += ['        public static System.Collections.Generic.IDictionary<string,string> CachedSnapshot;',
                  '        public static System.Func<System.Collections.Generic.IDictionary<string,string>> ReadSnapshot;']
    slots, web = {}, []
    # Each Emscripten module owns its projected lexical cache, shared by its getters and retained across calls.
    state = cls+'State'
    web.append('    $'+state+': { imports:null'+(', snapshot:null' if cached else '')+' }')
    for i,row in enumerate(mapping['imports']):
        key = row['module'],row['name']
        method = 'Read'+str(i)
        slots[key] = method
        entry = cls+method
        rule = row['stringQuery']
        field = json.dumps(rule.get('field'))
        if rule['kind']=='serialized':
            body = ['var text = Serialized;','return string.IsNullOrEmpty(text) ? null : Encoded(text);']
        elif rule['kind']=='optional-field':
            body = ['var options = Options;','return options == null ? null : Encoded(Field(options, '+field+'));']
        elif rule['kind']=='field-default':
            body = ['var options = Options;','return Encoded(options == null ? '+json.dumps(rule['fallback'])+
                    ' : Field(options, '+field+'));']
        else:
            body = ['var info = CachedSnapshot;', 'if (info == null) {',
                    '    var query = ReadSnapshot;',
                    '    if (query == null) throw new System.InvalidOperationException("Host snapshot query unavailable");',
                    '    CachedSnapshot = info = query();','}', 'if (info == null) return null;',
                    'string value;','bool exists = info.TryGetValue('+field+', out value);',
                    'string suffix = Field(Options, '+json.dumps(rule['suffix'])+');',
                    'if (!string.IsNullOrEmpty(suffix)) value = (exists ? value ?? "null" : "undefined") + suffix;',
                    'return Encoded(value);']
        lines += ['#if UNITY_WEBGL && !UNITY_EDITOR',
                  '        [System.Runtime.InteropServices.DllImport("__Internal")]',
                  '        private static extern string '+entry+'();','#endif',
                  '        public static string '+method+'() {','#if UNITY_WEBGL && !UNITY_EDITOR',
                  '            return '+entry+'();','#else',*['            '+s for s in body],'#endif','        }']
        bind = state+'.imports.setSnapshotProvider('+state+'.snapshot); ' if rule['kind']=='cached-suffix' else ''
        web += ['    '+entry+'__deps: ["$'+state+'", "malloc"]',
                '    '+entry+': function(){ if (!'+state+'.imports) '+state+'.imports=('+program.decode().strip()+
                '); '+bind+'return '+state+'.imports['+json.dumps('.'.join(key))+']()|0; }']
    lines += ['    }','}','']
    return (cls,slots,save(cls+'.cs','\n'.join(lines).encode()),
            save(cls+'.jslib',('mergeInto(LibraryManager.library,{\n'+',\n'.join(web)+'\n});\n').encode()))
