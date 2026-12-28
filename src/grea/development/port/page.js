// Runs in the page of the original before its own scripts: records messages and answers questions about what is on screen.
// It never presses anything. An adapter of the project, loaded after it, may replace decode, ready, request, state, words, box and more.
// A new client that still runs the original's scripts loads the same file; there "more" lists the nodes of its new windows.
(() => {
  // A published engine does not export every class by name; its own register knows them all.
  const type = name => own.cc[name] ?? own.cc.js?.getClassByName('cc.' + name);
  const part = (node, name) => { const wanted = type(name); return wanted ? node.getComponent(wanted) : null; };
  const own = globalThis.greaOriginal = {
    messages: [], step: -1, cc: null,
    record(direction, id, body) { own.messages.push({ step: own.step, direction, id: String(id), body: body === undefined ? null : body }); },
    // data: what the socket carries. Return {id, body}, or null to leave the message out.
    decode(data) {
      if (typeof data !== 'string') return { id: 'binary', body: { bytes: data?.byteLength ?? data?.size ?? 0 } };
      try { const body = JSON.parse(data); return { id: body?.id ?? body?.type ?? body?.cmd ?? 'text', body }; } catch { return { id: 'text', body: data }; }
    },
    ready: () => true,
    request: null,
    state: null,
    // Further roots besides the scene, first looked through: objects with name, parent, children, activeInHierarchy and getComponent.
    more: () => [],
    // Every text of a node; replace it when the game draws text with its own component.
    words(node) {
      const label = ['Label', 'RichText'].map(name => part(node, name)).find(one => one?.enabled);
      return label ? String(label.string ?? '').replace(/<\/?[a-zA-Z]+(?:=[^>]*)?\s*\/?>/g, '') : '';
    },
  };
  const Socket = globalThis.WebSocket;
  if (Socket) globalThis.WebSocket = class extends Socket {
    constructor(...options) { super(...options); this.addEventListener('message', event => note('receive', event.data)); }
    send(data) { note('send', data); return super.send(data); }
  };
  const note = (direction, data) => {
    try { const one = own.decode(data, direction); if (one) own.record(direction, one.id, one.body); }
    catch (error) { own.record(direction, 'undecoded', String(error?.message ?? error)); }
  };

  let asked = false;
  // The engine is there once the application has started; asking earlier would disturb its loader.
  own.engine = () => {
    if (own.cc?.director?.getScene?.()) return true;
    if (globalThis.cc?.director) own.cc = globalThis.cc;
    else if (!asked && document.readyState === 'complete' && globalThis.System?.import) {
      asked = true;
      globalThis.System.import('cc').then(engine => { own.cc = engine; }, () => { asked = false; });
    }
    return !!own.cc?.director?.getScene?.();
  };

  const clean = text => text.replace(/[\r\n]/g, ' ');
  const walk = function* (node) { if (!node?.activeInHierarchy) return; yield node; for (const child of node.children) yield* walk(child); };
  const path = (node, stop) => { const names = []; for (let at = node; at && at !== stop && at.parent; at = at.parent) names.unshift(at.name); return '/' + names.join('/'); };
  const find = name => { for (const child of [...own.more(), ...own.cc.director.getScene().children]) for (const node of walk(child)) if (node.name === name || path(node).endsWith('/' + name)) return node; return null; };
  const named = (node, root, selector) => selector.startsWith('@') ? clean(own.words(node)) === selector.slice(1) : node.name === selector || path(node, root).endsWith('/' + selector);
  // RichText draws every line as a child of its own; the text counts once, at the component.
  const piece = node => node.parent && part(node.parent, 'RichText');
  const texts = root => { const found = []; for (const node of walk(root)) { const text = piece(node) ? '' : clean(own.words(node)); if (text.trim()) found.push(text); } return found; };
  // Middle and size of a node in pixels of the page.
  own.box = node => {
    const frame = part(node, 'UITransform'), Vec3 = type('Vec3');
    if (!frame) return null;
    const cameras = own.cc.director.getScene().getComponentsInChildren(type('Camera')).filter(one => one.enabled && one.visibility & node.layer);
    if (!cameras.length) return null;
    const canvas = own.cc.game.canvas, place = canvas.getBoundingClientRect(), scale = canvas.width / place.width;
    const at = (x, y) => { const point = cameras[0].worldToScreen(frame.convertToWorldSpaceAR(new Vec3((x - frame.anchorX) * frame.width, (y - frame.anchorY) * frame.height, 0))); return [place.left + point.x / scale, place.bottom - point.y / scale]; };
    const [x0, y0] = at(0, 1), [x1, y1] = at(1, 0);
    return { x: (x0 + x1) / 2, y: (y0 + y1) / 2, width: Math.abs(x1 - x0), height: Math.abs(y1 - y0) };
  };
  const list = value => value === undefined ? [] : Array.isArray(value) ? value : [value];

  /** Where the target of a step is, or why it is not there. */
  own.target = step => {
    const root = find(step.root);
    if (!root) return { missing: 'window ' + step.root };
    if (!step.click) return { found: true };
    let nodes = [...walk(root)].filter(node => named(node, root, step.click));
    if (step.within) {
      nodes = nodes.filter(node => { for (let at = node.parent; at && at !== root.parent; at = at.parent) if (named(at, root, step.within)) return !step.itemText || texts(at).some(text => text.includes(step.itemText)); return false; });
    }
    for (const word of list(step.clickText)) nodes = nodes.filter(node => texts(node).some(text => text.includes(word)));
    const node = nodes[(step.occurrence ?? 1) - 1], place = node && own.box(node);
    const scrolls = node => node.scrolls || part(node, 'ScrollView');
    if (!place) {
      // A long list may only have the rows that can be seen: the caller drags it and asks again.
      const list = step.scroll && [...walk(root)].find(scrolls);
      return { missing: `target ${step.click} (${nodes.length} found)`, scroll: list ? own.box(list) : null };
    }
    let scroll = null;
    for (let at = node.parent; at; at = at.parent) if (scrolls(at)) { scroll = own.box(at); break; }
    return { found: true, path: path(node), ...place, scroll };
  };

  /** What the step promises and the screen does not show; null when all is there. */
  own.failure = step => {
    const root = find(step.observe ?? step.root);
    if (!root) return step.waitClosed && !step.observe ? null : `window ${step.observe ?? step.root} is not there`;
    if (step.waitClosed && !step.observe) return `window ${step.root} did not close`;
    const words = texts(root), has = selector => [...walk(root)].some(node => named(node, root, selector)), tight = text => text.replace(/\s/g, '');
    for (const text of list(step.text)) if (!words.some(word => word.includes(text))) return 'missing=' + text;
    for (const text of list(step.absentText)) if (words.some(word => tight(word) === tight(text))) return 'unexpected=' + text;
    for (const name of [...list(step.visible), ...list(step.active)]) if (!has(name)) return 'not visible=' + name;
    for (const name of list(step.hidden)) if (has(name)) return 'not hidden=' + name;
    return null;
  };

  // Rows outside their list or the screen are told apart, because the other client may not even have made them.
  const inside = (a, b) => a && b && Math.abs(a.x - b.x) <= b.width / 2 && Math.abs(a.y - b.y) <= b.height / 2;
  const seen = (node, screen) => {
    const place = own.box(node);
    if (!inside(place, screen)) return false;
    for (let at = node.parent; at; at = at.parent) if ((at.scrolls || part(at, 'ScrollView')) && !inside(place, own.box(at))) return false;
    return true;
  };
  // As many as GreaStepRunner writes to its log.
  own.texts = name => {
    const root = find(name), screen = { x: innerWidth / 2, y: innerHeight / 2, width: innerWidth, height: innerHeight }, found = new Map();
    if (root) for (const node of walk(root)) { const text = piece(node) ? '' : clean(own.words(node)); if (text.trim() && !found.get(text) && (found.size < 150 || found.has(text))) found.set(text, seen(node, screen)); }
    return { texts: [...found.keys()], hidden: [...found].filter(one => !one[1]).map(one => one[0]) };
  };
})();
