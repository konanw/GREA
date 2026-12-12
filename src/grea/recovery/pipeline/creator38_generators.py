"""Source-mapped Creator generator lowering using an explicitly identified Babel SDK."""
import json
import os
import subprocess
from pathlib import Path

from grea.host.provider_tools import node_executable
from grea.recovery.io import sha

SOURCE = Path(__file__).parents[1]/'sources/creator38-generators.cjs'
DEFAULT = Path('/Applications/Cocos/Creator/3.8.8/CocosCreator.app/Contents/Resources/resources/3d/engine/node_modules')
RUNTIME = 'grea/runtime/babel/regenerator.js'
TYPEOF = 'grea/runtime/babel/typeof.js'


def provider():
    override = os.environ.get('GREA_BABEL_MODULES')
    root = Path(override).expanduser() if override else DEFAULT
    if not root.is_absolute():
        raise ValueError('GREA_BABEL_MODULES must be an absolute directory')
    names = {
        'core': '@babel/core/package.json',
        'plugin': '@babel/plugin-transform-regenerator/package.json',
        'transform': 'regenerator-transform/package.json',
        'runtime': '@babel/runtime/package.json',
        'coreEntry': '@babel/core/lib/index.js',
        'pluginEntry': '@babel/plugin-transform-regenerator/lib/index.js',
        'transformEntry': 'regenerator-transform/lib/index.js',
        'transformVisit': 'regenerator-transform/lib/visit.js',
        'transformEmit': 'regenerator-transform/lib/emit.js',
        'runtimeSource': '@babel/runtime/helpers/regeneratorRuntime.js',
        'typeofSource': '@babel/runtime/helpers/typeof.js',
        'babelLicense': '@babel/runtime/LICENSE',
        'regeneratorLicense': 'regenerator-runtime/LICENSE',
    }
    if not all((root/path).is_file() for path in names.values()):
        if override:
            raise ValueError('GREA_BABEL_MODULES does not contain the required Babel modules and licenses')
        return None
    root=root.resolve()
    versions={key:json.loads((root/names[key]).read_bytes()).get('version') for key in ('core','plugin','transform','runtime')}
    if not all(isinstance(v,str) and v for v in versions.values()):
        raise ValueError('Babel provider has no complete version identity')
    hashes={key:sha((root/path).read_bytes()) for key,path in names.items()}
    return dict(root=root,versions=versions,hashes=hashes,paths=names)


def runtime_files(info):
    root=info['root'];paths=info['paths']
    def wrap(name,key):
        source=(root/paths[key]).read_bytes()
        if sha(source)!=info['hashes'][key]: raise ValueError('Babel runtime source changed during conversion')
        return ('define('+json.dumps(name)+',function(require,module,exports){\n').encode() + source + \
            ('\n});\nrequire('+json.dumps(name)+');\n').encode()
    return [(TYPEOF,wrap(TYPEOF,'typeofSource')),(RUNTIME,wrap(RUNTIME,'runtimeSource'))]


def lower(raw, info):
    env={key:value for key,value in os.environ.items() if key not in ('NODE_OPTIONS','NODE_PATH')}
    result=subprocess.run([node_executable(),str(SOURCE),str(info['root'])],input=raw,capture_output=True,env=env,timeout=180)
    if result.returncode:
        raise ValueError('Generator lowering failed: '+result.stderr.decode('utf8',errors='replace')[:1000])
    if any(sha((info['root']/path).read_bytes())!=info['hashes'][key] for key,path in info['paths'].items()):
        raise ValueError('Babel provider changed during generator lowering')
    try:
        document=json.loads(result.stdout)
        code=document['code'].encode('utf8')
        mapping=document['map']
        if not isinstance(mapping,dict): raise ValueError('missing source map')
    except (ValueError,TypeError,KeyError) as error:
        raise ValueError('Invalid generator lowering output') from error
    return code,mapping
