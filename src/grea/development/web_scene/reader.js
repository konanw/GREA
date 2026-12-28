// Runs in the page after it has set window.greaScene = { THREE, scene, camera, renderer, step(seconds)?, views? }.
// Reads what the page draws and hands it to the local server that serves the page. It knows no particular scene.
// Coordinates stay those of the page; the Unity side turns them around.
window.greaReader = (() => {
  'use strict';
  const page = window.greaScene, { THREE, scene, camera, renderer } = page, SAME = 1e-5;
  const KINDS = { MeshBasicMaterial: 'basic', MeshLambertMaterial: 'lambert', ShaderMaterial: 'own', MeshStandardMaterial: 'standard', MeshPhysicalMaterial: 'standard' };
  const EXTRA = ['alphaMap', 'aoMap', 'lightMap', 'emissiveMap', 'normalMap', 'bumpMap', 'envMap', 'specularMap', 'displacementMap', 'roughnessMap', 'metalnessMap'];
  const FEW = 64, KINDS_OF_COLOR = 8, POINTS = 60000, BLOCKS = 6;   // Up to FEW pieces of an InstancedMesh stay single objects; more are merged into blocks
  const SHADE = 2048, SHADOW = 8192, UPWARD = .75;
  const problems = new Map(), notes = new Map(), inks = new Map(), live = [], pictures = new Map(), textures = [], shapes = new Map(), nodes = [], materials = [];
  const say = (list, code, what) => {
    const row = list.get(code) || { code, count: 0, names: [] };
    row.count++;
    if (row.names.length < 20 && !row.names.includes(what)) row.names.push(what);
    list.set(code, row);
  };
  const problem = (code, what) => say(problems, code, what), note = (code, what) => say(notes, code, what);
  const called = node => node.name || (node.parent?.name ? `${node.type} in ${node.parent.name}` : node.type);
  const isShown = node => node.visible && (!node.parent || isShown(node.parent));
  const alike = (a, b) => a.length === b.length && a.every((value, at) => Math.abs(value - b[at]) <= SAME * Math.max(1, Math.abs(value)));

  const send = async (name, values) => {
    const reply = await fetch(`${window.greaInbox}/${encodeURIComponent(name)}`, { method: 'POST', body: values });
    if (!reply.ok) throw Error(`${name} was not taken: ${reply.status}`);
  };

  // ---------- textures ----------

  function textureOf(texture, what) {
    if (pictures.has(texture)) return pictures.get(texture);
    const { image } = texture, id = textures.length;
    if (!texture.isTexture || texture.isCubeTexture || texture.isData3DTexture || texture.isDataArrayTexture || texture.isVideoTexture || texture.isRenderTargetTexture) {
      problem('TEXTURE_KIND', what);
      return -1;
    }
    if (!image?.width) { problem('TEXTURE_NOT_LOADED', what); return -1; }
    if (texture.type !== THREE.UnsignedByteType && !texture.isCompressedTexture) problem('TEXTURE_NOT_8_BIT', what);
    pictures.set(texture, id);
    textures.push({ id, name: texture.name || '', width: image.width, height: image.height, isColor: texture.colorSpace === THREE.SRGBColorSpace,
      repeats: texture.wrapS !== THREE.ClampToEdgeWrapping || texture.wrapT !== THREE.ClampToEdgeWrapping, hasMips: texture.generateMipmaps || texture.mipmaps?.length > 1,
      isSharp: texture.magFilter === THREE.NearestFilter, aniso: texture.anisotropy, source: texture });
    return id;
  }

  /** The pixels as the graphics card has them, from the lowest row up, whatever kind of image the page loaded. */
  async function pixels({ id, source, width, height }) {
    const plain = source.clone(), target = new THREE.WebGLRenderTarget(width, height, { depthBuffer: false }), was = renderer.getRenderTarget();
    Object.assign(plain, { colorSpace: THREE.NoColorSpace, generateMipmaps: false, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter,
      wrapS: THREE.ClampToEdgeWrapping, wrapT: THREE.ClampToEdgeWrapping, needsUpdate: true });
    const flat = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({ uniforms: { from: { value: plain } }, depthTest: false, depthWrite: false, blending: THREE.NoBlending,
      vertexShader: 'varying vec2 at; void main() { at = uv; gl_Position = vec4(position.xy, 0., 1.); }', fragmentShader: 'varying vec2 at; uniform sampler2D from; void main() { gl_FragColor = texture2D(from, at); }' }));
    flat.frustumCulled = false;
    renderer.setRenderTarget(target);
    renderer.render(flat, new THREE.Camera());
    const values = new Uint8Array(width * height * 4);
    renderer.readRenderTargetPixels(target, 0, 0, width, height, values);
    renderer.setRenderTarget(was);
    [target, plain, flat.material, flat.geometry].forEach(each => each.dispose());
    await send(`texture-${id}`, values);
  }

  // ---------- materials ----------

  /** Numbers, vectors, colors and matrices become a list of numbers, a texture its number. Anything else is null. */
  function flat(value, what) {
    if (value == null) return null;
    if (typeof value === 'number' || typeof value === 'boolean') return [+value];
    if (value.isTexture) return { texture: textureOf(value, what) };
    if (value.isColor) return [value.r, value.g, value.b];
    if (value.isMatrix2 || value.isMatrix3 || value.isMatrix4) return [...value.elements];
    if (value.toArray) return value.toArray();
    return null;
  }

  const channels = geometry => geometry.attributes.color?.itemSize || 0;

  /** One material in one use: the same material on an InstancedMesh or on a floor that takes the shade needs other code. */
  function inkOf(material, use) {
    const key = [material.uuid, ...Object.values(use)].join('|');
    if (inks.has(key)) return inks.get(key);
    const kind = KINDS[material.type], what = material.name || material.type, id = materials.length;
    inks.set(key, id);
    if (!kind) (problem('MATERIAL_KIND', material.type), materials.push({ id, kind: 'none', name: what }));
    if (!kind) return id;
    const isOwn = kind === 'own', isChanged = !isOwn && material.onBeforeCompile && material.onBeforeCompile !== THREE.Material.prototype.onBeforeCompile;
    const row = { id, kind, name: what, map: material.map ? textureOf(material.map, what) : -1, tint: material.vertexColors ? use.tint : 0, cutoff: material.alphaTest, side: material.side,
      isClear: material.transparent, blend: material.blending, writes: material.depthWrite, tests: material.depthTest, testKind: material.depthFunc,
      offset: material.polygonOffset ? [material.polygonOffsetFactor, material.polygonOffsetUnits] : null, isFlat: !!material.flatShading, isInstanced: use.isPlaced || use.isInstance,
      isPlaced: use.isPlaced, instanceColor: use.isTinted, takesShade: use.takesShade, fog: scene.fog && material.fog ? scene.fog.isFogExp2 ? 'thick' : 'even' : '', defines: { ...material.defines } };
    materials.push(row);
    if (![THREE.NoBlending, THREE.NormalBlending, THREE.AdditiveBlending, THREE.MultiplyBlending].includes(material.blending) || material.premultipliedAlpha) problem('BLENDING', what);
    if (material.wireframe) problem('WIREFRAME', what);
    if (material.clippingPlanes?.length || renderer.clippingPlanes?.length) problem('CLIPPING_PLANES', what);
    for (const name of EXTRA) if (material[name]) kind === 'standard' && ['normalMap', 'emissiveMap', 'roughnessMap', 'metalnessMap'].includes(name)
      ? row[name] = textureOf(material[name], `${what}.${name}`) : kind === 'standard' ? note('MAP_LEFT_OUT', `${what}.${name}`) : problem('MAP_NOT_CARRIED', `${what}.${name}`);
    if (kind === 'standard') {
      if (isChanged) problem('STANDARD_WITH_OWN_CODE', what);
      if (row.tint || row.instanceColor) note('VERTEX_COLOR_LEFT_OUT', what);
      Object.assign(row, { color: material.color.toArray(), opacity: material.opacity, roughness: material.roughness, metalness: material.metalness,
        emissive: material.emissive.clone().multiplyScalar(material.emissiveIntensity).toArray(), bump: material.normalScale?.toArray() || [1, 1],
        repeat: material.map ? [...material.map.repeat.toArray(), ...material.map.offset.toArray()] : [1, 1, 0, 0] });
      return id;
    }
    const base = isOwn ? material : THREE.ShaderLib[kind], code = { uniforms: { ...material.uniforms }, vertexShader: base.vertexShader, fragmentShader: base.fragmentShader };
    if (isOwn && (material.isRawShaderMaterial || material.glslVersion)) problem('RAW_SHADER', what);
    if (material.onBeforeCompile) try { material.onBeforeCompile(code, renderer); } catch (error) { problem('ON_BEFORE_COMPILE', `${what}: ${error.message}`); }
    row.isStock = !isOwn && code.vertexShader === base.vertexShader;
    Object.assign(row, { vertex: code.vertexShader, fragment: code.fragmentShader });
    live.push({ id, material, uniforms: code.uniforms, isOwn, fogIsLast: /fog_fragment/.test(code.fragmentShader.split('<colorspace_fragment>')[1] || '') });
    return id;
  }

  /** What every uniform is at this moment. */
  const values = () => live.map(({ id, material, uniforms, isOwn, fogIsLast }) => {
    const own = Object.fromEntries(Object.entries(uniforms).map(([name, slot]) => [name, flat(slot?.value, `${material.name || material.type}.${name}`)]));
    if (!isOwn) Object.assign(own, { diffuse: material.color.toArray(), opacity: [material.opacity] });
    if (!isOwn && material.emissive) own.emissive = material.emissive.clone().multiplyScalar(material.emissiveIntensity).toArray();
    if (material.alphaTest > 0) own.alphaTest = [material.alphaTest];
    if (material.map && !isOwn) {
      if (material.map.channel) problem('SECOND_UV', material.name || material.type);
      if (material.map.matrixAutoUpdate) material.map.updateMatrix();
      Object.assign(own, { map: { texture: textureOf(material.map, 'map') }, mapTransform: [...material.map.matrix.elements] });
    }
    if (scene.fog) {
      const color = scene.fog.color.getRGB({}, fogIsLast ? THREE.SRGBColorSpace : THREE.LinearSRGBColorSpace);
      Object.assign(own, { fogColor: [color.r, color.g, color.b], ...scene.fog.isFogExp2 ? { fogDensity: [scene.fog.density] } : { fogNear: [scene.fog.near], fogFar: [scene.fog.far] } });
    }
    return { id, own };
  });

  // ---------- meshes ----------

  /** Average direction of the faces: a floor looks up. */
  function isFloor(node) {
    const { normal } = node.geometry.attributes;
    if (!node.receiveShadow || !normal || node.isInstancedMesh) return false;
    const up = new THREE.Vector3(), turn = new THREE.Matrix3().getNormalMatrix(node.matrixWorld);
    let sum = 0;
    for (let at = 0; at < normal.count; at++) sum += up.fromBufferAttribute(normal, at).applyMatrix3(turn).normalize().y;
    return sum / normal.count > UPWARD;
  }

  /** The points and corners of a geometry, or of one part of it that has its own material. */
  function shapeOf(node, part, isEndless) {
    const { geometry } = node, key = `${geometry.uuid}|${part ? `${part.start}-${part.count}` : ''}|${isEndless}`;
    if (shapes.has(key)) return shapes.get(key);
    const { attributes, index, drawRange } = geometry, count = attributes.position.count, row = { id: shapes.size, name: geometry.name || node.name || geometry.type, count, isEndless, parts: {} };
    shapes.set(key, row);
    for (const [name, from] of Object.entries(attributes)) {
      if (from.isInstancedBufferAttribute) continue;
      row.parts[name] = { size: from.itemSize, data: read(from) };
    }
    const all = index ? Uint32Array.from({ length: index.count }, (_, at) => index.getX(at)) : Uint32Array.from({ length: count }, (_, at) => at);
    if (drawRange.start > 0 || drawRange.count < all.length) note('PART_OF_A_MESH', called(node));
    const start = Math.max(drawRange.start, part?.start || 0), end = Math.min(all.length, drawRange.start + drawRange.count, part ? part.start + part.count : Infinity);
    row.corners = all.slice(start, start + Math.max(0, Math.floor((end - start) / 3)) * 3);
    return row;
  }

  function read(from) {
    const { itemSize, count } = from, out = new Float32Array(count * itemSize);
    for (let at = 0; at < count; at++) for (let each = 0; each < itemSize; each++) out[at * itemSize + each] = from.getComponent(at, each);
    return out;
  }

  /** Where an object stands, when position, rotation and scale can say it. */
  function placeOf(matrix) {
    const p = new THREE.Vector3(), q = new THREE.Quaternion(), s = new THREE.Vector3();
    matrix.decompose(p, q, s);
    const again = new THREE.Matrix4().compose(p, q, s).elements, size = Math.max(...matrix.elements.slice(0, 11).map(Math.abs), 1e-6);
    return again.every((value, at) => Math.abs(value - matrix.elements[at]) < 1e-3 * (at > 11 ? 1 : size)) ? { p: p.toArray(), q: q.toArray(), s: s.toArray() } : null;
  }

  const put = (node, shape, ink, matrix, extra = {}) => {
    const place = placeOf(matrix);
    if (!place) { problem('SHEARED', called(node)); return; }
    nodes.push({ name: node.name || shape.name, shape: shape.id, ink, order: node.renderOrder, casts: node.castShadow, receives: node.receiveShadow, ...place, ...extra });
  };

  function take(node) {
    const { geometry, material } = node, isInstanced = node.isInstancedMesh;
    if (!geometry.attributes.position) return;
    if (Object.keys(geometry.morphAttributes || {}).length) note('MORPHS_LEFT_OUT', called(node));
    if (Object.values(geometry.attributes).some(from => from.isInstancedBufferAttribute) && !isInstanced) { problem('INSTANCED_GEOMETRY', called(node)); return; }
    const list = Array.isArray(material) ? geometry.groups.map(part => [material[part.materialIndex], part]) : [[material, null]], takesShade = isFloor(node);
    for (const [one, part] of list) {
      if (!one || one.visible === false) continue;
      if (isInstanced) pieces(node, one, part);
      else {
        const isEndless = !node.frustumCulled, shape = shapeOf(node, part, isEndless);
        if (shape.corners.length) put(node, shape, inkOf(one, { tint: channels(geometry), isPlaced: false, isInstance: false, isTinted: false, takesShade }), node.matrixWorld);
      }
    }
  }

  /** An InstancedMesh: a few pieces stay objects that can be moved in Unity, many are merged into blocks. */
  function pieces(node, material, part) {
    const { geometry, count, instanceColor } = node, of = at => new THREE.Matrix4().multiplyMatrices(node.matrixWorld, one(node, at)), tint = channels(geometry);
    const own = Object.entries(geometry.attributes).filter(([, from]) => from.isInstancedBufferAttribute), colors = new Set();
    if (instanceColor) for (let at = 0; at < count && colors.size <= KINDS_OF_COLOR; at++) colors.add([0, 1, 2].map(each => instanceColor.getComponent(at, each)).join());
    if (count <= FEW && !own.length && !instanceColor) {
      const shape = shapeOf(node, part, !node.frustumCulled), ink = inkOf(material, { tint, isPlaced: false, isInstance: true, isTinted: false, takesShade: false });
      for (let at = 0; at < count; at++) put(node, shape, ink, of(at), { group: `${called(node)} ${node.id}` });
      return;
    }
    const isStandard = KINDS[material.type] === 'standard', ink = inkOf(material, { tint, isPlaced: !isStandard, isInstance: false, isTinted: !!instanceColor, takesShade: false });
    const base = shapeOf(node, part, false), inverse = new THREE.Matrix4(), box = new THREE.Box3().setFromObject(node), size = box.getSize(new THREE.Vector3()), blocks = new Map(), at = new THREE.Vector3();
    base.isSource = true;
    const cell = Math.max(size.x, size.z) / BLOCKS || 1, most = Math.max(1, Math.floor(POINTS / base.count));
    for (let which = 0; which < count; which++) {
      at.setFromMatrixPosition(of(which));
      const key = `${Math.floor((at.x - box.min.x) / cell)},${Math.floor((at.z - box.min.z) / cell)}`;
      if (!blocks.has(key)) blocks.set(key, [[]]);
      if (blocks.get(key).at(-1).length >= most) blocks.get(key).push([]);
      blocks.get(key).at(-1).push(which);
    }
    for (const list of [...blocks.values()].flat()) {
      const total = list.length * base.count, row = { id: shapes.size, name: `${node.name || base.name} block`, count: total, isEndless: !node.frustumCulled, parts: {}, places: isStandard ? null : new Float32Array(total * 12) };
      shapes.set(`${node.uuid}|${part?.start}|${shapes.size}`, row);
      const lay = (name, itemSize, fill) => { const data = new Float32Array(total * itemSize); list.forEach((which, turn) => fill(data.subarray(turn * base.count * itemSize, (turn + 1) * base.count * itemSize), which)); row.parts[name] = { size: itemSize, data }; };
      for (const [name, { size, data }] of Object.entries(base.parts)) lay(name, size, (out, which) => {
        out.set(data);
        if (!isStandard || !['position', 'normal'].includes(name)) return;
        const v = new THREE.Vector3(), matrix = of(which), turn = new THREE.Matrix3().getNormalMatrix(matrix); // The material of Unity knows no place for each point
        for (let each = 0; each < out.length; each += 3) (name === 'position' ? v.fromArray(out, each).applyMatrix4(matrix) : v.fromArray(out, each).applyMatrix3(turn).normalize()).toArray(out, each);
      });
      for (const [name, from] of own) lay(name, from.itemSize, (out, which) => { for (let each = 0; each < out.length; each++) out[each] = from.getComponent(Math.floor(which / from.meshPerAttribute), each % from.itemSize); });
      if (instanceColor) lay('instanceColor', 3, (out, which) => { for (let each = 0; each < out.length; each++) out[each] = instanceColor.getComponent(which, each % 3); });
      if (row.places) list.forEach((which, turn) => {
        const { elements: e } = one(node, which), rows = [e[0], e[4], e[8], e[12], e[1], e[5], e[9], e[13], e[2], e[6], e[10], e[14]];
        for (let each = 0; each < base.count; each++) row.places.set(rows, (turn * base.count + each) * 12);
      });
      row.corners = new Uint32Array(list.length * base.corners.length);
      list.forEach((which, turn) => {
        const isTurned = isStandard && of(which).determinant() < 0;
        for (let each = 0; each < base.corners.length; each++) {
          const from = isTurned && each % 3 ? each + (each % 3 === 1 ? 1 : -1) : each;
          row.corners[turn * base.corners.length + each] = base.corners[from] + turn * base.count;
        }
      });
      put(node, row, ink, isStandard ? inverse.identity() : node.matrixWorld);
    }
  }

  const one = (node, at) => { const matrix = new THREE.Matrix4(); node.getMatrixAt(at, matrix); return matrix; };

  // ---------- light, sky, camera ----------

  function lights() {
    const found = [], v = () => new THREE.Vector3(), sun = shadeLight();
    scene.traverse(node => {
      if (!node.isLight || !isShown(node) || node.intensity === 0) return;
      const tone = node.color.clone().multiplyScalar(node.intensity).toArray(), at = node.getWorldPosition(v()), row = { name: node.name || node.type, tone, casts: node.castShadow };
      const toward = () => at.clone().sub(node.target.getWorldPosition(v())).normalize().toArray();
      if (node.isAmbientLight) Object.assign(row, { kind: 'even' });
      else if (node.isHemisphereLight) Object.assign(row, { kind: 'sky', low: node.groundColor.clone().multiplyScalar(node.intensity).toArray(), from: at.normalize().toArray() });
      else if (node.isDirectionalLight) Object.assign(row, { kind: 'sun', from: toward(), isShaded: node === sun });
      else if (node.isSpotLight) Object.assign(row, { kind: 'spot', at: at.toArray(), from: toward(), reach: node.distance, fade: node.decay, angle: node.angle, cone: [Math.cos(node.angle), Math.cos(node.angle * (1 - node.penumbra)) + 1e-4] });
      else if (node.isPointLight) Object.assign(row, { kind: 'point', at: at.toArray(), reach: node.distance, fade: node.decay });
      else return note('LIGHT_LEFT_OUT', node.type);
      if (node.map) note('LIGHT_PICTURE_LEFT_OUT', row.name);
      found.push(row);
    });
    return found;
  }

  const shadeLight = () => {
    let found = null;
    if (renderer.shadowMap.enabled) scene.traverse(node => { if (!found && node.isDirectionalLight && node.castShadow && isShown(node)) found = node; });
    return found;
  };

  /** The shadow that the sun throws on the floors, as one picture taken from straight above. */
  async function shade() {
    const sun = shadeLight(), floors = [], box = new THREE.Box3();
    scene.traverse(node => { if (node.isMesh && isShown(node) && !Array.isArray(node.material) && KINDS[node.material.type] === 'lambert' && isFloor(node)) (floors.push(node), box.expandByObject(node)); });
    if (!sun || !floors.length) return null;
    const size = box.getSize(new THREE.Vector3()), middle = box.getCenter(new THREE.Vector3()), all = new THREE.Box3().setFromObject(scene), top = Math.max(all.max.y, box.max.y) + 1, depth = top - box.min.y + 1;
    const lens = new THREE.OrthographicCamera(-size.x / 2, size.x / 2, size.z / 2, -size.z / 2, 0, depth), paper = new THREE.ShadowMaterial({ opacity: 1 });
    const was = [], hidden = [], others = [], back = scene.background, { fog, overrideMaterial } = scene, eye = sun.shadow.camera;
    const kept = { left: eye.left, right: eye.right, top: eye.top, bottom: eye.bottom, near: eye.near, far: eye.far };
    const [stood, aimed, map] = [sun.position.clone(), sun.target.position.clone(), sun.shadow.mapSize.clone()];
    lens.position.set(middle.x, top, middle.z);
    lens.up.set(0, 0, -1);
    lens.lookAt(middle.x, box.min.y, middle.z);
    lens.layers.enableAll();
    scene.traverse(node => {
      if (node.isLight && node !== sun && node.castShadow) others.push(node);
      if (!node.isMesh && (node.isPoints || node.isLine || node.isSprite) && node.visible) hidden.push(node);
      if (node.isMesh) was.push([node, node.material]);
    });
    others.forEach(node => node.castShadow = false), hidden.forEach(node => node.visible = false);
    for (const [node, material] of was) node.material = floors.includes(node) ? paper : ghosts(material);
    const from = sun.getWorldPosition(new THREE.Vector3()).sub(sun.target.getWorldPosition(new THREE.Vector3())).normalize(), far = Math.hypot(size.x, size.z, depth) / 2 + 1;
    const local = (node, spot) => node.position.copy(node.parent ? node.parent.worldToLocal(spot.clone()) : spot);
    local(sun.target, middle), local(sun, middle.clone().addScaledVector(from, far * 2));
    Object.assign(eye, { left: -far, right: far, top: far, bottom: -far, near: .1, far: far * 4 }), eye.updateProjectionMatrix();
    const fresh = size => (sun.shadow.map?.dispose(), sun.shadow.map = null, sun.shadow.mapSize.copy(size), renderer.shadowMap.needsUpdate = true);
    const wide = Math.min(SHADOW, renderer.capabilities.maxTextureSize);
    fresh(new THREE.Vector2(wide, wide));
    Object.assign(scene, { background: new THREE.Color('#fff'), fog: null, overrideMaterial: null });
    scene.updateMatrixWorld(true);
    const target = new THREE.WebGLRenderTarget(SHADE, SHADE), values = new Uint8Array(SHADE * SHADE * 4);
    renderer.setRenderTarget(target), renderer.render(scene, lens);
    renderer.readRenderTargetPixels(target, 0, 0, SHADE, SHADE, values);
    renderer.setRenderTarget(null), target.dispose(), paper.dispose();
    for (const [node, material] of was) node.material = material;
    others.forEach(node => node.castShadow = true), hidden.forEach(node => node.visible = true);
    Object.assign(eye, kept), eye.updateProjectionMatrix();
    sun.position.copy(stood), sun.target.position.copy(aimed), fresh(map);
    Object.assign(scene, { background: back, fog, overrideMaterial });
    scene.updateMatrixWorld(true);
    await send('texture-shade', values);
    return { box: [box.min.x, -box.max.z, size.x, size.z], size: SHADE };
  }

  /** The same thing, unseen but still throwing its shadow. */
  function ghosts(material) {
    const make = from => { const made = new THREE.MeshBasicMaterial({ colorWrite: false, depthWrite: false, side: from.side, map: from.alphaTest > 0 ? from.map : null, alphaTest: from.alphaTest || 0 }); made.shadowSide = from.shadowSide; return made; };
    return Array.isArray(material) ? material.map(make) : make(material);
  }

  // ---------- views ----------

  function views() {
    const list = page.views?.length ? page.views : [{ name: 'camera' }], names = new Set();
    return list.map((view, at) => {
      let name = String(view.name || `view-${at + 1}`).replace(/[^\p{L}\p{N}_-]+/gu, '-').slice(0, 60) || `view-${at + 1}`;
      while (names.has(name)) name += '-' + (at + 1);
      names.add(name);
      return { ...view, name };
    });
  }

  function stand(view) {
    if (view.position) camera.position.fromArray(view.position);
    if (view.target) camera.lookAt(...view.target);
    if (view.fov && camera.isPerspectiveCamera) (camera.fov = view.fov, camera.updateProjectionMatrix());
    camera.updateMatrixWorld(true);
  }

  async function shoot(view, width, height) {
    stand(view);
    if (view.position && page.step) (page.step(0), stand(view)); // What follows the camera follows it now
    scene.updateMatrixWorld(true);
    renderer.setRenderTarget(null), renderer.render(scene, camera);
    const shot = new Uint8Array(width * height * 4), gl = renderer.getContext();
    gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, shot); // Before the browser takes the picture away
    await send(`view-${view.name}`, shot);
    const eye = camera.getWorldPosition(new THREE.Vector3()), q = camera.getWorldQuaternion(new THREE.Quaternion());
    return { name: view.name, p: eye.toArray(), q: q.toArray(), fov: camera.fov || 0, high: camera.isOrthographicCamera ? (camera.top - camera.bottom) / 2 / camera.zoom : 0, near: camera.near, far: camera.far };
  }

  // ---------- all of it ----------

  /** Uniforms that change by themselves: with the time, or because they hold the place of the camera. */
  function settle(first, samples) {
    return first.map(({ id, own }, at) => [id, Object.fromEntries(Object.entries(own).filter(([, value]) => value != null).map(([name, value]) => {
      const what = `${materials[id].name}.${name}`;
      if (value.texture != null) return [name, samples.every(({ own }) => own[at].own[name]?.texture === value.texture) ? value : (problem('TEXTURE_CHANGES', what), value)];
      const all = samples.map(({ own }) => own[at].own[name]);
      if (all.every(each => each && alike(value, each))) return [name, { set: value }];
      if (value.length === 3 && samples.every(({ eye }, k) => all[k] && alike(all[k], eye))) return [name, { eye: true }];
      const timed = samples.filter(({ passed }) => passed != null), rates = timed.slice(1).map(({ passed }, k) => (timed[k + 1].own[at].own[name][0] - timed[k].own[at].own[name][0]) / (passed - timed[k].passed));
      if (value.length === 1 && rates.every(rate => Math.abs(rate - rates[0]) < .02 * Math.max(Math.abs(rates[0]), .01)) && rates[0]) return [name, { time: +rates[0].toPrecision(4), start: value[0] }];
      problem('UNIFORM_CHANGES', what);
      return [name, { set: value }];
    }))]);
  }

  async function run({ width, height }) {
    if (!(+THREE.REVISION >= 152) || !renderer.isWebGLRenderer) throw Error('window.greaScene needs three.js 152 or later with a WebGLRenderer');
    window.requestAnimationFrame = () => 0; // The page stands still while it is read
    const aspect = camera.aspect, wasRatio = renderer.getPixelRatio(), wasSize = renderer.getSize(new THREE.Vector2());
    renderer.setPixelRatio(1), renderer.setSize(width, height, false);
    if (camera.isPerspectiveCamera) (camera.aspect = width / height, camera.updateProjectionMatrix());
    else { const half = (camera.top - camera.bottom) / 2, middle = (camera.left + camera.right) / 2; Object.assign(camera, { left: middle - half * width / height, right: middle + half * width / height }); camera.updateProjectionMatrix(); }
    if (renderer.toneMapping !== THREE.NoToneMapping) problem('TONE_MAPPING', 'renderer.toneMapping');
    if (scene.overrideMaterial) problem('OVERRIDE_MATERIAL', 'scene.overrideMaterial');
    if (page.composer) note('POST_PROCESSING_LEFT_OUT', 'composer');
    const all = views();
    stand(all[0]);
    scene.updateMatrixWorld(true);
    const isAlive = new Set();
    scene.traverse(node => { if (node.isSkinnedMesh) { let top = node; while (top.parent && top.parent !== scene) top = top.parent; isAlive.add(top); } });
    const kept = [];
    const walk = node => {
      if (!node.visible) return;
      if (node.isSkinnedMesh) return void note('SKINNED_LEFT_OUT', called(node));
      if (node.isBatchedMesh) return void problem('BATCHED_MESH', called(node));
      if (node.isMesh) (take(node), kept.push([node, node.matrixWorld.clone()]));
      else if (node.isPoints || node.isLine || node.isSprite) note(`${node.isPoints ? 'POINTS' : node.isLine ? 'LINES' : 'SPRITES'}_LEFT_OUT`, called(node));
      node.children.forEach(walk);
    };
    walk(scene);
    for (const node of isAlive) node.visible = false; // Not in the pictures either: Unity does not have them
    const eyeOf = () => camera.getWorldPosition(new THREE.Vector3()).toArray(), sample = passed => ({ passed, eye: eyeOf(), own: values() });
    const samples = [sample(0)];
    if (page.step) for (const [seconds, passed] of [[.5, .5], [.25, .75], [.5, 1.25]]) (page.step(seconds), stand(all[0]), samples.push(sample(passed)));
    scene.updateMatrixWorld(true);
    for (const [node, was] of kept) if (!alike(was.elements, node.matrixWorld.elements)) note('MOVES_ON_THE_PAGE', called(node));
    const shots = [];
    for (const view of all) {
      shots.push(await shoot(view, width, height));
      if (view.position && page.step) samples.push(sample(null));
    }
    const own = settle(samples.filter(each => each.passed != null).at(-1).own, samples), lamps = lights(), shaded = await shade();
    if (renderer.shadowMap.enabled && kept.some(([node]) => node.receiveShadow && !isFloor(node) && [node.material].flat().some(each => KINDS[each.type] === 'lambert'))) note('SHADOW_ONLY_ON_FLOORS', 'MeshLambertMaterial');
    const written = new Map(), used = new Set(nodes.map(node => node.shape));
    const byId = new Map(own), rows = [...shapes.values()].filter(row => used.has(row.id));
    for (const ink of materials) {
      if (ink.kind === 'none' || ink.kind === 'standard') continue;
      const mine = nodes.filter(node => node.ink === ink.id).map(node => rows.find(row => row.id === node.shape)), has = {};
      for (const row of mine) for (const [name, { size }] of Object.entries(row.parts)) has[name] = Math.max(has[name] || 0, size);
      try {
        const made = window.greaShader({ ...ink, map: ink.map >= 0 }, byId.get(ink.id), { textures, has, lamps, shaded: ink.takesShade && ink.kind === 'lambert' ? shaded : null });
        if (!written.has(made.text)) written.set(made.text, written.size);
        Object.assign(ink, { shader: written.get(made.text), values: made.values, textures: made.textures, places: made.places, needs: made.needs });
      } catch (error) { problem('SHADER', `${ink.name}: ${error.message}`); }
      delete ink.vertex, delete ink.fragment, delete ink.defines;
    }
    for (const row of textures) await pixels(row);
    const floats = [];
    let at = 0;
    const keep = data => { const from = at; floats.push(new Uint8Array(data.buffer, data.byteOffset, data.byteLength)); at += data.byteLength; return from; };
    const told = rows.map(({ corners, parts, places, isSource, ...row }) => ({ ...row, corners: keep(corners), cornerCount: corners.length, places: places ? keep(places) : -1,
      parts: Object.entries(parts).map(([name, { size, data }]) => ({ name, size, at: keep(data) })) }));
    await send('meshes', new Blob(floats));
    const background = scene.background, seen = {};
    if (background?.isColor) background.getRGB(seen, THREE.SRGBColorSpace); else if (background) note('BACKGROUND_PICTURE_LEFT_OUT', 'scene.background');
    if (scene.environment) note('ENVIRONMENT_LEFT_OUT', 'scene.environment');
    const clear = background?.isColor ? [seen.r, seen.g, seen.b] : (() => { const color = renderer.getClearColor(new THREE.Color()).getRGB({}, THREE.SRGBColorSpace); return [color.r, color.g, color.b]; })();
    const fog = scene.fog ? { kind: scene.fog.isFogExp2 ? 'thick' : 'even', color: Object.values(scene.fog.color.getRGB({}, THREE.SRGBColorSpace)), near: scene.fog.near || 0, far: scene.fog.far || 0, density: scene.fog.density || 0 } : null;
    camera.aspect = aspect, renderer.setPixelRatio(wasRatio), renderer.setSize(wasSize.x, wasSize.y, false);
    return JSON.stringify({ three: THREE.REVISION, problems: [...problems.values()], notes: [...notes.values()], background: clear, fog, shade: shaded, lights: lamps, views: shots, size: [width, height], shapes: told, nodes,
      materials: materials.filter(ink => ink.kind !== 'none'), shaders: [...written.keys()], textures: textures.map(({ source, ...row }) => row), isStill: !page.step });
  }

  return { run };
})();
