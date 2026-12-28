// Turns the GLSL of one three.js material into a Unity shader. No page and no engine is needed: text in, text out.
// The translated code keeps the right-handed coordinates of the page, so its formulas stay as they are; z is turned
// around only where data enters and leaves (GreaWebScene.cginc). What cannot be translated is an error, never a guess.
(() => {
  'use strict';

  const KNOWN = new Set(('alphahash_fragment alphahash_pars_fragment alphamap_fragment alphamap_pars_fragment alphatest_pars_fragment aomap_fragment aomap_pars_fragment '
    + 'batching_pars_vertex batching_vertex bsdfs bumpmap_pars_fragment clipping_planes_fragment clipping_planes_pars_fragment clipping_planes_pars_vertex '
    + 'clipping_planes_vertex cube_uv_reflection_fragment displacementmap_pars_vertex displacementmap_vertex dithering_fragment dithering_pars_fragment emissivemap_fragment '
    + 'emissivemap_pars_fragment envmap_common_pars_fragment envmap_fragment envmap_pars_fragment envmap_pars_vertex envmap_physical_pars_fragment envmap_vertex '
    + 'lightmap_pars_fragment lights_fragment_end lights_fragment_maps lights_lambert_fragment lights_lambert_pars_fragment lights_pars_begin logdepthbuf_fragment '
    + 'logdepthbuf_pars_fragment logdepthbuf_pars_vertex logdepthbuf_vertex morphcolor_vertex morphinstance_vertex morphnormal_vertex morphtarget_pars_vertex '
    + 'morphtarget_vertex normal_fragment_maps normalmap_pars_fragment premultiplied_alpha_fragment shadowmap_pars_fragment shadowmap_pars_vertex shadowmap_vertex '
    + 'shadowmask_pars_fragment skinbase_vertex skinning_pars_vertex skinning_vertex skinnormal_vertex specularmap_pars_fragment tonemapping_fragment '
    + 'tonemapping_pars_fragment lights_pars_maps colorspace_pars_fragment').split(' ')); // Off in every material that gets here, or without a counterpart to write.
  const TYPES = { bool: 'bool', int: 'int', uint: 'uint', float: 'float', void: 'void' };
  for (const n of [2, 3, 4]) Object.assign(TYPES, { [`vec${n}`]: `float${n}`, [`ivec${n}`]: `int${n}`, [`uvec${n}`]: `uint${n}`, [`bvec${n}`]: `bool${n}`,
    [`mat${n}`]: `float${n}x${n}` });
  const NAMES = { mix: 'lerp', fract: 'frac', inversesqrt: 'rsqrt', dFdx: 'ddx', dFdy: 'pageDdy', mod: 'pageMod', cameraPosition: 'pageEye',
    gl_FragCoord: 'pagePixel', gl_FrontFacing: 'pageIsFront', isOrthographic: 'pageIsFlat', ReflectedLight: 'PageLight' };
  const SAME = new Set(('radians degrees sin cos tan asin acos atan sinh cosh tanh pow exp log exp2 log2 sqrt abs sign floor ceil round trunc '
    + 'min max clamp step smoothstep length distance dot cross normalize reflect refract any all fwidth saturate transpose pageToScreen').split(' '));
  const TAKEN = new Set(('line point triangle lineadj triangleadj sample pass technique texture matrix vector half fixed linear Buffer string shared compile '
    + 'register packoffset dword asm centroid interface class namespace noise lit dst frac lerp rsqrt mul mad clip tex2D saturate stream signed '
    + 'unsigned double long short static extern volatile typedef inline sampler BlendState Texture2D').split(' '));
  const KEYWORDS = new Set('if else for while do return break continue discard const struct in out inout true false'.split(' '));
  const PREFIX = { position: 'vec3', normal: 'vec3', uv: 'vec2', uv1: 'vec2', uv2: 'vec2', uv3: 'vec2' }; // three.js declares these for every material
  const SIZES = { float: 1, int: 1, bool: 1, vec2: 2, vec3: 3, vec4: 4, mat2: 4, mat3: 9, mat4: 16 };
  const SWIZZLE = ['', 'x', 'xy', 'xyz', 'xyzw'];
  const MATRICES = ['viewMatrix', 'projectionMatrix', 'modelMatrix', 'modelViewMatrix', 'normalMatrix', 'instanceMatrix'];
  const number = value => !Number.isFinite(value) ? (() => { throw Error('a value is not a finite number'); })()
    : Number.isInteger(value) && Math.abs(value) < 1e9 ? value + '.' : Math.abs(value) < 1e-9 ? '0.' : value.toPrecision(7).replace(/^(-?\d+)(e|$)/, '$1.$2');

  /** The pieces of three.js code that are needed, written for exactly this material. */
  function chunks(ink, lamps, shaded) {
    const color = ink.tint ? `vec${ink.tint}` : 'vec3', isTinted = ink.tint || ink.instanceColor;
    return {
      common: `const float PI = 3.141592653589793; const float PI2 = 6.283185307179586; const float PI_HALF = 1.5707963267948966;
        const float RECIPROCAL_PI = 0.3183098861837907; const float RECIPROCAL_PI2 = 0.15915494309189535; const float EPSILON = 1e-6;
        float pow2(const in float x) { return x * x; } float pow3(const in float x) { return x * x * x; } float pow4(const in float x) { return x * x * x * x; }
        float max3(const in vec3 v) { return max(max(v.x, v.y), v.z); } float average(const in vec3 v) { return dot(v, vec3(0.3333333)); }
        float rand(const in vec2 at) { float a = 12.9898; float b = 78.233; float c = 43758.5453; float dt = dot(at.xy, vec2(a, b)); float sn = mod(dt, PI); return fract(sin(sn) * c); }`,
      uv_pars_vertex: ink.map ? 'varying vec2 vMapUv; uniform mat3 mapTransform;' : '',
      uv_pars_fragment: ink.map ? 'varying vec2 vMapUv;' : '',
      uv_vertex: ink.map ? 'vMapUv = (mapTransform * vec3(uv, 1.)).xy;' : '',
      map_pars_fragment: ink.map ? 'uniform sampler2D map;' : '',
      map_fragment: ink.map ? 'vec4 sampledDiffuseColor = texture2D(map, vMapUv); diffuseColor *= sampledDiffuseColor;' : '',
      color_pars_vertex: isTinted ? `varying ${color} vColor;` : '',
      color_pars_fragment: isTinted ? `varying ${color} vColor;` : '',
      color_vertex: isTinted ? `vColor = ${color}(1.); ${ink.tint ? 'vColor *= color;' : ''} ${ink.instanceColor ? 'vColor.xyz *= instanceColor.xyz;' : ''}` : '',
      color_fragment: ink.tint === 4 ? 'diffuseColor *= vColor;' : isTinted ? 'diffuseColor.rgb *= vColor;' : '',
      normal_pars_vertex: 'varying vec3 vNormal;', normal_pars_fragment: 'varying vec3 vNormal;',
      begin_vertex: 'vec3 transformed = vec3(position);', beginnormal_vertex: 'vec3 objectNormal = vec3(normal);',
      defaultnormal_vertex: `vec3 transformedNormal = objectNormal; ${ink.isInstanced ? 'transformedNormal = pageTurn(transformedNormal);' : ''} transformedNormal = normalMatrix * transformedNormal;`,
      normal_vertex: 'vNormal = normalize(transformedNormal);',
      project_vertex: 'pageSpot = (modelMatrix * instanceMatrix * vec4(transformed, 1.)).xyz; vec4 mvPosition = viewMatrix * vec4(pageSpot, 1.); gl_Position = projectionMatrix * mvPosition;',
      worldpos_vertex: 'vec4 worldPosition = vec4(pageSpot, 1.);',
      alphatest_fragment: ink.cutoff > 0 ? 'if (diffuseColor.a < alphaTest) discard;' : '',
      alphatest_pars_fragment: ink.cutoff > 0 ? 'uniform float alphaTest;' : '',
      specularmap_fragment: 'float specularStrength = 1.;',
      normal_fragment_begin: `vec3 normal = ${ink.isFlat ? 'normalize(cross(dFdx(vViewPosition), dFdy(vViewPosition)))' : 'normalize(vNormal) * pageFacing'}; vec3 nonPerturbedNormal = normal;`,
      lights_fragment_begin: lighting(lamps, shaded),
      opaque_fragment: `gl_FragColor = vec4(outgoingLight, ${ink.isClear ? 'diffuseColor.a' : '1.'});`,
      colorspace_fragment: 'gl_FragColor.rgb = pageToScreen(gl_FragColor.rgb);',
      fog_pars_vertex: ink.fog ? 'varying float vFogDepth;' : '',
      fog_vertex: ink.fog ? 'vFogDepth = -mvPosition.z;' : '',
      fog_pars_fragment: ink.fog ? `uniform vec3 fogColor; varying float vFogDepth; ${ink.fog === 'even' ? 'uniform float fogNear, fogFar;' : 'uniform float fogDensity;'}` : '',
      fog_fragment: !ink.fog ? '' : `float fogFactor = ${ink.fog === 'even' ? 'smoothstep(fogNear, fogFar, vFogDepth)' : '1. - exp(-fogDensity * fogDensity * vFogDepth * vFogDepth)'};
        gl_FragColor.rgb = mix(gl_FragColor.rgb, fogColor, fogFactor);`,
    };
  }

  /** One line for each light, with the arithmetic of a Lambert surface on the page. The numbers are the same in every material. */
  function lighting(lamps, shaded) {
    const vec = values => `vec3(${values.map(number).join(', ')})`, inView = text => `normalize((viewMatrix * vec4(${text}, 0.)).xyz)`, share = '* diffuseColor.rgb * RECIPROCAL_PI;';
    const lines = shaded ? [`float pageSun = texture2D(pageShade, (vec2(pageSpot.x, -pageSpot.z) - vec2(${number(shaded.box[0])}, ${number(shaded.box[1])}))`
      + ` / vec2(${number(shaded.box[2])}, ${number(shaded.box[3])})).r;`] : [];
    lamps.forEach(({ kind, tone, low, from, at, reach, fade, cone, isShaded }, which) => {
      const sun = shaded && isShaded ? '* pageSun ' : '';
      if (kind === 'even') lines.push(`reflectedLight.indirectDiffuse += ${vec(tone)} ${share}`);
      else if (kind === 'sky') lines.push(`reflectedLight.indirectDiffuse += mix(${vec(low)}, ${vec(tone)}, dot(normal, ${inView(vec(from))}) * .5 + .5) ${share}`);
      else if (kind === 'sun') lines.push(`reflectedLight.directDiffuse += ${vec(tone)} * saturate(dot(normal, ${inView(vec(from))})) ${sun}${share}`);
      else {
        const [away, way, much] = ['pageAway', 'pageWay', 'pageMuch'].map(word => word + which);
        lines.push(`vec3 ${way} = ${vec(at)} - pageSpot; float ${away} = length(${way}); float ${much} = 1. / max(pow(${away}, ${number(fade)}), .01);`);
        if (reach > 0) lines.push(`float pageEnd${which} = saturate(1. - pow(${away} / ${number(reach)}, 4.)); ${much} *= pageEnd${which} * pageEnd${which};`);
        if (kind === 'spot') lines.push(`${much} *= smoothstep(${number(cone[0])}, ${number(cone[1])}, dot(normalize(${way}), ${vec(from)}));`);
        lines.push(`reflectedLight.directDiffuse += ${vec(tone)} * ${much} * saturate(dot(normal, ${inView(way)})) ${share}`);
      }
    });
    return lines.join('\n');
  }

  const fill = (text, pieces) => text.replace(/^[ \t]*#include +<([\w./]+)>/gm, (_, name) => {
    if (pieces[name] != null) return pieces[name];
    if (!KNOWN.has(name)) throw Error(`#include <${name}> is not carried over`);
    return '';
  });

  const comments = /\/\*[\s\S]*?\*\/|\/\/[^\n]*/g;
  const tokens = text => text.match(/\d+\.\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?|\d+(?:[eE][+-]?\d+)?u?|[A-Za-z_]\w*|&&|\|\||\+\+|--|[-+*\/<>=!]=|<<|>>|\n|[^\s\w]/g) || [];

  /** Conditional compilation and plain macros are worked out first. */
  function settle(text, defines) {
    const known = new Map(Object.entries(defines).map(([name, value]) => [name, String(value)])), out = [], open = [];
    const put = (line, depth = 0) => {
      const next = line.replace(/\b[A-Za-z_]\w*\b/g, word => known.has(word) && !['', word].includes(known.get(word)) ? `${known.get(word)}` : word);
      return next === line || depth > 8 ? next : put(next, depth + 1);
    };
    const isTrue = rule => {
      const plain = put(rule.replace(/defined\s*\(?\s*(\w+)\s*\)?/g, (_, name) => +known.has(name))).replace(/\b[A-Za-z_]\w*\b/g, word => ['true', 'false'].includes(word) ? word : 0);
      if (!/^[\d\s().<>=!&|+*\/%-]*$/.test(plain.replace(/true|false/g, ''))) throw Error(`#if ${rule.trim()} cannot be decided`);
      return !!Function(`return (${plain})`)();
    };
    for (const line of text.replace(comments, ' ').replace(/\\\n/g, ' ').split('\n')) {
      const [, word, rule = ''] = line.match(/^\s*#\s*(ifdef|ifndef|if|elif|else|endif|define|undef|extension|pragma|version)\b(.*)/) || [];
      const isOn = open.every(each => each.on);
      if (/^if/.test(word || '')) {
        const on = isOn && (word === 'if' ? isTrue(rule) : known.has(rule.trim()) === (word === 'ifdef'));
        open.push({ on, done: on, dead: !isOn });
      } else if (word === 'elif' || word === 'else') {
        const last = open.at(-1);
        last.on = !last.dead && !last.done && (word === 'else' || isTrue(rule));
        last.done ||= last.on;
      } else if (word === 'endif') open.pop();
      else if (word === 'define' && isOn) {
        const [, name, takes, value] = rule.match(/^\s*(\w+)(\(.*?\))?\s*(.*)$/);
        if (takes) throw Error(`#define ${name}(…) is not carried over; write a function`);
        known.set(name, value.trim());
      } else if (word === 'undef' && isOn) known.delete(rule.trim());
      else if (!word && isOn) out.push(put(line));
    }
    return out.join('\n');
  }

  /** Into the outermost declarations and functions. */
  function split(text) {
    const found = { uniforms: [], varyings: [], attributes: [], consts: [], functions: [] };
    let now = [], depth = 0;
    const finish = () => {
      const words = now.filter(word => word !== '\n' && !/^(highp|mediump|lowp|flat|smooth)$/.test(word));
      now = [];
      if (!words.length || words[0] === 'precision' || words[0] === ';') return;
      const list = { uniform: 'uniforms', varying: 'varyings', attribute: 'attributes', const: 'consts' }[words[0]];
      if (words[0] === 'struct') throw Error('a struct of its own is not carried over');
      if (words.at(-1) === '}') {
        const open = words.indexOf('('), body = words.indexOf('{');
        found.functions.push({ type: words[0], name: words[1], takes: words.slice(open + 1, body - 1), body: words.slice(body + 1, -1) });
      } else if (list === 'consts') {
        if (words.includes('[')) throw Error(`the array ${words[2]} is not carried over`);
        if (/^[A-Za-z_]/.test(words[2])) found.consts.push(words.slice(1, -1)); // Otherwise a macro of the page has the same name
      }
      else if (list) {
        const type = words[1];
        words.slice(2, -1).join(' ').split(',').forEach(name => {
          if (/\[/.test(name)) throw Error(`the array ${name.trim()} is not carried over`);
          found[list].push({ type, name: name.trim() });
        });
      } else if (words[2] === '(' && words.at(-1) === ';') return; // A function announced before it is written
      else throw Error('not understood: ' + words.slice(0, 12).join(' '));
    };
    for (const word of tokens(text)) {
      now.push(word);
      if (word === '{') depth++;
      if (word === '}' && --depth === 0) (now[0] === 'struct' || now.find(each => each !== '\n') === 'struct') || finish();
      else if (word === ';' && depth === 0) finish();
    }
    return found;
  }

  /** Pairs the brackets: '(' becomes { args }, '[' becomes { index }. */
  function nest(words) {
    let at = 0;
    const read = until => {
      const out = [];
      while (at < words.length) {
        const word = words[at++];
        if (word === until) return out;
        if (word === '(') {
          const args = [[]];
          for (const each of read(')')) each === ',' ? args.push([]) : args.at(-1).push(each);
          out.push({ args: args.length === 1 && !args[0].length ? [] : args });
        } else if (word === '[') out.push({ index: read(']') });
        else if (word !== '\n') out.push(word);
      }
      if (until) throw Error('a bracket is not closed');
      return out;
    };
    return read(null);
  }

  class Writer {
    constructor(samplers, matrices) {
      [this.samplers, this.matrices, this.functions, this.made, this.out] = [samplers, new Set(matrices), new Map(), new Set(), []];
    }

    name(word) { return NAMES[word] || (TAKEN.has(word) || word.startsWith('_') ? 'g_' + word : word); }

    /** Words into code. Matrices of the page are stored by column, here by row, so both sides of their product change places. */
    write(list, passed) {
      const out = [];
      for (let at = 0; at < list.length;) {
        let value = this.operand(list, at, passed);
        if (!value) {
          const word = list[at++];
          out.push({ text: word.args ? `(${word.args.map(each => this.write(each, passed).text).join(', ')})` : word.index ? `[${this.write(word.index, passed).text}]` : word });
          continue;
        }
        at = value.next;
        while (list[at] === '*' || list[at] === '/') {
          const right = this.operand(list, at + 1, passed);
          if (!right) break;
          value = list[at] === '*' && (value.isMatrix || right.isMatrix)
            ? value.isMatrix && right.isNumber || right.isMatrix && value.isNumber ? { text: `(${value.text} * ${right.text})`, isMatrix: true }
              : { text: `mul(${right.text}, ${value.text})`, isMatrix: value.isMatrix && right.isMatrix }
            : { text: `${value.text} ${list[at]} ${right.text}`, isMatrix: value.isMatrix };
          at = right.next;
        }
        if (list[at] === '*=' && value.isMatrix) throw Error('a matrix changed with *= is not carried over');
        out.push(value);
      }
      return { text: out.map(each => each.text).join(' ').replace(/ ([;,.)\]])/g, '$1').replace(/;\s*/g, ';\n'), isMatrix: out.length === 1 && !!out[0].isMatrix };
    }

    /** One value from `at` on: a name, a number, a bracket or a call, with the .xyz and [i] behind it. */
    operand(list, at, passed) {
      let word = list[at], text, isMatrix = false, isNumber = false, sign = '';
      const before = list[at - 1];
      if (/^[-+!]$/.test(word) && (at === 0 || typeof before === 'string' && (/^([-+*\/=<>?:,;{}&|!]|[-+*\/<>=!]=|&&|\|\|)$/.test(before) || before === 'return'))) {
        sign = word;
        word = list[++at];
      }
      if (word == null) return null;
      if (word.args) {
        if (['if', 'for', 'while'].includes(before) && !sign) return null;
        const inside = word.args.map(each => this.write(each, passed));
        [text, isMatrix] = [`(${inside.map(each => each.text).join(', ')})`, inside.length === 1 && inside[0].isMatrix];
        at++;
      } else if (typeof word === 'string' && /^\.?\d/.test(word)) {
        [text, isNumber] = [word, true];
        at++;
      } else if (typeof word === 'string' && /^[A-Za-z_]/.test(word) && (!KEYWORDS.has(word) || word === 'true' || word === 'false')) {
        const next = list[at + 1];
        if (next?.args) {
          [text, isMatrix] = this.call(word, next.args, passed);
          at += 2;
        } else {
          [text, isMatrix] = [TYPES[word] || this.name(word), this.matrices.has(word)];
          at++;
          if (/^mat[234]$/.test(word) && typeof list[at] === 'string') this.matrices.add(list[at]);
        }
      } else return null;
      for (;;) {
        if (list[at] === '.' && typeof list[at + 1] === 'string') [text, isMatrix, at] = [`${text}.${list[at + 1]}`, false, at + 2];
        else if (list[at]?.index) [text, isMatrix, at] = [`${text}[${this.write(list[at].index, passed).text}]`, false, at + 1];
        else if (list[at] === '++' || list[at] === '--') text += list[at++];
        else break;
      }
      return { text: sign + text, isMatrix, isNumber, next: at };
    }

    call(word, args, passed) {
      const texts = args.map(each => this.write(each, passed).text);
      if (/^mat[234]$/.test(word)) return [texts.length === 1 ? `pageMat${word[3]}(${texts[0]})` : `${TYPES[word]}(${texts.join(', ')})`, true];
      if (TYPES[word]) return [texts.length === 1 ? `((${TYPES[word]})(${texts[0]}))` : `${TYPES[word]}(${texts.join(', ')})`, false];
      if (/^texture(2D)?(Lod|LodEXT)?$/.test(word)) {
        const name = passed.get(args[0][0]) || args[0][0], how = /Lod/.test(word) ? 'Lod' : texts.length > 2 ? 'Bias' : '';
        if (args[0].length !== 1 || !this.samplers.has(name)) throw Error(`the texture ${texts[0]} is not found`);
        return [`page${how}_${name}(${texts.slice(1).join(', ')})`, false];
      }
      if (word === 'atan' && texts.length === 2) return [`atan2(${texts.join(', ')})`, false];
      if (word === 'ReflectedLight') return ['(PageLight)0', false];
      if (word === 'not') return [`(!(${texts[0]}))`, false];
      const compare = { lessThan: '<', greaterThan: '>', lessThanEqual: '<=', greaterThanEqual: '>=', equal: '==', notEqual: '!=' }[word];
      if (compare) return [`((${texts[0]}) ${compare} (${texts[1]}))`, false];
      if (this.functions.has(word)) return [this.special(word, args, texts, passed), /^mat/.test(this.functions.get(word)[0].type)];
      if (['pageTurn'].includes(word)) return [`${word}(${texts.join(', ')})`, false];
      if (!SAME.has(word) && !NAMES[word]) throw Error(`the function ${word} is not known`);
      return [`${NAMES[word] || word}(${texts.join(', ')})`, word === 'transpose'];
    }

    /** A function of the page. One that takes a texture is written once for each texture it gets. */
    special(word, args, texts, passed) {
      const same = this.functions.get(word).filter(each => each.args.length === args.length), using = new Map(), kept = [];
      if (!same.length) throw Error(`the function ${word} is called with another number of values`);
      same[0].args.forEach(({ type, name }, at) => {
        if (type === 'sampler2D') using.set(name, passed.get(args[at][0]) || args[at][0]);
        else kept.push(texts[at]);
      });
      const name = ['p', word, ...using.values()].join('_');
      same.forEach((each, at) => this.make(each, name, using, `${name}/${args.length}/${at}`));
      return `${name}(${kept.join(', ')})`;
    }

    make(from, name, using, key) {
      if (this.made.has(key)) return;
      this.made.add(key);
      const takes = from.args.filter(each => each.type !== 'sampler2D').map(each => {
        if (!TYPES[each.type]) throw Error(`${each.type} ${each.name} is not carried over`);
        return `${each.how ? each.how + ' ' : ''}${TYPES[each.type]} ${this.name(each.name)}`;
      });
      from.args.forEach(each => /^mat/.test(each.type) && this.matrices.add(each.name));
      const { text } = this.write(nest(from.body), using);
      this.out.push(`${TYPES[from.type]} ${name}(${takes.join(', ')})\n{\n${text}\n}`);
    }

    learn(functions) {
      this.functions = new Map();
      for (const each of functions) {
        each.args = each.takes.join(' ').split(',').map(part => part.trim()).filter(Boolean).map(part => {
          const words = part.split(' ').filter(word => word !== 'const');
          return { how: ['in', 'out', 'inout'].includes(words[0]) ? words.shift() : '', type: words[0], name: words[1] };
        }).filter(each => each.type !== 'void');
        if (!this.functions.has(each.name)) this.functions.set(each.name, []);
        this.functions.get(each.name).push(each);
      }
    }
  }

  /**
   * ink: a material as reader.js describes it. own: what the page gives each uniform, one of
   *   { set: numbers }, { texture: number }, { time: rate, start: value }, { eye: true }.
   * textures: [{ isColor }]. has: { attribute: numbers per point } of the meshes. lamps: the lights. shaded: { box } of the shade picture, or null.
   * Returns { text, needs, values, textures }: the shader without its name, the attributes it reads besides position, and what its material sets.
   */
  function shader(ink, own, { textures, has, lamps, shaded }) {
    const pieces = chunks(ink, lamps, shaded), defines = { ...ink.defines };
    if (ink.map) defines.USE_MAP = '';
    if (ink.tint) defines[ink.tint === 4 ? 'USE_COLOR_ALPHA' : 'USE_COLOR'] = '';
    if (ink.isInstanced) defines.USE_INSTANCING = '';
    if (ink.instanceColor) defines.USE_INSTANCING_COLOR = '';
    if (ink.fog) defines.USE_FOG = '';
    if (ink.fog === 'thick') defines.FOG_EXP2 = '';
    if (ink.isFlat) defines.FLAT_SHADED = '';
    if (ink.cutoff > 0) defines.USE_ALPHATEST = '';
    if (ink.side === 2) defines.DOUBLE_SIDED = '';
    if (!ink.isClear) defines.OPAQUE = '';
    const vertex = split(settle(fill(ink.vertex, pieces), defines)), fragment = split(settle(fill(ink.fragment, pieces), defines));
    const uniforms = new Map([...vertex.uniforms, ...fragment.uniforms].map(each => [each.name, each.type]));
    if (shaded && ink.kind === 'lambert') uniforms.set('pageShade', 'sampler2D');
    const varyings = new Map([...vertex.varyings, ...fragment.varyings].map(each => [each.name, each.type]));
    const said = new Set([...vertex.functions, ...fragment.functions].flatMap(each => [...each.body, ...each.takes])), inVertex = new Set(vertex.functions.flatMap(each => each.body));
    const attributes = new Map([['position', 'vec3'], ...vertex.attributes.map(each => [each.name, each.type]),
      ...Object.entries({ ...PREFIX, color: ink.tint === 4 ? 'vec4' : 'vec3', instanceColor: 'vec3' }).filter(([word]) => inVertex.has(word))]);
    attributes.delete('instanceMatrix');

    const lines = [], ready = [], values = {}, used = {}, samplers = new Set(), names = [];
    for (const [word, type] of uniforms) {
      if (!said.has(word) || MATRICES.includes(word) || ['cameraPosition', 'isOrthographic'].includes(word)) continue;
      const mine = word === 'pageShade' ? { shade: true } : own[word];
      if (!mine) throw Error(`the page gives no value for the uniform ${word}, or one of a kind that is not carried over`);
      if (type === 'sampler2D') {
        if (mine.texture == null && !mine.shade) throw Error(`the uniform ${word} is no texture on the page`);
        samplers.add(word);
        const look = !mine.shade && textures[mine.texture].isColor ? 'PageColor' : '';
        const at = `_Map_${word}`; // Not the bare name: some, like noise, are functions here
        used[word] = mine.shade ? 'shade' : mine.texture;
        names.push(`[NoScaleOffset] ${at} ("${word}", 2D) = "white" {}`);
        // A vertex cannot choose its mip level by itself and takes the largest.
        lines.push(`sampler2D ${at};`, '#ifdef SHADER_STAGE_VERTEX', `float4 page_${word}(float2 at) { return ${look}(tex2Dlod(${at}, float4(at, 0, 0))); }`,
          '#else', `float4 page_${word}(float2 at) { return ${look}(tex2D(${at}, at)); }`, '#endif',
          `float4 pageBias_${word}(float2 at, float more) { return ${look}(tex2Dbias(${at}, float4(at, 0, more))); }`,
          `float4 pageLod_${word}(float2 at, float which) { return ${look}(tex2Dlod(${at}, float4(at, 0, which))); }`);
        continue;
      }
      const size = SIZES[type], wide = TYPES[type], safe = NAMES[word] || (TAKEN.has(word) || word.startsWith('_') ? 'g_' + word : word), slot = `_Page_${word}`;
      if (!size) throw Error(`the uniform ${type} ${word} is not carried over`);
      if (mine.texture != null) throw Error(`the uniform ${word} is a texture on the page`);
      if (mine.eye) (lines.push(`static ${wide} ${safe};`), ready.push(`${safe} = pageEye;`));
      else if (size > 4 || type === 'mat2') lines.push(`static const ${wide} ${safe} = ${wide}(${mine.set.map(number).join(', ')});`);
      else {
        // Numbers of the page become values of the Unity material: they can be changed there, and materials that differ only in them share a shader.
        const start = mine.set || [mine.start];
        if (start.length !== size) throw Error(`the uniform ${word} has ${start.length} numbers instead of ${size}`);
        values[slot] = [...start, 0, 0, 0].slice(0, 4);
        names.push(`${slot} ("${word}", Vector) = (0, 0, 0, 0)`);
        lines.push(`float4 ${slot};`, `static ${wide} ${safe};`);
        ready.push(`${safe} = ${slot}.${SWIZZLE[size]}${mine.time != null ? ` + pageTime * ${number(mine.time)}` : ''};`);
      }
    }

    const writer = new Writer(samplers, [...MATRICES, ...[...uniforms, ...varyings].filter(([, type]) => /^mat/.test(type)).map(([word]) => word)]);
    const known = new Map();
    for (const words of [...vertex.consts, ...fragment.consts]) { // Both stages of the page have a common part, here it is one file
      if (!said.has(words[1])) continue;
      if (known.has(words[1]) && known.get(words[1]) !== words.join(' ')) throw Error(`the constant ${words[1]} differs between the vertex and the fragment code`);
      known.set(words[1], words.join(' '));
    }
    const consts = [...known.values()].map(words => `static const ${writer.write(nest(words.split(' ')), new Map()).text};`);
    for (const [part, title] of [[vertex, 'PageVertex'], [fragment, 'PageFragment']]) {
      writer.learn(part.functions);
      const main = writer.functions.get('main')?.[0];
      if (!main) throw Error('a stage has no main()');
      writer.make(main, title, new Map(), title);
    }

    const passed = [...varyings].filter(([word]) => fragment.functions.some(part => part.body.includes(word))), places = { more: 0 }, reads = [], needs = [];
    if (passed.some(([, type]) => /^(mat|u?int|bool)/.test(type))) throw Error('a varying that is no float or vector is not carried over');
    if (passed.length > 14) throw Error(`${passed.length} varyings are too many`);
    for (const [word, type] of attributes) {
      if (word === 'position' || !inVertex.has(word)) continue;
      const size = SIZES[type];
      if (!has[word]) { // Like on the page, data that a mesh does not have counts as 0
        needs.push(word);
        continue;
      }
      if (size > 4) throw Error(`the attribute ${type} ${word} is not carried over`);
      needs.push(word);
      if (word === 'normal') reads.push('normal = pageIn.normal.xyz * float3(1, 1, -1);');
      else if (word === 'uv') reads.push('uv = pageIn.uv.xy;');
      else {
        const at = places.more++;
        places[word] = at;
        const wide = Math.min(size, has[word]);
        reads.push(`${writer.name(word)}${wide < size ? '.' + SWIZZLE[wide] : ''} = pageIn.more${at}.${SWIZZLE[wide]};`);
      }
    }
    if (ink.isPlaced) places.instanceMatrix = [places.more++, places.more++, places.more++]; // Many merged into one mesh: each point carries the place of its piece
    if (places.more > 7) throw Error('its meshes have more data for each point than Unity takes');
    const extras = Array.from({ length: places.more }, (_, at) => `float4 more${at} : TEXCOORD${at + 1};`).join(' '), indent = (text, deep) => text.split('\n').map(line => line.trim())
      .filter(Boolean).join('\n' + ' '.repeat(deep));
    delete places.more;
    const text = `// Written by grea asset web-scene-read from a material of the web page. Importing the page again replaces it.
Shader "@NAME@"
{
    Properties
    {
        ${[...names, '_PageCull ("Cull", Float) = 2', '_PageWrites ("Writes depth", Float) = 1', '_PageTests ("Depth test", Float) = 4',
    '_PageFrom ("Blend source", Float) = 1', '_PageOnto ("Blend target", Float) = 0'].join('\n        ')}
    }
    SubShader
    {
        Tags { "RenderType" = "${ink.isClear ? 'Transparent' : 'Opaque'}" }
        Pass
        {
            Cull [_PageCull]
            ZWrite [_PageWrites]
            ZTest [_PageTests]
            Blend [_PageFrom] [_PageOnto]
            ${ink.offset ? `Offset ${ink.offset.join(', ')}` : ''}
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 3.5
            #pragma multi_compile_instancing
            #include "GreaWebScene.cginc"
            ${lines.join('\n            ')}
            ${[...varyings].map(([word, type]) => `static ${TYPES[type]} ${writer.name(word)};`).join('\n            ')}
            ${[...attributes].map(([word, type]) => `static ${TYPES[type]} ${writer.name(word)};`).join('\n            ')}
            ${consts.join('\n            ')}
            ${indent(writer.out.join('\n'), 12)}
            struct Input { float4 vertex : POSITION; float3 normal : NORMAL; float2 uv : TEXCOORD0; ${extras} UNITY_VERTEX_INPUT_INSTANCE_ID };
            struct Varyings { float4 place : SV_POSITION; float3 world : TEXCOORD0; ${passed.map(([word, type], at) => `${TYPES[type]} v${at} : TEXCOORD${at + 1};`).join(' ')} UNITY_VERTEX_INPUT_INSTANCE_ID };
            void Ready() { ${ready.join(' ')} }

            Varyings vert(Input pageIn)
            {
                Varyings pageOut = (Varyings)0;
                UNITY_SETUP_INSTANCE_ID(pageIn);
                UNITY_TRANSFER_INSTANCE_ID(pageIn, pageOut);
                PageBegin();
                ${ink.isPlaced ? `instanceMatrix = PagePlace(${places.instanceMatrix.map(at => 'pageIn.more' + at).join(', ')});` : ''}
                Ready();
                position = pageIn.vertex.xyz * float3(1, 1, -1);
                pageSpot = mul(mul(float4(position, 1), instanceMatrix), modelMatrix).xyz;
                ${reads.join('\n                ')}
                PageVertex();
                pageOut.place = gl_Position;
                pageOut.world = pageSpot;
                ${passed.map(([word], at) => `pageOut.v${at} = ${writer.name(word)};`).join('\n                ')}
                return pageOut;
            }

            float4 frag(Varyings pageIn, fixed facing : VFACE) : SV_Target
            {
                UNITY_SETUP_INSTANCE_ID(pageIn);
                PageBegin();
                PageLook(pageIn.world, pageIn.place, facing);
                Ready();
                ${passed.map(([word], at) => `${writer.name(word)} = pageIn.v${at};`).join('\n                ')}
                PageFragment();
                return PageOut(gl_FragColor);
            }
            ENDCG
        }
    }
}
`.replace(/\n[ ]*(?=\n)/g, '');
    return { text, needs, values, textures: used, places };
  }

  if (typeof module !== 'undefined') module.exports = { shader };
  else window.greaShader = shader;
})();
