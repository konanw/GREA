'use strict';

function* walk(node, children, skipFunctions=false) {
    yield node;
    if (skipFunctions && ['FunctionExpression','FunctionDeclaration','ArrowFunctionExpression'].includes(node.type)) return;
    for (const child of children(node)) yield* walk(child,children,skipFunctions);
}

// Value factories are transpiled ES5. Collect function-scoped bindings before inspecting
// references, so a parameter in a sibling function cannot mask an outer dependency.
function freeNames(root, children) {
    const names=new Set();
    function visit(node, scopes, parent) {
        if (['FunctionExpression','FunctionDeclaration','ArrowFunctionExpression'].includes(node.type)) {
            const locals=new Set(['arguments', node.id?.name, ...node.params.map(p=>p.name)]);
            function declarations(n) {
                if (n.type==='FunctionDeclaration') { locals.add(n.id.name); return; }
                if (n.type==='FunctionExpression' || n.type==='ArrowFunctionExpression') return;
                if (n.type==='VariableDeclarator') locals.add(n.id.name);
                for (const c of children(n)) declarations(c);
            }
            declarations(node.body);
            visit(node.body,[...scopes,locals],node);
            return;
        }
        if (node.type==='Identifier' && !(parent?.type==='MemberExpression' && !parent.computed && parent.property===node) &&
            !(parent?.type==='Property' && !parent.computed && parent.key===node) &&
            !(parent?.type==='VariableDeclarator' && parent.id===node) && !scopes.some(s=>s.has(node.name))) names.add(node.name);
        for (const c of children(node)) visit(c,scopes,node);
    }
    visit(root,[],null);
    return names;
}

module.exports = {walk, freeNames};
