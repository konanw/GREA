// Lower generator syntax without evaluating the source. The helper is supplied
// as a separately versioned, source-preserved CommonJS module.
'use strict';
const fs=require('node:fs'),path=require('node:path');
const root=process.argv[2];
const babel=require(path.join(root,'@babel/core'));
const regenerator=require(path.join(root,'@babel/plugin-transform-regenerator'));
const external=()=>({pre(file){
    file.set('helperGenerator',name=>name==='regeneratorRuntime'
        ? babel.types.callExpression(babel.types.identifier('require'),
            [babel.types.stringLiteral('grea/runtime/babel/regenerator.js')]) : undefined);
}});
const source=fs.readFileSync(0,'utf8');
const result=babel.transformSync(source,{filename:'input.js',sourceFileName:'input.js',
    configFile:false,babelrc:false,sourceType:'script',sourceMaps:true,plugins:[external,regenerator]});
process.stdout.write(JSON.stringify({code:result.code,map:result.map}));
