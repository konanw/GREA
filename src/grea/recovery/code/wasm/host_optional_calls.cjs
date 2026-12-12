'use strict';

// Verify the complete receiver, argument and effect sequence of each source import.
module.exports = function optionalCalls({spec,report,boundImport,frameworkScope,fwFunction,frameDefs,
                                         original,one,need,dotted,span,locals,owner,direct,walk,key}) {
    const [globalName, objectName] = spec.receiver.split('.');
    const [helperName, decoderName] = (spec.stringDecoder || '').split('.');
    const hasText = spec.imports.some(r=>r.parameters.includes('string'));
    need(!hasText || (helperName && helperName!==globalName), 'Distinct string decoder and host required');
    const identifier = n => n?.type==='Identifier' ? n.name : null;
    function field(n, object) {
        return n?.type==='MemberExpression' && !n.computed && identifier(n.object)===object ? identifier(n.property) : null;
    }
    for (let s=frameworkScope;s;s=owner(s)) {
        need(!locals(s).has(globalName) && !(s.params||[]).some(p=>identifier(p)===globalName), 'Shadowed host global');
    }
    function fixedProperty(object, property) {
        const changes=walk(frameworkScope,n=>n.type==='AssignmentExpression' || n.type==='UpdateExpression' ||
            n.type==='UnaryExpression' && n.operator==='delete');
        for (const n of changes) {
            const lhs=n.left || n.argument;
            need(identifier(lhs)!==object && !(lhs?.type==='MemberExpression' && identifier(lhs.object)===object &&
                (lhs.computed ? lhs.property.type!=='Literal' || lhs.property.value===property : identifier(lhs.property)===property)),
                'Mutable source decoder');
        }
    }
    let warning='', decoderProof;
    if (hasText) {
        const def=one(frameDefs.get(helperName)||[],'String decoder object');
        need(def.init?.type==='ObjectExpression' && !def.init.properties.some(p=>p.computed || p.type==='SpreadElement'),
            'Static source decoder required');
        const prop=one(def.init.properties.filter(p=>key(p)===decoderName),'String decoder member');
        const fn=prop.value, ret=fn?.body?.body;
        need(prop.kind==='init' && fn.type==='FunctionExpression' && !fn.async && !fn.generator && fn.params.length===1 &&
            identifier(fn.params[0]) && ret.length===1 && ret[0].type==='ReturnStatement','Unsupported UTF-8 decoder');
        const call=ret[0].argument;
        need(call?.type==='CallExpression' && call.arguments.length===1 && identifier(call.arguments[0])===identifier(fn.params[0]) &&
            ['Pointer_stringify','UTF8ToString'].includes(identifier(call.callee)) && identifier(fn.params[0])!==identifier(call.callee),
            'String decoder is not the framework UTF-8 operation');
        fixedProperty(helperName,decoderName);
        decoderProof={method:span(prop),callee:identifier(call.callee)};
        const utf=fwFunction('UTF8ToString'), retUtf=utf.body.body[0]?.argument, access=retUtf?.consequent;
        const [ptr,limit]=utf.params.map(identifier);
        need(!utf.async && !utf.generator && utf.params.length===2 && ptr && limit && ptr!==limit &&
            ![ptr,limit].some(x=>['HEAPU8','UTF8ArrayToString'].includes(x)) && utf.body.body.length===1 &&
            utf.body.body[0].type==='ReturnStatement' && retUtf?.type==='ConditionalExpression' &&
            identifier(retUtf.test)===ptr && retUtf.alternate.type==='Literal' && retUtf.alternate.value==='' &&
            access.type==='CallExpression' && identifier(access.callee)==='UTF8ArrayToString' &&
            access.arguments.map(identifier).join(',')===['HEAPU8',ptr,limit].join(','),
            'Expected the null-aware UTF-8 read from the original heap');
        decoderProof.utf8=span(utf);
        if (decoderProof.callee==='Pointer_stringify') {
            const definitions=frameDefs.get(decoderProof.callee)||[];
            // Unconditional function declarations in one function scope are hoisted in source order.
            // The final declaration supplies the binding even when the call precedes both declarations.
            need(definitions.length && definitions.every(f=>f.type==='FunctionDeclaration' &&
                frameworkScope.body.body.includes(f)) && !(frameworkScope.params||[]).some(p=>p.name===decoderProof.callee) &&
                !walk(frameworkScope,n=>(n.type==='AssignmentExpression'||n.type==='UpdateExpression') &&
                    identifier(n.left||n.argument)===decoderProof.callee).length,'Ambiguous UTF-8 function binding');
            const alias=definitions.at(-1), body=alias.body.body;
            need(!alias.async && !alias.generator && alias.params.every(p=>identifier(p)) &&
                body.length===1 && body[0].type==='ReturnStatement','Invalid UTF-8 alias body');
            let value=body[0].argument;
            if (value?.type==='SequenceExpression' && value.expressions.length===2) {
                const [warn,result]=value.expressions;
                need(warn.type==='CallExpression' && identifier(warn.callee)==='warnOnce' && warn.arguments.length===1 &&
                    warn.arguments[0].type==='Literal' && typeof warn.arguments[0].value==='string','Unsupported UTF-8 diagnostic');
                warning=warn.arguments[0].value; value=result;
            }
            need(value?.type==='CallExpression' && identifier(value.callee)==='UTF8ToString' &&
                value.arguments.length===alias.params.length && value.arguments.every((a,i)=>identifier(a)===identifier(alias.params[i])) &&
                !alias.params.some(p=>['UTF8ToString','warnOnce'].includes(p.name)), 'Changed UTF-8 forwarding arguments');
            decoderProof.alias=span(alias);
        }
        report.stringDecoder=decoderProof;
        if (warning) report.decoderWarning=warning;
    }
    const functions=[];
    function required(wrapper, row, entry) {
        const params=wrapper.params.map(identifier), reserved=new Set([globalName,helperName]);
        const unsafe=new Set(['__proto__','prototype','constructor']);
        need(!wrapper.async && !wrapper.generator && params.length===row.parameters.length &&
            params.every(p=>p && !reserved.has(p)) && new Set(params).size===params.length &&
            !unsafe.has(globalName) && !unsafe.has(objectName), 'Invalid mandatory host signature');
        const decoded=new Map(), inputs=[], calls=[];
        for (const statement of wrapper.body.body) {
            if (statement.type==='VariableDeclaration' && !calls.length) {
                for (const d of statement.declarations) {
                    const name=identifier(d.id), init=d.init;
                    need(name && !params.includes(name) && !reserved.has(name) && !decoded.has(name) &&
                        init?.type==='CallExpression' && !init.optional && field(init.callee,helperName)===decoderName &&
                        init.arguments.length===1,'Unproved mandatory string decoder');
                    const i=params.indexOf(identifier(init.arguments[0]));
                    need(i>=0 && row.parameters[i]==='string','Decoder must read a managed string');
                    decoded.set(name,i);inputs.push(i);
                }
                continue;
            }
            need(statement.type==='ExpressionStatement','Unexpected mandatory host effects');
            const e=statement.expression;
            for (const call of e.type==='SequenceExpression'?e.expressions:[e]) {
                const callee=call.callee, member=identifier(callee?.property);
                need(call.type==='CallExpression' && !call.optional && callee?.type==='MemberExpression' &&
                    !callee.computed && !callee.optional && field(callee.object,globalName)===objectName &&
                    member && /^[A-Za-z_]\w*$/.test(member) && !unsafe.has(member) &&
                    calls.length<16 && call.arguments.length<=16,
                    'Expected an unconditional call on the declared receiver');
                const args=call.arguments.map(arg=>{
                    const name=identifier(arg);
                    if (decoded.has(name)) return decoded.get(name);
                    const i=params.indexOf(name);
                    need(i>=0 && row.parameters[i]!=='string','Unproved mandatory host argument');
                    return i;
                });
                calls.push({member,arguments:args});
            }
        }
        need(calls.length && inputs.join(',')===row.parameters.flatMap((t,i)=>t==='string'?[i]:[]).join(','),
            'Changed mandatory host decode order or missing call');
        entry.decodedArguments=inputs;entry.requiredCalls=calls;
        const args=params.map((_,i)=>'a'+i);
        const body=inputs.map(i=>'var d'+i+'=decoder['+JSON.stringify(decoderName)+'](a'+i+');');
        const receiver='root['+JSON.stringify(globalName)+']['+JSON.stringify(objectName)+']';
        for (const c of calls) body.push(receiver+'['+JSON.stringify(c.member)+']('+
            c.arguments.map(i=>(row.parameters[i]==='string'?'d':'a')+i).join(',')+');');
        if (row.result==='int') body.push('return 0;');
        return JSON.stringify(row.module+'.'+row.name)+':function('+args.join(',')+'){'+body.join('')+'}';
    }
    for (const row of spec.imports) {
        const {wrapper,entry}=boundImport(row);
        if (spec.projection==='required-host-calls') {
            functions.push(required(wrapper,row,entry));report.imports.push(entry);continue;
        }
        if (row.result==='bool') {
            // `var r=Receiver;return!!r&&r.member`: a value read that is false without the receiver.
            const lines=wrapper.body.body, bound=lines[0]?.declarations, value=lines[1]?.argument;
            need(!wrapper.async && !wrapper.generator && wrapper.params.length===0 && lines.length===2 &&
                lines[0].type==='VariableDeclaration' && bound.length===1 && lines[1].type==='ReturnStatement',
                'Expected one optional host receiver and its value');
            const name=identifier(bound[0].id), present=value?.left, member=field(value?.right,name);
            need(name && name!==globalName && dotted(bound[0].init)===spec.receiver && field(bound[0].init,globalName)===objectName,
                'Optional receiver binding differs');
            need(value?.type==='LogicalExpression' && value.operator==='&&' && present.type==='UnaryExpression' &&
                present.operator==='!' && present.argument.type==='UnaryExpression' && present.argument.operator==='!' &&
                identifier(present.argument.argument)===name && member && /^[A-Za-z_]\w*$/.test(member) &&
                !['__proto__','constructor','prototype'].includes(member), 'Expected the receiver test and one member read');
            const global='root['+JSON.stringify(globalName)+']';
            functions.push(JSON.stringify(row.module+'.'+row.name)+':function(){var host=typeof '+global+'==="undefined"?root:'+global+
                ';return (function('+globalName+'){return ('+original(wrapper)+');})(host)()|0;}');
            entry.optionalValue=member;report.imports.push(entry);continue;
        }
        const params=wrapper.params.map(identifier), rows=wrapper.body.body, declaration=rows[0];
        need(!wrapper.async && !wrapper.generator && params.length===row.parameters.length && params.every(Boolean) &&
            new Set(params).size===params.length && rows.length===2 && declaration.type==='VariableDeclaration' &&
            declaration.declarations.length===1, 'Expected one optional host receiver');
        const receiver=declaration.declarations[0], local=identifier(receiver.id);
        need(local && dotted(receiver.init)===spec.receiver && field(receiver.init,globalName)===objectName &&
            !params.includes(local) && ![...params,local].includes(globalName) &&
            (!hasText || ![...params,local].includes(helperName)), 'Optional receiver binding differs');
        const statement=rows[1];
        let guard,call,decls=[];
        if (statement.type==='ExpressionStatement' && statement.expression.type==='LogicalExpression' && statement.expression.operator==='&&') {
            guard=statement.expression.left; call=statement.expression.right;
        } else {
            need(statement.type==='IfStatement' && !statement.alternate && statement.consequent.type==='BlockStatement',
                'Unsupported optional receiver branch');
            guard=statement.test;
            const body=statement.consequent.body;
            need(body.length>=1 && body.at(-1).type==='ExpressionStatement' &&
                body.slice(0,-1).every(s=>s.type==='VariableDeclaration'), 'Unexpected optional call effects');
            call=body.at(-1).expression;decls=body.slice(0,-1).flatMap(s=>s.declarations);
        }
        const method=field(guard?.right,local);
        need(guard?.type==='LogicalExpression' && guard.operator==='&&' && identifier(guard.left)===local &&
            method && /^[A-Za-z_]\w*$/.test(method) && !['__proto__','constructor','prototype'].includes(method) &&
            call.type==='CallExpression' && field(call.callee,local)===method && call.arguments.length===params.length,
            'Optional guard and invoked member differ');
        const names=new Set([...params,local,globalName,helperName]), temporaries=new Map();
        const decoded=[];
        function decode(n) {
            need(hasText && n?.type==='CallExpression' && field(n.callee,helperName)===decoderName &&
                n.arguments.length===1 && params.includes(identifier(n.arguments[0])), 'Unproved string argument');
            const i=params.indexOf(identifier(n.arguments[0]));
            need(row.parameters[i]==='string', 'Decoder used on a scalar');
            decoded.push(i);return i;
        }
        for (const d of decls) {
            const name=identifier(d.id);
            need(name && !names.has(name), 'Shadowed optional argument');names.add(name);
            temporaries.set(name,decode(d.init));
        }
        call.arguments.forEach((a,i)=>{
            if (row.parameters[i]==='string') {
                const index=temporaries.has(identifier(a)) ? temporaries.get(identifier(a)) : decode(a);
                need(index===i,'Reordered optional string argument');
            } else need(identifier(a)===params[i], 'Reordered optional scalar argument');
        });
        need(decoded.join(',')===row.parameters.flatMap((t,i)=>t==='string'?[i]:[]).join(','),'Changed string decode order');
        const environment=globalName+(hasText?','+helperName:'');
        const values='host'+(hasText?',decoder':'');
        const args=params.map((_,i)=>'a'+i).join(',');
        const invoke='(function('+environment+'){return ('+original(wrapper)+');})('+values+')('+args+')';
        const access='root['+JSON.stringify(globalName)+']';
        functions.push(JSON.stringify(row.module+'.'+row.name)+':function('+args+'){var host=typeof '+access+
            '==="undefined"?root:'+access+';'+(row.result==='int'?'return '+invoke+'|0;':invoke+';')+'}');
        entry.optionalMember=method;report.imports.push(entry);
    }
    const msg=JSON.stringify(warning);
    const once=warning?'if(typeof warnOnce==="function"){warnOnce('+msg+');}else{var seen=root.__greaUtf8Warnings||'+
        '(root.__greaUtf8Warnings=Object.create(null));if(!seen['+msg+']){seen['+msg+']=true;console.warn('+msg+');}}':'';
    const decoder=hasText?'var decoder={'+JSON.stringify(decoderName)+':function(p){'+once+'return UTF8ToString(p);}};':'';
    return '(function(root){'+decoder+'return {'+functions.join(',')+'};})(globalThis)\n';
};
