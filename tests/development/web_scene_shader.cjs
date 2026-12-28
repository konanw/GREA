// Cases for shader.js, the translation of a page's material into a Unity shader. Run by test_web_scene.py, one case at a time.
const assert = require('node:assert/strict');
const path = require('node:path');
const { shader } = require(path.join(__dirname, '../../src/grea/development/web_scene/shader.js'));

const VERTEX = 'varying vec3 vW; void main() { vW = (modelMatrix * vec4(position, 1.)).xyz; gl_Position = projectionMatrix * viewMatrix * vec4(vW, 1.); }';
const ink = (vertex, fragment, more = {}) => ({ kind: 'own', name: 'test', vertex, fragment, defines: {}, map: false, tint: 0, cutoff: 0, side: 0, isClear: false, isFlat: false, isInstanced: false,
  isPlaced: false, instanceColor: false, fog: '', offset: null, ...more });
const told = (from, own = {}, more = {}) => shader(from, own, { textures: [{ isColor: true }, { isColor: false }], has: {}, lamps: [], shaded: null, ...more });
const make = (fragment, own, vertex = VERTEX, more) => told(ink(vertex, fragment), own, more).text;
const lambert = (more = {}) => ink(`varying vec3 vViewPosition;\n#include <common>\n#include <uv_pars_vertex>\n#include <color_pars_vertex>\n#include <fog_pars_vertex>\n#include <normal_pars_vertex>
  void main() {\n#include <uv_vertex>\n#include <color_vertex>\n#include <beginnormal_vertex>\n#include <defaultnormal_vertex>\n#include <normal_vertex>\n#include <begin_vertex>\n#include <project_vertex>
  vViewPosition = - mvPosition.xyz;\n#include <fog_vertex>\n}`,
`uniform vec3 diffuse; uniform float opacity; varying vec3 vViewPosition;\n#include <common>\n#include <uv_pars_fragment>\n#include <map_pars_fragment>\n#include <color_pars_fragment>\n#include <fog_pars_fragment>\n#include <normal_pars_fragment>
  void main() { vec4 diffuseColor = vec4(diffuse, opacity); ReflectedLight reflectedLight = ReflectedLight(vec3(0.), vec3(0.), vec3(0.), vec3(0.));\n#include <map_fragment>\n#include <color_fragment>
  #include <normal_fragment_begin>\n#include <lights_fragment_begin>\nvec3 outgoingLight = reflectedLight.directDiffuse + reflectedLight.indirectDiffuse;\n#include <opaque_fragment>\n#include <colorspace_fragment>\n#include <fog_fragment>\n}`,
{ kind: 'lambert', ...more });
const PLAIN = { diffuse: { set: [1, .5, 0] }, opacity: { set: [1] } };

const cases = {
  'the sides of a matrix product change places'() {
    const text = make('varying vec3 vW; void main() { vec2 at = mat2(.8, -.6, .6, .8) * vW.xz / 3.; gl_FragColor = vec4(at, 0., 1.); }');
    assert.match(text, /mul\(vW\.xz, float2x2\(\.8, ?-\.6, ?\.6, ?\.8\)\) \/ 3\./);
    assert.match(text, /mul\(float4\(position, 1\.\), modelMatrix\)/);
    assert.match(text, /gl_Position = mul\(float4\(vW, 1\.\), mul\(viewMatrix, projectionMatrix\)\)/);
  },
  'one number fills a vector and lies on the diagonal of a matrix'() {
    const text = make('varying vec3 vW; void main() { mat3 one = mat3(2.); gl_FragColor = vec4(one * vec3(.5), 1.); }');
    assert.match(text, /float3x3 one = pageMat3\(2\.\)/);
    assert.match(text, /mul\(\(\(float3\)\(\.5\)\), one\)/);
  },
  'words that mean something here get another name'() {
    assert.match(make('varying vec3 vW; void main() { float line = vW.x; gl_FragColor = vec4(line); }'), /float g_line = vW\.x/);
    assert.match(make('varying vec3 vW; uniform sampler2D noise; void main() { gl_FragColor = texture2D(noise, vW.xz); }', { noise: { texture: 1 } }), /sampler2D _Map_noise;/);
  },
  'a function that takes a texture is written for each one, and only color is decoded'() {
    const text = make(`varying vec3 vW; uniform sampler2D tA, tB; vec3 pick(sampler2D from, vec2 at) { return texture2D(from, at).rgb; }
      void main() { gl_FragColor = vec4(pick(tA, vW.xz) + pick(tB, vW.xz), 1.); }`, { tA: { texture: 0 }, tB: { texture: 1 } });
    assert.match(text, /p_pick_tA\(vW\.xz\) \+ p_pick_tB\(vW\.xz\)/);
    assert.match(text, /page_tA\(float2 at\) \{ return PageColor/);
    assert.match(text, /page_tB\(float2 at\) \{ return \(tex2D/);
  },
  'what is not known is an error'() {
    for (const [code, said] of [['gl_FragColor = vec4(wobble(vW), 1.);', /wobble/], ['gl_FragColor = vec4(uMuch);', /uMuch/]])
      assert.throws(() => make(`varying vec3 vW; uniform float uMuch; void main() { ${code} }`), said);
    assert.throws(() => make('uniform vec4 uAll[4]; void main() { gl_FragColor = uAll[0]; }'), /uAll/);
    assert.throws(() => make('struct Lamp { vec3 at; }; void main() { gl_FragColor = vec4(1.); }'), /struct/);
    assert.throws(() => make('#define TWICE(x) (x * 2.)\nvoid main() { gl_FragColor = vec4(TWICE(1.)); }'), /TWICE/);
    assert.throws(() => make('void main() {\n#include <my_own_piece>\ngl_FragColor = vec4(1.); }'), /my_own_piece/);
    assert.throws(() => make('uniform sampler2D tA; void main() { gl_FragColor = texture2D(tA, vec2(0.)); }', { tA: { set: [1] } }), /tA/);
  },
  'conditions and plain macros are worked out'() {
    const text = make('#define WIDE 1.5\n#define DEEP (WIDE * 2.)\n#if defined(NEVER) || 2 > 3\nuniform float uNo;\n#elif 1\nvarying vec3 vW;\n#else\nbroken(\n#endif\nvoid main() {\n#ifdef NEVER\n#ifndef ALSO\ngl_FragColor = vec4(uNo);\n#endif\n#else\ngl_FragColor = vec4(DEEP);\n#endif\n}');
    assert.match(text, /\(1\.5 \* 2\.\)/);
    assert.doesNotMatch(text, /uNo|broken/);
  },
  'numbers of the page are values of the material, the time runs on and the camera is followed'() {
    const made = told(ink(VERTEX, 'varying vec3 vW; uniform float uTime; uniform vec3 uTone, uEye; void main() { gl_FragColor = vec4(uTone * uTime + uEye, 1.); }'),
      { uTime: { time: 1.5, start: 2 }, uTone: { set: [.1, .2, .3] }, uEye: { eye: true } });
    assert.deepEqual(made.values, { _Page_uTime: [2, 0, 0, 0], _Page_uTone: [.1, .2, .3, 0] });
    assert.match(made.text, /uTime = _Page_uTime\.x \+ pageTime \* 1\.500000;/);
    assert.match(made.text, /uEye = pageEye;/);
  },
  'materials that differ only in their numbers are the same shader'() {
    assert.equal(told(lambert(), PLAIN).text, told(lambert(), { ...PLAIN, diffuse: { set: [0, 0, 1] } }).text);
  },
  'every light becomes a line of a lambert surface, and only the sun is shaded'() {
    const lamps = [{ kind: 'even', tone: [1, 1, 1] }, { kind: 'sky', tone: [0, 0, 1], low: [0, 1, 0], from: [0, 1, 0] }, { kind: 'sun', tone: [3, 3, 3], from: [0, 1, 0], isShaded: true },
      { kind: 'point', tone: [5, 5, 5], at: [1, 2, 3], reach: 10, fade: 2 }, { kind: 'spot', tone: [5, 5, 5], at: [1, 2, 3], from: [0, 1, 0], reach: 0, fade: 2, cone: [.5, .7] }];
    const made = told(lambert(), PLAIN, { lamps, shaded: { box: [0, 0, 10, 10] } });
    assert.equal(made.text.match(/reflectedLight\.(in)?directDiffuse \+=/g).length, 5);
    assert.equal(made.text.match(/\* pageSun/g).length, 1);
    assert.equal(made.textures.pageShade, 'shade');
    assert.doesNotMatch(told(lambert(), PLAIN, { lamps }).text, /pageSun|pageShade/);
  },
  'pictures, colors of points and fog are only there when the material has them'() {
    const plain = told(lambert(), PLAIN, { has: { uv: 2, normal: 3 } }).text;
    assert.doesNotMatch(plain, /vMapUv|vColor|vFogDepth/);
    const made = told(lambert({ map: true, tint: 3, fog: 'even' }), { ...PLAIN, map: { texture: 0 }, mapTransform: { set: [2, 0, 0, 0, 2, 0, 0, 0, 1] }, fogColor: { set: [1, 1, 1] }, fogNear: { set: [1] }, fogFar: { set: [9] } },
      { has: { uv: 2, normal: 3, color: 3 } });
    assert.match(made.text, /mapTransform = float3x3\(2\., 0\., 0\., 0\., 2\., 0\., 0\., 0\., 1\.\)/);
    assert.match(made.text, /color = pageIn\.more0\.xyz;/);
    assert.match(made.text, /smoothstep\(fogNear, fogFar, vFogDepth\)/);
    assert.deepEqual(made.places, { color: 0 });
  },
  'many pieces in one mesh bring their places and colors along'() {
    const made = told(lambert({ isInstanced: true, isPlaced: true, instanceColor: true }), PLAIN, { has: { normal: 3, instanceColor: 3 } });
    assert.deepEqual(made.places, { instanceColor: 0, instanceMatrix: [1, 2, 3] });
    assert.match(made.text, /instanceMatrix = PagePlace\(pageIn\.more1, pageIn\.more2, pageIn\.more3\);/);
    assert.match(made.text, /vColor\.xyz \*= instanceColor\.xyz;/);
  },
  'data that no mesh has counts as nothing'() {
    const made = told(ink('attribute float aTall; varying float vTall; void main() { vTall = aTall; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
      'varying float vTall; void main() { gl_FragColor = vec4(vTall); }'));
    assert.doesNotMatch(made.text, /aTall = pageIn/);
    assert.deepEqual(made.places, {});
  },
  'more data for each point than Unity takes is an error'() {
    const names = Array.from({ length: 8 }, (_, at) => `aMany${at}`), vertex = `${names.map(name => `attribute vec4 ${name};`).join(' ')} varying vec4 vAll; void main() { vAll = ${names.join(' + ')}; gl_Position = vAll; }`;
    assert.throws(() => told(ink(vertex, 'varying vec4 vAll; void main() { gl_FragColor = vAll; }'), {}, { has: Object.fromEntries(names.map(name => [name, 4])) }), /more data/);
  },
};

if (process.argv[2]) cases[process.argv[2]]();
else console.log(JSON.stringify(Object.keys(cases)));
