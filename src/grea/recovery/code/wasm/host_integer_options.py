"""Generate the same source-configured scalar reads for managed and browser hosts."""
import json

from grea.kernel.io import encoded, sha


def consumers(mapping, program, save):
    cls='SourceOptions'+sha(encoded([mapping['sourceSha256'],mapping['options'],mapping['imports']]))[:20]
    defaults={row['option']['field']:row['option']['initial'] for row in mapping['imports']}
    lines=['namespace Grea.Recovery {','    public static class '+cls+' {',
           '        public static System.Collections.Generic.IDictionary<string,int> Values =',
           '            new System.Collections.Generic.Dictionary<string,int> {']
    for name, value in sorted(defaults.items()):
        lines.append('                { '+json.dumps(name)+', '+str(value)+' },')
    lines.extend(['            };',
                  '        public static int Evaluate(string field, int whenAbsent) {',
                  '            var options = Values;',
                  '            if (options == null) return whenAbsent;',
                  '            int value;',
                  '            return options.TryGetValue(field, out value) ? value : 0;',
                  '        }'])
    slots, functions = {}, []
    for i,row in enumerate(mapping['imports']):
        entry=cls+'Read'+str(i)
        key=(row['module'],row['name'])
        slots[key]='Read'+str(i)
        opt=row['option']
        lines.extend(['#if UNITY_WEBGL && !UNITY_EDITOR',
                      '        [System.Runtime.InteropServices.DllImport("__Internal")]',
                      '        private static extern int '+entry+'();','#endif',
                      '        public static int '+slots[key]+'() {','#if UNITY_WEBGL && !UNITY_EDITOR',
                      '            return '+entry+'();','#else',
                      '            return Evaluate('+json.dumps(opt['field'])+', '+str(opt['absent'])+');',
                      '#endif','        }'])
        functions.append(entry+': function(){return ('+program.decode().strip()+')['+json.dumps('.'.join(key))+']();}')
    lines.extend(['    }','}',''])
    managed=save(cls+'.cs','\n'.join(lines).encode())
    web=save(cls+'.jslib',('mergeInto(LibraryManager.library,{\n'+',\n'.join(functions)+'\n});\n').encode())
    return cls,slots,managed,web
