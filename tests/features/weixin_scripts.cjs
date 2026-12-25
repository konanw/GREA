// Runs the scripts weixin-export puts into a package with a stand-in for the phone. Usage: node weixin_scripts.cjs <targets> <folder> <case>
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const [targets, folder, name] = process.argv.slice(2);

function phone({ writes = Infinity } = {}) {
  const at = file => file.replace('phone://', folder + '/');
  const left = { writes }, hidden = [], said = [];
  const guard = () => { if (left.writes-- <= 0) throw { errMsg: 'writeFileSync:fail the maximum size of the file storage limit is exceeded' }; };
  const manager = {
    readFileSync: (file, encoding) => { const raw = fs.readFileSync(at(file)); return encoding ? raw.toString('utf8') : raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.length); },
    writeFileSync: (file, data) => { guard(); fs.writeFileSync(at(file), typeof data === 'string' ? data : Buffer.from(data)); },
    readdirSync: file => fs.readdirSync(at(file)), unlinkSync: file => fs.unlinkSync(at(file)), renameSync: (a, b) => fs.renameSync(at(a), at(b)),
    accessSync: file => fs.accessSync(at(file)), mkdirSync: (file, recursive) => fs.mkdirSync(at(file), { recursive }),
  };
  const world = { wx: { env: { USER_DATA_PATH: 'phone:/' + '/user' }, getFileSystemManager: () => manager, onHide: f => hidden.push(f) },
    console: { error: text => said.push(text), log() {} }, setTimeout, clearTimeout, Date, Math, JSON, Object, Array, Set, Uint8Array, Number, String, Error };
  world.GameGlobal = world;
  return { world, left, hidden, said };
}
const load = (world, file) => vm.runInNewContext(fs.readFileSync(path.join(targets, file), 'utf8'), world);

// The part of Emscripten's IDBFS the script uses, on a plain table of files.
function engine() {
  const disk = {};
  return { disk,
    put: (file, text, time) => { disk[file] = { mode: 33206, timestamp: new Date(time), contents: new Uint8Array(Buffer.from(text)) }; },
    dir: file => { disk[file] = { mode: 16895, timestamp: new Date(1) }; },
    text: file => disk[file] && Buffer.from(disk[file].contents).toString(),
    getLocalSet: (mount, done) => done(null, { type: 'local', entries: Object.fromEntries(Object.entries(disk).map(([k, v]) => [k, { timestamp: v.timestamp }])) }),
    loadLocalEntry: (file, done) => done(null, { ...disk[file] }),
    storeLocalEntry: (file, entry, done) => { disk[file] = { ...entry }; done(null); } };
}
const start = (options) => { const p = phone(options), e = engine(); load(p.world, 'WeixinFiles.js');
  p.world.greaFiles.sync(e, {}, true, problem => assert.equal(problem, null)); return { ...p, e, save: () => new Promise(done => p.world.greaFiles.sync(e, {}, false, done)) }; };
const stored = () => fs.readdirSync(path.join(folder, 'user/grea-files'));

const cases = {
  async 'saves are there after a restart'() {
    const a = start(); a.e.dir('/idbfs/g'); a.e.put('/idbfs/g/save', '进度 1', 1000); a.e.put('/idbfs/g/empty', '', 1000); await a.save();
    const b = start(); assert.equal(b.e.text('/idbfs/g/save'), '进度 1'); assert.equal(b.e.text('/idbfs/g/empty'), ''); assert.ok(b.e.disk['/idbfs/g'] && !b.e.disk['/idbfs/g'].contents);
    delete b.e.disk['/idbfs/g/empty']; b.e.put('/idbfs/g/save', '进度 2', 2000); await b.save();
    const c = start(); assert.equal(c.e.text('/idbfs/g/save'), '进度 2'); assert.ok(!('/idbfs/g/empty' in c.e.disk)); assert.deepEqual(c.said, []);
  },
  async 'nothing is written when nothing changed and old files are removed'() {
    const a = start(); for (let i = 0; i < 5; i++) { a.e.put('/s', 'v' + i, 1000 + i); await a.save(); }
    const before = stored(); assert.equal(before.length, 4, before.join()); await a.save(); assert.deepEqual(stored(), before);
  },
  async 'a write in the same millisecond as the copy is noticed'() {
    const a = start(), now = Date.now(); a.e.put('/s', 'aaa', now); await a.save(); a.e.put('/s', 'bbb', now); await a.save(); assert.equal(start().e.text('/s'), 'bbb');
  },
  async 'a copy that broke off leaves the one before it'() {
    const a = start(); a.e.put('/s', 'good', 1000); a.e.put('/t', 'good', 1000); await a.save();
    a.left.writes = 1; a.e.put('/s', 'half', 2000); a.e.put('/t', 'half', 2000); assert.ok(await a.save()); assert.match(a.said[0], /maximum size/);
    const b = start(); assert.equal(b.e.text('/s'), 'good'); assert.equal(b.e.text('/t'), 'good');
    a.left.writes = Infinity; assert.equal(await a.save(), null); assert.equal(start().e.text('/s'), 'half');
  },
  async 'a damaged file is replaced by the copy before it, and never deleted'() {
    const a = start(); a.e.put('/s', 'first', 1000); await a.save(); a.e.put('/s', 'second', 2000); await a.save();
    const at = file => path.join(folder, 'user/grea-files', file); fs.writeFileSync(at('2-0'), 'secon?');
    const b = start(); assert.equal(b.e.text('/s'), 'first'); assert.equal(b.said.length, 1);
    fs.writeFileSync(at('1-0'), 'f'); const c = start(); assert.equal(c.e.text('/s'), undefined);
    assert.ok(fs.readdirSync(path.join(folder, 'user')).some(one => one.startsWith('grea-files-damaged-')));
    c.e.put('/s', 'new', 3000); await c.save(); assert.equal(start().e.text('/s'), 'new');
  },
  async 'leaving the game does not wait'() {
    const a = start(); a.e.put('/s', '1', 1000); await a.save(); a.e.put('/s', '2', 2000); const later = a.save(); assert.equal(start().e.text('/s'), '1');
    a.hidden[0](); assert.equal(start().e.text('/s'), '2'); await later;
    a.e.put('/s', '3', 3000); a.hidden[0](); assert.equal(start().e.text('/s'), '3');
  },
  async 'a missing interface does not stop the game'() {
    const { world, said } = phone(), sent = []; world.WXGameKit = { loader: { module: { SendMessage: (...words) => sent.push(words) } } };
    const missing = () => { throw new TypeError('wx.setKeepScreenOn is not a function'); };
    world.WXWASMSDK = { WX_OneWayFunction: missing, WX_SyncFunction_t: missing, WXGood(a) { return [this === world.WXWASMSDK, a]; }, canvasContext: {} };
    load(world, 'WeixinCalls.js'); const kit = world.WXWASMSDK;
    assert.deepEqual(Array.from(kit.WXGood(3)), [true, 3]); assert.equal(kit.WX_SyncFunction_t('GetWindowInfo'), undefined);
    kit.WX_OneWayFunction('SetKeepScreenOn', '', '', '', '{}', 'id7'); assert.equal(sent.length, 0); await new Promise(done => setTimeout(done, 5));
    assert.deepEqual(sent.map(([to, method, text]) => [to, method, JSON.parse(text).type, JSON.parse(text).callbackId]),
      ['fail', 'complete'].map(type => ['WXSDKManagerHandler', 'SetKeepScreenOnCallback', type, 'id7']));
    kit.WX_OneWayFunction('SetKeepScreenOn', '', '', '', '{}', 'id8'); assert.equal(said.length, 2); assert.match(said[1], /SetKeepScreenOn/);
  },
  async 'the picture follows the window'() {
    const { world } = phone(); let resized; const info = { windowWidth: 400, windowHeight: 700, screenWidth: 1440, screenHeight: 900 };
    Object.assign(world, { canvas: {}, document: { body: {} }, WXGameKit: { loader: { systemInfo: {} } }, window: { _ScaleRate: 1 } });
    world.wx.getWindowInfo = () => info; world.wx.onWindowResize = f => { resized = f; };
    load(world, 'WeixinScreen.js'); assert.equal(world.canvas.getBoundingClientRect().height, 700); assert.equal(world.document.body.clientWidth, 400);
    resized({ windowWidth: 800, windowHeight: 600 }); assert.equal(world.canvas.clientWidth, 800); assert.equal(world.canvas.getBoundingClientRect().height, 600);
    assert.deepEqual({ ...world.WXGameKit.loader.systemInfo }, { width: 800, height: 600 });
  },
  async 'the safe area lies below the buttons of the platform'() {
    const ask = (change) => { const { world } = phone(), found = {}; const library = {};
      const info = { windowWidth: 400, windowHeight: 800, safeArea: { left: 0, top: 40, right: 400, bottom: 760, width: 400, height: 720 }, platform: 'ios', ...change };
      world.wx.getWindowInfo = () => info; world.wx.getDeviceInfo = () => info; world.wx.getMenuButtonBoundingClientRect = () => ({ bottom: 74 });
      Object.assign(world, { LibraryManager: { library }, mergeInto: (into, what) => Object.assign(found, what), HEAPF32: new Float32Array(8) });
      const source = fs.readFileSync(path.join(targets, '../../../../tools/unity/framework/packages/com.grea.framework/Runtime/Foundation/Plugins/WebGL/GreaSafeArea.jslib'), 'utf8');
      vm.runInNewContext(source, world); world.greaScreen = found.$greaScreen; const used = found.GreaSafeArea(0, 4);
      return [used, ...Array.from(world.HEAPF32.slice(0, 4), v => Math.round(v * 1000) / 1000)]; };
    assert.deepEqual(ask({}), [1, 0, 0.05, 1, 0.9]); assert.deepEqual(ask({ platform: 'windows' }), [1, 0, 0.05, 1, 0.95]);
    assert.deepEqual(ask({ windowWidth: 1000, safeArea: { left: 50, top: 0, right: 950, bottom: 780, width: 900, height: 780 } }), [1, 0.05, 0.025, 0.95, 1]);
    assert.deepEqual(ask({ safeArea: undefined, platform: 'mac' }), [1, 0, 0, 1, 1]);
  },
};
fs.mkdirSync(path.join(folder, 'user'), { recursive: true });
if (!name) console.log(JSON.stringify(Object.keys(cases)));
else cases[name]().then(() => console.log('ok'), problem => { console.error(problem); process.exit(1); });
