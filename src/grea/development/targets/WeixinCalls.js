// An interface that this phone's WeChat does not have must not stop the game. The converter calls it without looking first, and an error in
// a script goes through the engine, where C# cannot catch it: the whole game stands still. Here it is logged, and the game is told that the call failed.
const kit = GameGlobal.WXWASMSDK;
const told = new Set();

function tell(name, words, problem) {
  const called = typeof words[0] === 'string' && /^WX_/.test(name) ? `${name} ${words[0]}` : name;
  if (told.has(called)) return;
  told.add(called);
  console.error(`GREA：微信接口没有调成，游戏继续（${called}）：${(problem && (problem.errMsg || problem.message)) || problem}`);
}

/** Calls with a result later: C# waits for success, fail or complete. */
function answer(words, problem) {
  const [name, , , , , callbackId] = words;
  const res = JSON.stringify({ errMsg: `${name}:fail ${(problem && problem.message) || problem}` });
  ['fail', 'complete'].forEach(type => GameGlobal.WXGameKit.loader.module.SendMessage(
    'WXSDKManagerHandler', `${name}Callback`, JSON.stringify({ callbackId, type, res }),
  ));
}

Object.keys(kit).filter(name => typeof kit[name] === 'function').forEach((name) => {
  const original = kit[name];
  kit[name] = function call(...words) {
    try {
      return original.apply(this, words);
    } catch (problem) {
      tell(name, words, problem);
      // Not from inside the call that C# is still making.
      if (name === 'WX_OneWayFunction') setTimeout(() => answer(words, problem), 0);
      return undefined;
    }
  };
});
