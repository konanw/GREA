// Run with Node's test runner. Geometry values also have source-SDK and native Player receipts.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const file = path.join(__dirname, '../../src/grea/recovery/targets/CreatorViewport.js');
let install;
vm.runInNewContext(fs.readFileSync(file,'utf8'), {
    define(id, factory) { const m={}; factory(null,m); install=m.exports; }, require() {}
});
for (const family of ['24','38']) test('Creator '+family+' policies, resize and visible bounds', () => {
    const events=[], applied=[];
    const cc={size:(width,height)=>({width,height}),rect:(x,y,width,height)=>({x,y,width,height}),v2:(x,y)=>({x,y})};
    const view={emit:key=>events.push(key)};
    const resize=install(cc,view,family==='38',750,1334,(...v)=>applied.push(v));
    view.setDesignResolutionSize(640,480,cc.ResolutionPolicy.SHOW_ALL);
    assert.equal(view.getViewportRect().y,family==='38'?386:385.75);
    assert.equal(view.getVisibleSize().width,640);
    assert.equal(cc.visibleRect.topRight.y,480);
    const before=applied.length;
    view.setResolutionPolicy(cc.ResolutionPolicy.FIXED_WIDTH);
    assert.equal(applied.length,before+(family==='38'?1:0));
    view.setResizeCallback(()=>events.push('callback'));
    resize(1000,500);
    assert.deepEqual(applied.at(-1),[1.5625,1.5625,0,0,1000,500]);
    assert.deepEqual(events.slice(-3),['design-resolution-changed','canvas-resize','callback']);
    assert.equal(cc.winSize.height,320);
    const count=events.length;
    resize(1000,500);
    assert.equal(events.length,count);
    view.setDesignResolutionSize(-1,10,0);
    assert.equal(events.length,count);
});
