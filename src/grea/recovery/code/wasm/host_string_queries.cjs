'use strict';

// Match complete syntax trees. Identifiers and string literals with a leading
// $ are captures in these patterns. Repeated captures must have the same value.
function match(pattern, node, bindings) {
    if (pattern === null || typeof pattern !== 'object') return pattern === node;
    if (!node || pattern.type !== node.type || Array.isArray(pattern) !== Array.isArray(node)) return false;
    const token = pattern.type==='Identifier' ? pattern.name : pattern.type==='Literal' ? pattern.value : null;
    if (typeof token==='string' && /^\$[A-Z]\w*$/.test(token)) {
        const value = pattern.type==='Identifier' ? node.name : node.value;
        if (typeof value !== 'string') return false;
        if (Object.hasOwn(bindings,token)) return bindings[token]===value;
        bindings[token]=value;
        return true;
    }
    if (Array.isArray(pattern) && node.length!==pattern.length) return false;
    return Object.keys(pattern).every(k=>['start','end','raw'].includes(k) || match(pattern[k],node[k],bindings));
}

function literal(node, key, need, depth=0) {
    need(node && depth<=24,'Configuration literal nesting exceeds the supported range');
    if (node.type==='Literal') {
        need(node.value===null || ['string','boolean'].includes(typeof node.value) ||
            typeof node.value==='number' && Number.isFinite(node.value),'Unsupported configuration literal');
        return node.value;
    }
    if (node.type==='UnaryExpression' && node.argument.type==='Literal' && typeof node.argument.value==='number') {
        if (node.operator==='-') return -node.argument.value;
        if (node.operator==='!') return !node.argument.value;
    }
    if (node.type==='ArrayExpression') return node.elements.map(n=>literal(n,key,need,depth+1));
    need(node.type==='ObjectExpression','Configuration initializer contains executable expressions');
    const object=Object.create(null);
    for (const p of node.properties) {
        const name=key(p);
        need(p.type==='Property' && p.kind==='init' && !p.computed && !p.method && typeof name==='string' &&
            name!=='__proto__' && !Object.hasOwn(object,name),'Unsupported or duplicate configuration member');
        object[name]=literal(p.value,key,need,depth+1);
    }
    return object;
}

module.exports = function projectStringQueries(ctx) {
    const {spec,acorn,report,boundImport,frameworkScope,fwFunction,frameDefs,original,one,need,dotted,
        span,locals,parents,direct,walk,key,unchanged}=ctx;
    const {initializer,def,bind,statement,globalName,objectName,unshadowed}=require('./host_options_source.cjs')(ctx);
    const expr = text => acorn.parseExpressionAt(text,0,{ecmaVersion:'latest'});
    const config = literal(def.init,key,need);
    const serialized=JSON.stringify(config);
    need(Buffer.byteLength(serialized)<=256*1024,'Serialized configuration exceeds 256 KiB');
    const alias = def.id.name, serializedKey=spec.serializedObject.split('.')[1];
    const registration=statement.expressions?.[1];
    need(registration?.type==='AssignmentExpression' && registration.operator==='=' &&
        dotted(registration.left)===spec.serializedObject && registration.right.type==='CallExpression' &&
        dotted(registration.right.callee)==='JSON.stringify' && registration.right.arguments.length===1 &&
        registration.right.arguments[0].type==='Identifier' && registration.right.arguments[0].name===alias &&
        direct(initializer,n=>n.type==='AssignmentExpression' && dotted(n.left)===spec.serializedObject).length===1,
        'Expected serialization of the registered source object at its initialization');
    unshadowed(initializer,'JSON');
    const initialFields=Object.create(null);
    report.stringConfiguration={initializerModule:spec.initializerModule,object:spec.optionsObject,
        serializedObject:spec.serializedObject,declaration:span(def),assignment:span(bind),serialization:span(registration),
        serialized,initialFields};
    const [encoderObject,encoderName]=spec.stringEncoder.split('.');
    const encoderDef=one(frameDefs.get(encoderObject)||[],'String encoder object');
    const encNode=encoderDef.init;
    need(encNode?.type==='ObjectExpression' && !encNode.properties.some(p=>p.computed || p.type==='SpreadElement') &&
        unchanged(frameworkScope,encoderObject),'Unbound string encoder object');
    const prop=one(encNode.properties.filter(p=>key(p)===encoderName),'Original string encoder');
    const propertyWrites=walk(frameworkScope,n=>n.type==='AssignmentExpression' || n.type==='UpdateExpression' ||
        n.type==='UnaryExpression' && n.operator==='delete');
    need(!propertyWrites.some(n=>{
        const lhs=n.left||n.argument;
        return lhs.type==='MemberExpression' && lhs.object.name===encoderObject &&
            (lhs.computed ? lhs.property.type!=='Literal' || lhs.property.value===encoderName : lhs.property.name===encoderName);
    }),'Mutable source string encoder');
    const encoder=expr('function($Text){var $Size=lengthBytesUTF8($Text)+1,$Pointer=_malloc($Size);return stringToUTF8($Text,$Pointer,$Size),$Pointer}');
    const localBindings={};
    need(prop.kind==='init' && match(encoder,prop.value,localBindings) && new Set(Object.values(localBindings)).size===3 &&
        !Object.values(localBindings).some(v=>['_malloc','lengthBytesUTF8','stringToUTF8'].includes(v)), 'Unproved UTF-8 allocation and encoding');
    // The source encoder treats any UTF-16 surrogate as the start of a pair,
    // even before a non-surrogate or the end of the string.
    const convert='$Code=65536+((1023&$Code)<<10)|1023&$Text.charCodeAt(++$I)';
    const length='function lengthBytesUTF8($Text){for(var $Bytes=0,$I=0;$I<$Text.length;++$I){var $Code=$Text.charCodeAt($I);'+
        '$Code>=55296&&$Code<=57343&&($Code=65536+((1023&$Code)<<10)|1023&$Text.charCodeAt(++$I)),'+
        '$Code<=127?++$Bytes:$Bytes+=$Code<=2047?2:$Code<=65535?3:4}return $Bytes}';
    const write='function stringToUTF8Array($Text,$Heap,$Out,$Max){if(!($Max>0))return 0;for(var $Start=$Out,$Limit=$Out+$Max-1,$I=0;'+
        '$I<$Text.length;++$I){var $Code=$Text.charCodeAt($I);if($Code>=55296&&$Code<=57343)'+convert+
        ';if($Code<=127){if($Out>=$Limit)break;$Heap[$Out++]=$Code}else if($Code<=2047){if($Out+1>=$Limit)break;'+
        '$Heap[$Out++]=192|$Code>>6,$Heap[$Out++]=128|63&$Code}else if($Code<=65535){if($Out+2>=$Limit)break;'+
        '$Heap[$Out++]=224|$Code>>12,$Heap[$Out++]=128|$Code>>6&63,$Heap[$Out++]=128|63&$Code}else{if($Out+3>=$Limit)break;'+
        '$Heap[$Out++]=240|$Code>>18,$Heap[$Out++]=128|$Code>>12&63,$Heap[$Out++]=128|$Code>>6&63,$Heap[$Out++]=128|63&$Code}}'+
        'return $Heap[$Out]=0,$Out-$Start}';
    const codecs=[length,write,'function stringToUTF8($Text,$Addr,$Size){return stringToUTF8Array($Text,HEAPU8,$Addr,$Size)}'];
    const support=[];
    report.stringEncoder={method:span(prop),functions:{}};
    for (const template of codecs) {
        const pattern=acorn.parse(template,{ecmaVersion:'latest'}).body[0], name=pattern.id.name;
        const source=fwFunction(name), names={};
        need(match(pattern,source,names) && new Set(Object.values(names)).size===Object.keys(names).length &&
            !Object.values(names).some(v=>['HEAPU8','stringToUTF8Array'].includes(v)) && unchanged(frameworkScope,name),
            'Unsupported original UTF-8 implementation '+name);
        report.stringEncoder.functions[name]=span(source);support.push(original(source));
    }
    const presets={$World:globalName,$Options:objectName,$Serialized:serializedKey,$Encoder:encoderObject,$Encode:encoderName};
    const patterns=[
        ['field-default','var $Dest="$Fallback",$Owner=$World.$Options;return $Owner&&($Dest=$Owner.$Field),$Encoder.$Encode($Dest)'],
        ['optional-field','var $Dest="",$Owner=$World.$Options;return $Owner&&($Dest=$Encoder.$Encode($Owner.$Field)),$Dest'],
        ['serialized','var $Dest="",$Owner=$World.$Serialized;return $Owner&&($Dest=$Encoder.$Encode($Owner)),$Dest'],
    ];
    let cacheDef, cacheName, cacheField, apiName, apiMember;
    const cacheUses = [];
    if (spec.snapshotQuery) {
        [cacheName,cacheField]=spec.snapshotCache.split('.');[apiName,apiMember]=spec.snapshotQuery.split('.');
        unshadowed(frameworkScope,apiName);
        Object.assign(presets,{$Cache:cacheName,$CacheField:cacheField,$Api:apiName,$Query:apiMember});
        cacheDef=one(frameDefs.get(cacheName)||[], 'Snapshot cache binding');
        const props=cacheDef.init?.properties;
        need(cacheDef.init?.type==='ObjectExpression' && props.length===1 && !props[0].computed && key(props[0])===cacheField &&
            props[0].kind==='init' && props[0].value.type==='Literal' && props[0].value.value===null &&
            parents.get(parents.get(cacheDef))===frameworkScope.body, 'Unproved initial snapshot cache');
        patterns.push(['cached-suffix','var $Dest="",$Info=$Cache.$CacheField;if($Info||($Info=$Api.$Query(),$Cache.$CacheField=$Info),$Info){'+
            'var $Owner=$World.$Options;$Dest=$Owner&&$Owner.$Suffix&&""!=$Owner.$Suffix?$Encoder.$Encode($Info.$Field+$Owner.$Suffix):'+
            '$Encoder.$Encode($Info.$Field)}return $Dest']);
        report.stringConfiguration.snapshot={cache:spec.snapshotCache,query:spec.snapshotQuery,initial:span(cacheDef)};
    }
    const compiled=patterns.map(([kind,code])=>[kind,expr('function(){'+code+'}').body]);
    const queries=[];
    const args = [globalName,encoderObject,...(cacheName?[cacheName,apiName]:[])];
    const api='root['+JSON.stringify(apiName)+']';
    const values=['world','encoder',...(cacheName?['cache','typeof '+api+'==="undefined"?provider:'+api]:[])];
    for (const row of spec.imports) {
        const {wrapper,entry}=boundImport(row);
        need(!wrapper.async && !wrapper.generator && !wrapper.params.length && !args.includes(wrapper.id.name),'Invalid string query wrapper');
        const results=[];
        for (const [kind,pattern] of compiled) {
            const names={...presets};
            if (match(pattern,wrapper.body,names)) results.push([kind,names]);
        }
        const [kind,names]=one(results,'Complete original string query');
        const variables=[names.$Dest,names.$Owner,names.$Info].filter(Boolean);
        need(new Set(variables).size===variables.length && !variables.some(v=>args.includes(v) || v===wrapper.id.name),
            'String query shadows source bindings');
        entry.stringQuery={kind};
        if (names.$Field) entry.stringQuery.field=names.$Field;
        if (kind==='field-default') entry.stringQuery.fallback=names.$Fallback;
        if (kind==='cached-suffix') {
            entry.stringQuery.suffix=names.$Suffix;
            cacheUses.push(wrapper);
        }
        const field=kind==='cached-suffix'?names.$Suffix:names.$Field;
        if (field && Object.hasOwn(config,field)) {
            need(typeof config[field]==='string','Managed configuration getter requires a textual source field');
            initialFields[field]=config[field];
        }
        need(![names.$Field,names.$Suffix].some(v=>['__proto__','constructor','prototype'].includes(v)),'Unsupported source field');
        report.imports.push(entry);
        queries.push(JSON.stringify(row.module+'.'+row.name)+':function(){var world=typeof root['+JSON.stringify(globalName)+
            ']==="undefined"?initial:root['+JSON.stringify(globalName)+'];return (function('+args.join(',')+'){return ('+
            original(wrapper)+')();})('+values.join(',')+')|0;}');
    }
    if (cacheDef) {
        const occurrences=walk(frameworkScope,n=>n.type==='Identifier' && n.name===cacheName);
        need(cacheUses.length && occurrences.every(n=>n===cacheDef.id || cacheUses.some(f=>f.start<=n.start && n.end<=f.end)),
            'Snapshot cache has additional source readers or writers');
    }
    const initial=JSON.stringify({[objectName]:config,[serializedKey]:serialized});
    const cache=cacheDef?'var provider,cache={'+JSON.stringify(cacheField)+':null};':'';
    if (cacheDef) queries.push('setSnapshotProvider:function(value){provider=value;}');
    return '(function(root){'+support.join('\n')+'\nvar encoder={'+JSON.stringify(encoderName)+':'+original(prop.value)+
        '},initial='+initial+';'+cache+'return {'+queries.join(',')+'};})(globalThis)\n';
};
