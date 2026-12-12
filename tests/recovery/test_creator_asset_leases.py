"""The source asset cache reports what it keeps and lets go, so the framework's AssetLeases count it (F3 resources R3)."""
import json
import subprocess
from pathlib import Path

from grea.host.provider_tools import node_executable

LOADING = Path(__file__).resolve().parents[2] / 'src/grea/recovery/targets/CreatorAssetLoading.js'

HARNESS = r'''
const fs = require('fs');
let factory;
global.define = (name, body) => { const module = {}; body(null, module); factory = module.exports; };
// The file ends by requiring itself, as the source runtime's module loader expects; the factory is enough here.
eval(fs.readFileSync(process.argv[2], 'utf8').replace(/require\("grea\/creator-asset-loading"\);?\s*$/, ''));
const timers = [];
global.setTimeout = (fn) => { timers.push(fn); };
const drain = () => { while (timers.length) timers.shift()(); };
class Cache { constructor() { this.map = new Map(); } get(k) { return this.map.get(k); } add(k, v) { this.map.set(k, v); }
  remove(k) { this.map.delete(k); } forEach(fn) { this.map.forEach((v, k) => fn(v, k)); } }
class Asset {}
const cc = {Asset};
// Assets by uuid: a prefab that depends on a texture.
const infos = {prefab: {uuid: 'prefab', path: 'ui/prefab'}, texture: {uuid: 'texture', path: 'ui/texture'}};
const deps = {prefab: ['texture'], texture: []};
function Bundle() {}
Bundle.prototype.getAssetInfo = function (id) { return infos[id]; };
Bundle.prototype.getInfoWithPath = function (path) { return Object.values(infos).find(i => i.path === path); };
const bundle = new Bundle(); bundle.name = 'ui';
const manager = {assets: new Cache(), _files: new Cache(), _parsed: new Cache(), bundles: [bundle], resources: bundle,
  getBundle: name => name === 'ui' ? bundle : null};
const opened = [];
function openAsset(bundleName, uuid) {
  const asset = new Asset(); asset._uuid = uuid; asset.refCount = 0; asset.__sourceDependencies = deps[uuid];
  asset.addRef = function () { this.refCount++; return this; };
  asset.decRef = function () { if (this.refCount > 0) this.refCount--; return this; };
  opened.push(uuid);
  return asset;
}
const log = [];
const leases = {hold: a => log.push('hold ' + a._uuid), letGo: a => log.push('letGo ' + a._uuid)};
factory(cc, manager, Bundle, {id: '24', missing: v => v, finishScene() {}}, t => typeof t === 'function', openAsset, fn => fn(), leases);
const results = {};
manager.loadAny({uuid: 'texture'}, {}, null, (err, asset) => { results.texture = asset; }); drain();
manager.loadAny({uuid: 'prefab'}, {}, null, (err, asset) => { results.prefab = asset; }); drain();
log.push('loaded');
// Asking again returns the cached asset: no second hold.
manager.loadAny({uuid: 'prefab'}, {}, null, () => {}); drain();
log.push('cached');
// The texture is still owned by the prefab, so releasing it unforced keeps it; releasing the prefab releases both.
results.texture.addRef(); results.texture.decRef(); drain();
log.push('texture unowned release skipped');
manager.releaseAsset(results.prefab); drain();
log.push('prefab released');
manager.loadAny({uuid: 'prefab'}, {}, null, () => {}); drain();
manager.releaseAll(); drain();
console.log(JSON.stringify({log, opened}));
'''


def test_source_asset_cache_reports_what_it_keeps_and_lets_go(tmp_path):
    harness = tmp_path / 'harness.js'
    harness.write_text(HARNESS)
    run = subprocess.run([node_executable(), str(harness), str(LOADING)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)
    assert result['log'] == [
        'hold texture', 'hold prefab', 'loaded',
        # Asking again returns the cached asset: no second hold.
        'cached',
        # decRef to zero schedules a release, which the prefab's ownership of the texture stops.
        'texture unowned release skipped',
        # Releasing the prefab lets it go, then the texture no other asset owns.
        'letGo prefab', 'letGo texture', 'prefab released',
        # A reload holds the prefab again (its texture loads when it is used); releasing all lets it go.
        'hold prefab', 'letGo prefab']
    assert result['opened'] == ['texture', 'prefab', 'prefab']
    # Every hold has its let-go: the counts the framework keeps come back to zero.
    holds = [line.split()[1] for line in result['log'] if line.startswith('hold ')]
    goes = [line.split()[1] for line in result['log'] if line.startswith('letGo ')]
    assert sorted(holds) == sorted(goes)
