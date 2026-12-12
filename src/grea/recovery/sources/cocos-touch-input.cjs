'use strict';
const {walk, freeNames} = require('./cocos-engine-scope.cjs');

// Keep the original coordinate and touch-history methods without starting a second
// engine renderer, DOM event dispatcher or platform input loop in the Unity Player.
module.exports = function touchInput(table, {code,key,member,prop,properties,statements,last,children,evidence,add}) {
    const modules=new Map();
    for (const p of table.properties) {
        const tuple=p.value?.elements;
        if (!tuple || tuple.length!==2 || tuple[0]?.type!=='FunctionExpression' || !properties(tuple[1])) continue;
        const [fn,deps]=tuple, {vars,assignments}=statements(fn);
        if (vars.has('cc') || fn.params.some(p=>p.type!=='Identifier' || p.name==='cc')) continue;
        const assigned=path=>{
            const matches=assignments.filter(a=>member(a.left)===path);
            return matches.length===1 ? matches[0].right : null;
        };
        modules.set(key(p),{fn,deps,vars,assigned,exports:fn.params[1]?.name+'.exports'});
    }
    function functions(obj,names,allowed) {
        const methods={};
        for (const name of names) {
            const fn=prop(obj,name);
            if (fn?.type!=='FunctionExpression' || ![...freeNames(fn,children)].every(k=>allowed.includes(k))) return null;
            methods[name]=code(fn);
        }
        return methods;
    }
    function sysConstants(item) {
        if (!item) return null;
        const root=item.vars.get(member(item.assigned(item.exports)));
        if (member(root?.consequent)!=='cc.sys' || root.alternate?.type!=='CallExpression') return null;
        const init=root.alternate.callee;
        if (init?.type!=='FunctionExpression') return null;
        const locals=statements(init).vars;
        const owner=[...locals].find(([,v])=>member(v)==='cc.sys')?.[0];
        if (!owner) return null;
        const first=init.body.body.find(s=>s.type==='IfStatement')?.test;
        const constants=[];
        for (const expr of first?.expressions || []) {
            const field=member(expr.left);
            if (expr.type==='AssignmentExpression' && expr.operator==='=' && field?.startsWith(owner+'.BROWSER_TYPE_') &&
                typeof expr.right.value==='string') constants.push([field.slice(owner.length+1),expr]);
        }
        return ['BROWSER_TYPE_FIREFOX','BROWSER_TYPE_UNKNOWN'].every(k=>constants.some(([name])=>name===k)) ? constants : null;
    }
    for (const item of modules.values()) {
        const {fn,assigned,vars} = item;
        const touch=assigned('cc.Touch'), proto=assigned('cc.Touch.prototype');
        if (touch?.type==='FunctionExpression' && properties(proto) && !item.deps.properties.length &&
            ['getLocation','getDelta','getID','setTouchInfo','_setPrevPoint'].every(k=>prop(proto,k)?.type==='FunctionExpression') &&
            [...freeNames(fn,children)].every(id=>id==='cc') &&
            fn.body.body.every(s=>s.directive || (s.type==='ExpressionStatement' &&
                (s.expression.type==='SequenceExpression'?s.expression.expressions:[s.expression]).every(a=>
                    a.type==='AssignmentExpression' && [touch,proto].includes(a.right))))) {
            add('cc.Touch','module','('+code(fn)+')();',fn,proto.properties.filter(p=>key(p)!=='constructor').map(p=>'cc.Touch.prototype.'+key(p)),
                ['cc.Vec2','cc.view.convertToLocationInView']);
        }
        const view=assigned('cc.view');
        if (view?.type==='NewExpression' && member(assigned(item.exports))==='cc.view') {
            const ctor=member(view.callee), init=vars.get(ctor);
            if (init?.type!=='FunctionExpression') continue;
            const mixins=[...walk(fn.body,children,true)].filter(n=>n.type==='CallExpression' && member(n.callee)==='cc.js.mixin' &&
                member(n.arguments[0])===ctor+'.prototype' && properties(n.arguments[1]));
            if (mixins.length!==1) continue;
            const methods=functions(mixins[0].arguments[1],['convertToLocationInView','_convertPointWithScale','_convertTouchesWithScale'],['cc']);
            if (!methods) continue;
            const settings=['_viewportRect','_designResolutionSize','_scaleX','_scaleY','_isRotated','_devicePixelRatio'];
            const state=statements(init), self=[...state.vars].find(([,v])=>v?.type==='ThisExpression')?.[0];
            const props={};
            for (const name of settings) {
                const writes=state.assignments.filter(a=>member(a.left)===self+'.'+name);
                if (writes.length!==1) break;
                const exp=writes[0].right;
                if (exp.type==='CallExpression') {
                    if (!['cc.rect','cc.size'].includes(member(exp.callee)) || !exp.arguments.every(a=>a.type==='Literal' && typeof a.value==='number')) break;
                } else if (!(exp.type==='Literal' || (exp.type==='UnaryExpression' && exp.operator==='!' && exp.argument.type==='Literal'))) break;
                props[name]=code(exp);
            }
            if (Object.keys(props).length!==settings.length) continue;
            const prefix='cc.view.', primary=prefix+'convertToLocationInView';
            const lines=Object.entries({...props,...methods}).map(([k,v])=>prefix+k+'='+v+';');
            add(primary,'module',lines.join('\n'),fn,Object.keys(methods).map(k=>prefix+k).filter(k=>k!==primary),['cc.Vec2','cc.Rect','cc.Size']);
        }
        const manager=member(last(assigned('cc.internal.inputManager')));
        if (!manager || ![manager,'cc.internal.inputManager'].includes(member(last(assigned(item.exports))))) continue;
        const config=vars.get(manager);
        if (!properties(config)) continue;
        const sysImports=[];
        for (const [name,init] of vars) {
            if (init?.type!=='CallExpression' || member(init.callee)!==fn.params[0]?.name) continue;
            const provider=modules.get(String(prop(item.deps,init.arguments[0]?.value)?.value));
            const constants=sysConstants(provider);
            if (constants) sysImports.push({name,provider,constants});
        }
        const buffers=[...vars].filter(([,v])=>v?.type==='CallExpression' && member(v.callee)==='cc.v2' && v.arguments.length===0);
        if (sysImports.length!==1 || buffers.length!==1) continue;
        const {name,provider,constants}=sysImports[0], [buffer,init]=buffers[0];
        const methods=functions(config,['getTouchesByEvent','getTouchByXY','getPreTouch','setPreTouch'],['cc',name,buffer]);
        const pool=prop(config,'_preTouchPool'), pointer=prop(config,'_preTouchPoolPointer'), point=prop(config,'_preTouchPoint');
        if (!methods || pool?.type!=='ArrayExpression' || pool.elements.length || pointer?.value!==0 ||
            point?.type!=='CallExpression' || member(point.callee)!=='cc.v2' || !point.arguments.every(a=>a.value===0)) continue;
        for (const [k,expr] of constants) add('cc.sys.'+k,'static_value',code(expr.right),expr);
        const prefix='cc.internal.inputManager.', primary=prefix+'getTouchesByEvent';
        const values={_glView:'cc.view',_preTouchPoint:code(point),_preTouchPool:code(pool),_preTouchPoolPointer:code(pointer),...methods};
        const body=Object.entries(values).map(([k,v])=>prefix+k+'='+v+';').join('\n');
        add(primary,'module','(function(){var '+name+'=cc.sys,'+buffer+'='+code(init)+';\n'+body+'})();',fn,
            Object.keys(methods).map(k=>prefix+k).filter(k=>k!==primary),['cc.Touch','cc.sys.BROWSER_TYPE_FIREFOX','cc.sys.BROWSER_TYPE_UNKNOWN'],[evidence(provider.fn)]);
    }
};
