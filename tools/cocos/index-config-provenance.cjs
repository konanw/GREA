'use strict';
// AST-only provenance: never evaluate source, invoke factories, or load its imports.
const fs = require('node:fs');
const crypto = require('node:crypto');
const acorn = require(process.env.GREA_ACORN_FILE || 'acorn');
const {TextDecoder} = require('node:util');
const sha = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const isFunction = n => n && /^(FunctionExpression|FunctionDeclaration|ArrowFunctionExpression)$/.test(n.type);
const nameOf = n => n?.type === 'Identifier' ? n.name : null;
const property = n => n?.type === 'MemberExpression' ? (!n.computed && nameOf(n.property)) ||
    (n.computed && n.property.type === 'Literal' && typeof n.property.value === 'string' ? n.property.value : null) : null;
function walk(root, visit, scopeOnly=false, trackBranches=false) {
    const stack = [{node:root,parent:null,branch:null}]; let count = 0;
    while (stack.length) {
        const {node,parent,branch} = stack.pop();
        if (++count > 3000000) throw new Error('AST node budget exceeded');
        visit(node,parent,branch);
        if (scopeOnly && isFunction(node) && node !== root) continue;
        const enclosingBranch = trackBranches && !isFunction(node) ? branch : null;
        for (const [key,value] of Object.entries(node)) {
            if (key === 'start' || key === 'end') continue;
            const childBranch = trackBranches && node.type==='ConditionalExpression' &&
                (key==='consequent' || key==='alternate') ? {side:key,test:node.test} : enclosingBranch;
            if (Array.isArray(value)) {
                for (let i=value.length-1;i>=0;i--) if (value[i]?.type) stack.push({node:value[i],parent:node,branch:childBranch});
            } else if (value?.type) stack.push({node:value,parent:node,branch:childBranch});
        }
    }
}
function index(raw, getters=[]) {
    if (raw.length > 32*1024*1024) throw new Error('Source exceeds 32 MiB');
    if (acorn.version !== '8.15.0') throw new Error('Pinned acorn 8.15.0 required');
    const source = new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(raw);
    const ast = acorn.parse(source,{ecmaVersion:2020,sourceType:'script'});
    const offsets = new Uint32Array(source.length+1); let bytes=0;
    for (let i=0;i<source.length;i++) {
        offsets[i]=bytes; const cp=source.codePointAt(i);
        if (cp>0xffff) { offsets[++i]=bytes; bytes+=4; }
        else bytes+=cp<0x80?1:cp<0x800?2:3;
    }
    offsets[source.length]=bytes;
    const evidence = n => ({sourceBytes:{start:offsets[n.start],end:offsets[n.end]},
        sha256:sha(raw.subarray(offsets[n.start],offsets[n.end]))});
    const namespaces=[], classes=[], tableDecoders=[], issues=[], modules=[], constructorScopes=[], functionScopes=[];
    const getterNames=new Set(getters), configAccesses=[];
    // Syntactic owners are navigation evidence, never an inferred runtime type.
    const receiver = n => {
        if (n?.type === 'Identifier') return n.name;
        if (n?.type === 'ThisExpression') return 'this';
        if (n?.type !== 'MemberExpression' || !property(n)) return null;
        const base=receiver(n.object);
        return base ? base+'.'+property(n) : null;
    };
    walk(ast, (node,parent,branch) => {
        if (getterNames.size && node.type==='CallExpression' && getterNames.has(property(node.callee))) {
            const [tableArg, partitionArg] = node.arguments;
            const table = tableArg?.type==='Literal' && typeof tableArg.value==='string' &&
                Buffer.from(tableArg.value,'utf8').toString('utf8')===tableArg.value ? tableArg.value : null;
            const partitionValue = partitionArg?.type==='Literal' ? partitionArg.value : null;
            const partition = Number.isSafeInteger(partitionValue) ||
                (typeof partitionValue==='string' && Buffer.from(partitionValue,'utf8').toString('utf8')===partitionValue)
                ? partitionValue : null;
            const access = {getter:property(node.callee), receiver:receiver(node.callee.object),
                table, partition, ...evidence(node)};
            if (tableArg) access.tableEvidence=evidence(tableArg);
            if (partitionArg) access.partitionEvidence=evidence(partitionArg);
            if (branch) {
                access.branch=branch.side;
                access.conditionBinding=receiver(branch.test);
                access.conditionEvidence=evidence(branch.test);
            }
            configAccesses.push(access);
        }
        if (!isFunction(node)) return;
        let kind='anonymous_function', binding=nameOf(node.id);
        if (node.type==='FunctionDeclaration') kind='function_declaration';
        else if (parent?.type==='VariableDeclarator' && parent.init===node) {
            kind='variable_initializer';binding=nameOf(parent.id);
        } else if (parent?.type==='AssignmentExpression' && parent.right===node) {
            kind='assignment';binding=receiver(parent.left);
        } else if (parent?.type==='Property' && parent.value===node) {
            kind='object_property';binding=!parent.computed ? nameOf(parent.key) ||
                (typeof parent.key.value==='string' ? parent.key.value : null) : null;
        } else if (parent?.type==='CallExpression') kind=parent.callee===node?'iife':'call_argument';
        else if (parent?.type==='ReturnStatement') kind='returned_function';
        functionScopes.push({id:'function-scope@'+offsets[node.start],kind,binding,
            ...evidence(node),contextEvidence:evidence(parent||node),
            relation:'lexical_function_syntax; binding_not_original_type_or_runtime_identity'});
    },false,getterNames.size>0);
    walk(ast, node => {
        if (node.type !== 'CallExpression') return;
        if (nameOf(node.callee) === 'define' && node.arguments.length === 2 &&
            node.arguments[0].type === 'Literal' && typeof node.arguments[0].value === 'string' &&
            isFunction(node.arguments[1])) {
            const factory = node.arguments[1];
            modules.push({name:node.arguments[0].value, ...evidence(factory),
                registrationEvidence:evidence(node), relation:'literal_define_factory_syntax; execution_not_verified'});
        }
        if (nameOf(node.callee.object) === 'System' && property(node.callee) === 'register' &&
            node.arguments.length === 3) {
            const [id, imports, factory] = node.arguments;
            if (id.type === 'Literal' && typeof id.value === 'string' && imports.type === 'ArrayExpression' &&
                imports.elements.every(item => item?.type === 'Literal' && typeof item.value === 'string') &&
                isFunction(factory)) {
                modules.push({name:id.value, dependencies:imports.elements.map(item => item.value),
                    ...evidence(factory), registrationEvidence:evidence(node),
                    relation:'literal_system_register_factory_syntax; execution_not_verified'});
            }
        }
        const fn = node.callee;
        if (fn.type !== 'FunctionExpression') return;
        const body = fn.body.body, returns = body.filter(n=>n.type==='ReturnStatement');
        if (returns.length !== 1) return;
        let returned = returns[0].argument;
        if (returned?.type === 'SequenceExpression') returned = returned.expressions.at(-1);
        const binding = nameOf(returned);
        const constructors = body.filter(n=>n.type==='FunctionDeclaration' && nameOf(n.id)===binding);
        if (!binding || constructors.length !== 1 || fn.params.some(p=>nameOf(p)===binding)) return;
        let rebound = false;
        walk(fn.body, n=>{
            if ((n.type==='AssignmentExpression' && nameOf(n.left)===binding) ||
                (n.type==='UpdateExpression' && nameOf(n.argument)===binding) ||
                (n.type==='VariableDeclarator' && nameOf(n.id)===binding)) rebound=true;
        },true);
        if (rebound) return;
        constructorScopes.push({id:'constructor-scope@'+offsets[fn.start], binding,
            ...evidence(fn), constructorEvidence:evidence(constructors[0]),
            relation:'returned_constructor_scope; local_binding_not_original_class_name'});
    });
    walk(ast, call => {
        if (call.type!=='CallExpression' || call.callee.type!=='FunctionExpression' || call.arguments.length!==1 || call.callee.params.length!==1) return;
        const arg=call.arguments[0], fn=call.callee, parameter=nameOf(fn.params[0]);
        // Recognize only the literal TypeScript namespace initialization pattern.
        if (!parameter || arg.type!=='LogicalExpression' || arg.operator!=='||' ||
            !nameOf(arg.left) || arg.right.type!=='AssignmentExpression' || arg.right.operator!=='=' ||
            nameOf(arg.right.left)!==nameOf(arg.left) || arg.right.right.type!=='ObjectExpression' || arg.right.right.properties.length) return;
        const declarations=new Map(), writes=new Set(), exports=[], dispatchers=[], exportNames=[];
        walk(fn.body, node => {
            if (node.type==='VariableDeclarator' && nameOf(node.id)) {
                const name=node.id.name;
                if (declarations.has(name)) writes.add(name);
                declarations.set(name,node);
            }
            if (node.type==='UpdateExpression' && nameOf(node.argument)) writes.add(node.argument.name);
            if (node.type==='AssignmentExpression') {
                if (nameOf(node.left)) writes.add(node.left.name);
                if (node.operator==='=' && node.left.type==='MemberExpression' && nameOf(node.left.object)===parameter && property(node.left)) {
                    exportNames.push(property(node.left));
                    if (nameOf(node.right)) exports.push(node);
                    if (isFunction(node.right)) dispatchers.push(node);
                }
            }
        },true);
        if (writes.has(parameter) || declarations.get(parameter)?.init) return;
        const id='namespace@'+offsets[fn.start];
        const namespace={id,binding:arg.left.name,parameter,...evidence(fn),syntax:'literal_namespace_iife'};
        const local=[];
        for (const exp of exports) {
            const alias=exp.right.name, declaration=declarations.get(alias), init=declaration?.init;
            if (writes.has(alias) || !init || init.type!=='CallExpression' || init.callee.type!=='FunctionExpression' || init.arguments.length || init.callee.params.length) continue;
            const body=init.callee.body.body, returns=body.filter(n=>n.type==='ReturnStatement');
            if (returns.length!==1) continue;
            let returned=returns[0].argument;
            if (returned?.type==='SequenceExpression') returned=returned.expressions.at(-1);
            const constructor=nameOf(returned), declared=body.filter(n=>n.type==='FunctionDeclaration' && nameOf(n.id)===constructor);
            if (!constructor || declared.length!==1) continue;
            let rebound=false;
            walk(init.callee.body,n=>{if ((n.type==='AssignmentExpression' && nameOf(n.left)===constructor) ||
                (n.type==='UpdateExpression' && nameOf(n.argument)===constructor) ||
                (n.type==='VariableDeclarator' && nameOf(n.id)===constructor && n.init)) rebound=true;},true);
            if (rebound) continue;
            const exported=property(exp.left);
            if (exportNames.filter(x=>x===exported).length!==1) {
                issues.push({code:'AMBIGUOUS_EXPORT',namespaceId:id,name:exported,...evidence(exp)}); continue;
            }
            const row={namespaceId:id,namespaceBinding:arg.left.name,name:exported,localAlias:alias,
                constructorBinding:constructor,...evidence(init.callee),exportEvidence:evidence(exp),
                relation:'exported_constructor_iife_syntax; behavior_not_verified'};
            local.push(row);classes.push(row);
        }
        namespaces.push(namespace);
        if (!local.length) return;
        const byAlias=new Map(local.filter(c=>local.filter(x=>x.localAlias===c.localAlias).length===1).map(c=>[c.localAlias,c]));
        for (const assignment of dispatchers) {
            const decode=assignment.right;
            walk(decode.body, node => {
                // table-name === loop-key && Class.decode(input[loop-key], ...)
                if (node.type!=='LogicalExpression' || node.operator!=='&&' || node.left.type!=='BinaryExpression' || node.left.operator!=='===') return;
                let literal=node.left.left,key=node.left.right;
                if (literal.type!=='Literal') [literal,key]=[key,literal];
                if (literal.type!=='Literal' || typeof literal.value!=='string' || !nameOf(key)) return;
                const invoke=node.right, callee=invoke.callee;
                if (invoke.type!=='CallExpression' || property(callee)!=='decode') return;
                const cls=byAlias.get(nameOf(callee.object)), value=invoke.arguments[0];
                if (!cls || value?.type!=='MemberExpression' || !value.computed || nameOf(value.property)!==key.name || (!nameOf(value.object) || !decode.params.some(p=>nameOf(p)===nameOf(value.object)))) return;
                // Reject local shadows/reassignment of the class alias inside the decoder.
                let shadow=false;
                walk(decode.body,n=>{if ((n.type==='VariableDeclarator' && nameOf(n.id)===cls.localAlias) ||
                    (n.type==='AssignmentExpression' && nameOf(n.left)===cls.localAlias) ||
                    (n.type==='FunctionDeclaration' && nameOf(n.id)===cls.localAlias)) shadow=true;},true);
                if (shadow || decode.params.some(p=>nameOf(p)===cls.localAlias)) return;
                tableDecoders.push({namespaceId:id,table:literal.value,className:cls.name,classSha256:cls.sha256,
                    dispatcher:property(assignment.left),...evidence(node),relation:'literal_table_dispatch_syntax; execution_not_verified'});
            },true);
        }
    });
    configAccesses.sort((a,b)=>a.sourceBytes.start-b.sourceBytes.start);
    return {schemaVersion:1,source:{sha256:sha(raw),bytes:raw.length},namespaces,classes,tableDecoders,issues,modules,constructorScopes,functionScopes,
        ...(getterNames.size ? {configAccesses} : {}),
        boundary:'Syntax and byte identity only. Exports are not executed; table schema, consumers, semantics and recovery acceptance require separate evidence.'};
}
module.exports={index};
if (require.main===module) {
    try {process.stdout.write(JSON.stringify(index(fs.readFileSync(0),process.argv.slice(2))));}
    catch (error) {process.stdout.write(JSON.stringify({error:{code:'JAVASCRIPT_PROVENANCE_INPUT',message:error.message}}));process.exitCode=1;}
}
