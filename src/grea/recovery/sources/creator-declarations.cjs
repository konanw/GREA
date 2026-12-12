// Bind the scanner's exact UTF-8 use sites against one Creator SDK without loading game modules.
'use strict';
const fs = require('node:fs');
const crypto = require('node:crypto');
const offsets = require('./source-offsets.cjs');
const [compiler, sdkPath, baseline] = process.argv.slice(2);
const pathUtil = require('node:path');
const canonical = name => pathUtil.resolve(name).split(pathUtil.sep).join('/');
const sdk = canonical(sdkPath);
const libraryRoot = canonical(pathUtil.dirname(compiler))+'/';
const ts = require(compiler);
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const hash = value => crypto.createHash('sha256').update(value).digest('hex');
const sourceName = canonical('grea-virtual/source.js'), queriesName = canonical('grea-virtual/members.ts');
const sdkText = fs.readFileSync(sdk, 'utf8');
if (hash(input.source) !== input.sha256 || hash(sdkText) !== input.sdkSha256) throw Error('Source or SDK changed');
const options = {allowJs:true, checkJs:true, noEmit:true, noResolve:true, skipLibCheck:true,
    types:[], target:ts.ScriptTarget.ESNext, module:ts.ModuleKind.ESNext};
const paths = Object.keys(input.members).sort();
const queries = new Map();
for (const path of paths) {
    if (!/^cc(?:\.[A-Za-z_$][\w$]*)+$/.test(path)) continue;
    // An instance type avoids looking up a class member on the constructor's static side.
    const expr = path.replace(/^(cc(?:\.[\w$]+)+)\.prototype\./, '({} as $1).');
    queries.set(path, expr);
}
const virtual = new Map([[sourceName,input.source], [queriesName,
    (baseline === '38' ? 'import * as cc from "cc";\n' : 'export {};\n') + [...queries.values()].join(';\n')+';']]);
const host = ts.createCompilerHost(options);
const original = host.getSourceFile.bind(host);
host.getSourceFile = (name, version, ...rest) => {
    name = canonical(name);
    const text = name === sdk ? sdkText : virtual.get(name);
    if (text !== undefined) return ts.createSourceFile(name,text,version,true);
    // Only the installed compiler's standard declarations may accompany the SDK.
    if (name.startsWith(libraryRoot) && name.endsWith('.d.ts'))
        return original(name,version,...rest);
    return undefined;
};
const program = ts.createProgram([sourceName,queriesName,sdk],options,host);
const checker = program.getTypeChecker();
const source = program.getSourceFile(sourceName);
const sdkFile = program.getSourceFile(sdk);
const sdkOffsets = offsets(sdkText), sourceOffsets = offsets(input.source);
const declarations = {}, records = {}, sites = new Map();
const declarationIds = new WeakMap();
const inferenceLimits = {count:0, examples:[]};
function infer(node, query) {
    try { return query(); }
    catch (error) {
        if (!(error instanceof RangeError) || !/call stack/i.test(error.message)) throw error;
        inferenceLimits.count++;
        if (inferenceLimits.examples.length < 10) inferenceLimits.examples.push([sourceOffsets[node.getStart(source)],sourceOffsets[node.end]]);
        return undefined;
    }
}
const localCalls = {calls:0,resolved:0,methods:{}};
function sourceCalls(n) {
    if (!ts.isCallExpression(n) || !ts.isPropertyAccessExpression(n.expression)
        || n.expression.expression.kind !== ts.SyntaxKind.ThisKeyword) return;
    localCalls.calls++;
    const fn = checker.getSymbolAtLocation(n.expression.name);
    const own = (fn?.declarations || []).filter(d=>d.getSourceFile()===source);
    if (own.length !== 1) return;
    const d=own[0], position=sourceOffsets[d.getStart(source)];
    const method=localCalls.methods[position] ??= {name:n.expression.name.text,
        declarationBytes:[position,sourceOffsets[d.end]],calls:[]};
    method.calls.push([sourceOffsets[n.expression.getStart(source)],sourceOffsets[n.expression.end]]);
    localCalls.resolved++;
}
function declarationId(d) {
    if (declarationIds.has(d)) return declarationIds.get(d);
    const start = d.getStart(sdkFile), end = d.end;
    const id = sdkOffsets[start]+'-'+sdkOffsets[end];
    const location = sdkFile.getLineAndCharacterOfPosition(start);
    declarations[id] = {startByte:sdkOffsets[start],endByte:sdkOffsets[end],line:location.line+1,
        column:location.character+1,kind:ts.SyntaxKind[d.kind],name:d.name?.getText(sdkFile)};
    if (ts.isFunctionLike(d)) {
        const signature=checker.getSignatureFromDeclaration(d);
        if (signature) declarations[id].signature=checker.signatureToString(signature);
    }
    declarationIds.set(d,id);
    return id;
}
function sdkDeclarations(node) {
    if (!node) return [];
    let symbol=checker.getSymbolAtLocation(node.name || node.argumentExpression || node);
    if (symbol && (symbol.flags & ts.SymbolFlags.Alias)) symbol=checker.getAliasedSymbol(symbol);
    return (symbol?.declarations || []).filter(d=>d.getSourceFile()===sdkFile);
}
const queryFile = program.getSourceFile(queriesName);
const queryNodes = new Map([...queries.keys()].map((path,i)=>[path,queryFile.statements[i+1].expression]));
for (const path of paths) {
    const rows=input.members[path];
    records[path]={uses:rows.length,sourceResolved:0,pathResolved:0,declarations:new Set(),receiverTypes:new Set(),resultTypes:new Set(),examples:{}};
    for (const [start,end,op] of rows) {
        const key=start+','+end;
        if (!sites.has(key)) sites.set(key,[]);
        sites.get(key).push({path,op,start,end});
    }
}
function visit(n) {
    if (ts.isCallExpression(n)) infer(n,()=>sourceCalls(n));
    if (ts.isPropertyAccessExpression(n) || ts.isElementAccessExpression(n) || ts.isIdentifier(n)) {
        const hits=sites.get(sourceOffsets[n.getStart(source)]+','+sourceOffsets[n.end]);
        if (hits) for (const h of hits) {
            let decls=infer(n,()=>sdkDeclarations(n)) || [];
            if (decls.length && (h.op==='call' || h.op==='new') && (ts.isCallExpression(n.parent) || ts.isNewExpression(n.parent)) && n.parent.expression===n) {
                const d=infer(n,()=>checker.getResolvedSignature(n.parent)?.getDeclaration());
                if (d?.getSourceFile()===sdkFile) {
                    decls=[d];
                    const resultType=infer(n,()=>checker.typeToString(checker.getTypeAtLocation(n.parent)));
                    if (resultType) records[h.path].resultTypes.add(resultType);
                }
            }
            if (decls.length) {
                const row=records[h.path]; row.sourceResolved++;
                if (n.expression) {
                    const receiver=infer(n,()=>checker.typeToString(checker.getTypeAtLocation(n.expression)));
                    if (receiver) row.receiverTypes.add(receiver);
                }
                for (const d of decls) row.declarations.add(declarationId(d));
                row.examples.source ??= [h.start,h.end];
            }
        }
    }
    ts.forEachChild(n,visit);
}
visit(source);
for (const path of paths) {
    const row=records[path], missing=row.uses-row.sourceResolved;
    if (missing) {
        const ds=sdkDeclarations(queryNodes.get(path));
        if (ds.length) {
            row.pathResolved=missing;
            for(const d of ds) row.declarations.add(declarationId(d));
        }
    }
    row.declarations=[...row.declarations].sort();
    row.receiverTypes=[...row.receiverTypes].sort();
    row.resultTypes=[...row.resultTypes].sort();
}
process.stdout.write(JSON.stringify({sha256:input.sha256, sdkSha256:input.sdkSha256, compilerVersion:ts.version,
    sourceParseDiagnostics:source.parseDiagnostics.map(d=>d.code), declarations, localCalls, inferenceLimits, members:records}));
