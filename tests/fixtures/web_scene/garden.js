// A small tea garden made for these tests, with one of everything that web-scene-read carries over.
import * as THREE from 'three';

const renderer = new THREE.WebGLRenderer({ antialias: true }), scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(40, innerWidth / innerHeight, .5, 400);
renderer.setSize(innerWidth, innerHeight);
renderer.shadowMap.enabled = true;
renderer.toneMapping = THREE.NoToneMapping;
document.body.append(renderer.domElement);
scene.background = new THREE.Color('#a8cfe0');
scene.fog = new THREE.Fog('#c9dfe2', 30, 120);
let seed = 7;
const chance = () => (seed = seed * 16807 % 2147483647) / 2147483647;
const add = (geometry, material, x, y, z, name) => { const made = new THREE.Mesh(geometry, material); made.position.set(x, y, z); made.name = name; made.castShadow = made.receiveShadow = true; scene.add(made); return made; };

const sun = new THREE.DirectionalLight('#ffe2b0', 3.2);
sun.position.set(14, 22, 9), sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
Object.assign(sun.shadow.camera, { left: -24, right: 24, top: 24, bottom: -24, far: 80 });
scene.add(sun, new THREE.HemisphereLight('#bcd8ff', '#6b5a3c', 1.4));
const lamp = new THREE.PointLight('#ffb060', 30, 12);
lamp.position.set(-4, 2.4, 3);
scene.add(lamp);

// Ground: a picture drawn by the page, repeated, and a pattern added to the code of the material
const paper = document.createElement('canvas'), pen = paper.getContext('2d');
paper.width = paper.height = 128;
pen.fillStyle = '#7f9a52', pen.fillRect(0, 0, 128, 128);
for (let at = 0; at < 500; at++) (pen.fillStyle = at % 2 ? '#8dab5c' : '#6d8a48', pen.fillRect(chance() * 128, chance() * 128, 3, 3));
pen.fillStyle = '#b0503a', pen.fillRect(0, 0, 24, 12); // Shows whether a picture arrives upside down
const lawn = new THREE.CanvasTexture(paper);
lawn.colorSpace = THREE.SRGBColorSpace, lawn.wrapS = lawn.wrapT = THREE.RepeatWrapping, lawn.repeat.set(6, 6);
const ground = new THREE.MeshLambertMaterial({ map: lawn, name: 'ground' });
ground.onBeforeCompile = shader => {
  shader.uniforms.uPath = { value: new THREE.Color('#d8c49a') };
  shader.vertexShader = shader.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vSpot;').replace('#include <project_vertex>', '#include <project_vertex>\nvSpot = (modelMatrix * vec4(transformed, 1.)).xyz;');
  shader.fragmentShader = shader.fragmentShader.replace('#include <common>', '#include <common>\n#define WIDE 1.6\nvarying vec3 vSpot; uniform vec3 uPath;\nfloat edge(vec2 at) { return abs(at.x - sin(at.y * .35) * 2.); }')
    .replace('#include <map_fragment>', '#include <map_fragment>\ndiffuseColor.rgb = mix(uPath, diffuseColor.rgb, smoothstep(WIDE - .2, WIDE + .2, edge(vSpot.xz)));');
};
const floor = add(new THREE.PlaneGeometry(44, 44, 1, 1), ground, 0, 0, 0, 'ground');
floor.rotation.x = -Math.PI / 2, floor.castShadow = false;

// A house with a flat shaded roof, one mirrored wall and two materials on one mesh
const wall = new THREE.MeshLambertMaterial({ color: '#e8dcc0', name: 'plaster' }), wood = new THREE.MeshLambertMaterial({ color: '#8a5a34', name: 'wood' });
const roof = new THREE.MeshLambertMaterial({ color: '#3f6f72', flatShading: true, name: 'roof' });
add(new THREE.BoxGeometry(5, 3, 4), [wall, wall, wood, wood, wall, wood], 6, 1.5, -4, 'house').rotation.y = .5;
add(new THREE.ConeGeometry(4.4, 2.4, 4), roof, 6, 4.2, -4, 'roof').rotation.y = .5 + Math.PI / 4;
const gate = new THREE.Group(), post = new THREE.Mesh(new THREE.CylinderGeometry(.18, .24, 3, 8), wood);
post.position.set(1.8, 1.5, 0), post.castShadow = true;
const twin = post.clone();
twin.position.x = -1.8, twin.scale.x = -1;
gate.add(post, twin), gate.name = 'gate', gate.position.set(0, 0, 6);
scene.add(gate);
add(new THREE.SphereGeometry(.9, 24, 16), new THREE.MeshStandardMaterial({ color: '#c99a3a', roughness: .35, metalness: .2, name: 'bell' }), -4, .9, 0, 'bell');

// A few trees that stay objects, and a meadow of many blades that sway, each in its own color and rhythm
const crown = new THREE.InstancedMesh(new THREE.IcosahedronGeometry(1.5, 1), new THREE.MeshLambertMaterial({ color: '#d98aa0', flatShading: true, name: 'blossom' }), 7), place = new THREE.Object3D();
for (let at = 0; at < 7; at++) (place.position.set(-14 + at * 4.4, 2.6 + chance(), -13 - chance() * 3), place.scale.setScalar(.8 + chance() * .6), place.updateMatrix(), crown.setMatrixAt(at, place.matrix));
crown.name = 'trees', crown.castShadow = true;
scene.add(crown);
const COUNT = 1400, blade = new THREE.PlaneGeometry(.12, .8, 1, 3).translate(0, .4, 0), time = { value: 0 }, grass = new THREE.MeshLambertMaterial({ side: THREE.DoubleSide, name: 'grass' });
blade.setAttribute('aPhase', new THREE.InstancedBufferAttribute(Float32Array.from({ length: COUNT }, () => chance() * 6.28), 1));
grass.onBeforeCompile = shader => {
  shader.uniforms.uTime = time;
  shader.vertexShader = shader.vertexShader.replace('#include <common>', '#include <common>\nattribute float aPhase; uniform float uTime;')
    .replace('#include <begin_vertex>', '#include <begin_vertex>\ntransformed.x += sin(uTime * 1.5 + aPhase) * .18 * position.y * position.y;');
};
const meadow = new THREE.InstancedMesh(blade, grass, COUNT), color = new THREE.Color();
place.scale.setScalar(1);
for (let at = 0; at < COUNT; at++) {
  place.position.set(-18 + chance() * 12, 0, -8 + chance() * 20), place.rotation.set(0, chance() * 6.28, 0), place.scale.set(1, .6 + chance() * .8, 1), place.updateMatrix();
  meadow.setMatrixAt(at, place.matrix), meadow.setColorAt(at, color.setHSL(.22 + chance() * .1, .5, .35 + chance() * .2));
}
meadow.name = 'meadow';
scene.add(meadow);

// A pond and a sky with code of their own
const pond = add(new THREE.CircleGeometry(4, 40), new THREE.ShaderMaterial({ name: 'pond', transparent: true, uniforms: { uTime: time, uDeep: { value: new THREE.Color('#1f5f78') }, uEye: { value: camera.position } },
  vertexShader: 'varying vec3 vAt; void main() { vAt = (modelMatrix * vec4(position, 1.)).xyz; gl_Position = projectionMatrix * viewMatrix * vec4(vAt, 1.); }',
  fragmentShader: `#include <common>
    uniform float uTime; uniform vec3 uDeep, uEye; varying vec3 vAt;
    vec3 bank(in vec2 at, float line) { mat2 turn = mat2(.8, -.6, .6, .8); vec2 way = turn * at * 2.; return vec3(sin(way.x + line), 0., cos(way.y - line)) * .12; }
    void main() {
      vec3 up = normalize(vec3(0., 1., 0.) + bank(vAt.xz, uTime)), look = normalize(uEye - vAt);
      float rim = pow(1. - max(dot(up, look), 0.), 3.);
      vec3 tone = mix(uDeep, vec3(.75, .87, .95), rim);
      if (mod(vAt.x + vAt.z, 2.) < .06) { tone += .12; }
      gl_FragColor = vec4(tone, .9);
      #include <colorspace_fragment>
    }` }), 5, .05, 5, 'pond');
pond.rotation.x = -Math.PI / 2, pond.castShadow = false;
const dome = new THREE.Mesh(new THREE.SphereGeometry(1, 24, 12), new THREE.ShaderMaterial({ name: 'sky', side: THREE.BackSide, depthWrite: false,
  vertexShader: 'varying float vHigh; void main() { vHigh = position.y; gl_Position = (projectionMatrix * viewMatrix * vec4(position * 150. + cameraPosition, 1.)).xyww; }',
  fragmentShader: 'varying float vHigh; void main() { gl_FragColor = vec4(mix(vec3(.86, .92, .92), vec3(.38, .62, .82), smoothstep(0., .6, vHigh)), 1.); }' }));
dome.frustumCulled = false, dome.renderOrder = -1, dome.name = 'sky';
scene.add(dome);

const label = new THREE.Sprite(new THREE.SpriteMaterial({ color: '#ffffff' }));
label.position.set(0, 60, 0), label.name = 'label';
scene.add(label);

const step = seconds => { time.value += seconds; };
const views = [{ name: 'gate', position: [0, 9, 24], target: [0, 1, 0] }, { name: 'pond', position: [13, 5, 14], target: [3, 1, 2] }, { name: 'meadow', position: [-9, 3, 12], target: [-10, .5, 0] }];
camera.position.fromArray(views[0].position), camera.lookAt(...views[0].target);
const loop = () => { step(1 / 60), renderer.render(scene, camera), requestAnimationFrame(loop); };
loop();
window.greaScene = { THREE, scene, camera, renderer, step, views };
