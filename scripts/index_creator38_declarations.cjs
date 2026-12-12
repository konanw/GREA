// Read the declarations shipped with Creator. Only public symbol names and ownership go into GREA.
'use strict';
const fs = require('node:fs'), crypto = require('node:crypto');
const [sdk, declarations, revision, output] = process.argv.slice(2);
const ts = require(sdk), raw = fs.readFileSync(declarations);
const source = ts.createSourceFile('cc.d.ts', raw.toString('utf8'), ts.ScriptTarget.Latest, true);
const types = new Map(), aliases = new Map();
function record(owner) {
    if (!types.has(owner)) types.set(owner, {owner, methods:new Set(), staticMethods:new Set(), properties:new Set()});
    return types.get(owner);
}
function visit(statements, prefix) {
    for (const statement of statements) {
        const name = statement.name?.text;
        if (name === '__private' || name?.startsWith('_')) continue;
        const owner = prefix + (name ? '.' + name : '');
        if (ts.isModuleDeclaration(statement) && ts.isModuleBlock(statement.body)) visit(statement.body.statements, owner);
        if (ts.isClassDeclaration(statement) || ts.isInterfaceDeclaration(statement)) {
            const type = record(owner);
            for (const member of statement.members) {
                const key = member.name?.text;
                if (!key || key.startsWith('_') || member.modifiers?.some(m => m.kind===ts.SyntaxKind.PrivateKeyword || m.kind===ts.SyntaxKind.ProtectedKeyword)) continue;
                if (ts.isMethodDeclaration(member) || ts.isMethodSignature(member)) {
                    type.methods.add(key);
                    if (member.modifiers?.some(m=>m.kind===ts.SyntaxKind.StaticKeyword)) type.staticMethods.add(key);
                } else if (ts.isGetAccessor(member) || ts.isSetAccessor(member) || ts.isPropertyDeclaration(member) || ts.isPropertySignature(member)) type.properties.add(key);
            }
        } else if (ts.isFunctionDeclaration(statement)) record(prefix).methods.add(name);
        else if (ts.isVariableStatement(statement)) for (const d of statement.declarationList.declarations) {
            const key = d.name.text;
            if (!key || key.startsWith('_')) continue;
            record(prefix).properties.add(key);
            if (d.type && ts.isTypeReferenceNode(d.type)) aliases.set(prefix+'.'+key,prefix+'.'+d.type.typeName.getText(source));
        } else if (ts.isImportEqualsDeclaration(statement)) aliases.set(owner,prefix+'.'+statement.moduleReference.getText(source));
    }
}
const cc = source.statements.find(n=>ts.isModuleDeclaration(n) && n.name.text==='cc');
if (!cc || source.parseDiagnostics.length) throw Error('Invalid Creator cc declaration file');
visit(cc.body.statements,'cc');
const sorted = set => [...set].sort();
const pages = [...types.values()].sort((a,b)=>a.owner<b.owner?-1:1).map(t=>({owner:t.owner,methods:sorted(t.methods),staticMethods:sorted(t.staticMethods),properties:sorted(t.properties)}));
const data={documentation:'https://docs.cocos.com/creator/3.8/api/en/',sourceRevisions:[revision],declarationSha256:crypto.createHash('sha256').update(raw).digest('hex'),
    aliases:Object.fromEntries([...aliases].filter(([,type])=>types.has(type)).sort()),pages};
const head={...data};delete head.pages;
fs.writeFileSync(output,JSON.stringify(head,null,2).slice(0,-2)+',\n  "pages": [\n    '+pages.map(v=>JSON.stringify(v)).join(',\n    ')+'\n  ]\n}\n');
