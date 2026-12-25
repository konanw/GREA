// Only in the copy that weixin-run opens in the DevTools of this machine: tells a local address what the game says, how it runs and what it
// shows. PLAN is filled in: { address, newPlayer, pictures: [seconds], taps: [[second, x, y]] } with x and y as shares of the window.
const plan = PLAN;
const begun = Date.now();
const game = { frames: 0, first: null, started: null };
let lines = [];
let pictures = [];
const touches = { onTouchStart: [], onTouchEnd: [] };
const send = data => wx.request({ url: plan.address, method: 'POST', data, fail() {} });

function text(part) {
  if (typeof part === 'string') return part;
  if (part && part.stack) return part.stack;
  try {
    return JSON.stringify(part) || String(part);
  } catch (problem) {
    return String(part); // refers to itself
  }
}
const say = (kind, parts) => lines.push({ second: (Date.now() - begun) / 1000, kind, text: parts.map(text).join(' ').slice(0, 4000) });

if (plan.newPlayer) { // before the game reads them
  try {
    wx.getFileSystemManager().rmdirSync(`${wx.env.USER_DATA_PATH}/grea-files`, true);
  } catch (problem) {
    // there were none
  }
  wx.clearStorageSync();
}

['log', 'info', 'warn', 'error'].forEach((kind) => {
  const original = console[kind];
  console[kind] = (...parts) => {
    say(kind, parts);
    original.apply(console, parts);
  };
});
wx.onError(problem => say('exception', [problem.message, problem.stack || '']));
wx.onUnhandledRejection(problem => say('exception', [problem.reason]));
Object.keys(touches).forEach((name) => {
  const original = wx[name];
  wx[name] = (listener) => {
    touches[name].push(listener);
    return original.call(wx, listener);
  };
});

// The picture can only be read in the moment a frame is finished.
const nextFrame = GameGlobal.requestAnimationFrame;
GameGlobal.requestAnimationFrame = callback => nextFrame((time) => {
  callback(time);
  game.frames += 1;
  pictures.splice(0).forEach(name => send({ picture: name, image: GameGlobal.canvas.toDataURL('image/png') }));
});

let isHeard = false;
setInterval(() => {
  const kit = GameGlobal.WXGameKit;
  const reporter = kit && kit.reporter;
  if (reporter && !isHeard) { // The engine tells its errors to the start plugin only, not to the console.
    isHeard = true;
    const before = reporter.onLogError;
    reporter.onLogError = (problem) => {
      say('engine', [problem]);
      if (before) before(problem);
    };
  }
  const unity = kit && kit.gameInstance;
  const loop = unity && unity.Browser && unity.Browser.mainLoop;
  const memory = unity && unity.Module && unity.Module.HEAPU8;
  const frames = loop ? loop.currentFrameNumber : game.frames;
  if (frames > 0 && game.started === null) {
    game.started = (Date.now() - begun) / 1000;
    plan.pictures.forEach((second, number) => setTimeout(() => pictures.push(`picture-${number + 1}`), second * 1000));
    plan.taps.forEach(([second, x, y]) => setTimeout(() => tap(x, y), second * 1000));
  }
  const { windowWidth, windowHeight } = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync();
  const { width, height } = GameGlobal.canvas || {};
  send({ lines, state: { second: (Date.now() - begun) / 1000, started: game.started, frames: frames || 0,
    memory: memory ? memory.length : null, canvas: [width || 0, height || 0], window: [windowWidth, windowHeight] } });
  lines = [];
}, 500);

function tap(x, y) {
  const { windowWidth, windowHeight } = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync();
  const [left, top] = [x * windowWidth, y * windowHeight];
  const touch = { identifier: 0, clientX: left, clientY: top, pageX: left, pageY: top, screenX: left, screenY: top, force: 1 };
  const tell = (name, type, now) => touches[name].forEach(listener => listener({ type, touches: now, changedTouches: [touch], timeStamp: Date.now() }));
  tell('onTouchStart', 'touchstart', [touch]);
  setTimeout(() => tell('onTouchEnd', 'touchend', []), 120);
}
