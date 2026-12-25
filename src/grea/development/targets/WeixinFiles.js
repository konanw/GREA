// Keeps what the game writes below Application.persistentDataPath, Unity's PlayerPrefs included. A web Player copies those files to the
// browser's database; a mini-game has none, so without this every save is gone when the game is closed.
//
// The files lie in the mini-game's own folder on the phone. A copy never overwrites the one before it: changed files get new names, then a
// new list is written to the older of two places. If the phone stops in between, the previous list with its files is still complete.
const files = wx.getFileSystemManager();
const FOLDER = `${wx.env.USER_DATA_PATH}/grea-files`;
const PAUSE = 1000; // Shortest time between two copies, in milliseconds. Leaving the game copies at once.
const SETTLED = 100; // A file changed this shortly before a copy is compared by content, as its time may not have moved on.
const lists = [null, null];
let known = { generation: 0, entries: {} };
let game = null;
let last = 0;
let waiting = null;

function sum(bytes) {
  let value = 0x811c9dc5;
  for (let i = 0; i < bytes.length; i++) value = Math.imul(value ^ bytes[i], 0x01000193);
  return value >>> 0;
}

const letters = text => Array.from(text, letter => letter.codePointAt(0));

function readList(place) {
  try {
    const text = files.readFileSync(`${FOLDER}/list-${place}`, 'utf8');
    const end = text.indexOf('\n');
    const list = JSON.parse(text.slice(end + 1));
    return sum(letters(text.slice(end + 1))) === Number(text.slice(0, end)) ? list : null;
  } catch (problem) {
    return null;
  }
}

/** The contents of every file in a list, or null when one is missing or damaged. */
function readFiles(list) {
  const contents = {};
  for (const path of Object.keys(list.entries)) {
    const { file, bytes, check } = list.entries[path];
    if (bytes === undefined) continue; // a folder
    try {
      contents[path] = bytes ? new Uint8Array(files.readFileSync(`${FOLDER}/${file}`)) : new Uint8Array(0);
    } catch (problem) {
      return null;
    }
    if (contents[path].length !== bytes || sum(contents[path]) !== check) return null;
  }
  return contents;
}

function names() {
  try {
    return files.readdirSync(FOLDER);
  } catch (problem) {
    return [];
  }
}

function load(IDBFS) {
  if (!names().length) return;
  lists[0] = readList(0);
  lists[1] = readList(1);
  const newestFirst = lists.filter(Boolean).sort((a, b) => b.generation - a.generation);
  for (const list of newestFirst) {
    const contents = readFiles(list);
    if (contents) {
      Object.keys(list.entries).sort().forEach((path) => {
        const { mode, time } = list.entries[path];
        IDBFS.storeLocalEntry(path, { mode, timestamp: new Date(time), contents: contents[path] }, (problem) => {
          if (problem) throw problem;
        });
      });
      known = list;
      if (list !== newestFirst[0]) console.error('GREA：最近一次存档不完整，用了前一次的。');
      return;
    }
  }
  files.renameSync(FOLDER, `${FOLDER}-damaged-${Date.now()}`);
  lists[0] = lists[1] = null;
  console.error('GREA：手机里的存档都不完整，已经改名留着，从头开始。');
}

/** One copy of everything that changed. Nothing is written when nothing did. */
function save() {
  const { IDBFS, mount } = game;
  const now = Date.now();
  let local = null;
  IDBFS.getLocalSet(mount, (problem, found) => {
    if (problem) throw problem;
    local = found.entries;
  });
  const next = { generation: known.generation + 1, saved: now, entries: {} };
  let changed = Object.keys(known.entries).some(path => !local[path]);
  Object.keys(local).sort().forEach((path, number) => {
    const before = known.entries[path];
    const time = local[path].timestamp.getTime();
    if (before && before.time === time && known.saved - time > SETTLED) {
      next.entries[path] = before;
      return;
    }
    IDBFS.loadLocalEntry(path, (problem, entry) => {
      if (problem) throw problem;
      const made = { mode: entry.mode, time };
      if (entry.contents) {
        made.bytes = entry.contents.length;
        made.check = sum(entry.contents);
        if (before && before.bytes === made.bytes && before.check === made.check) {
          made.file = before.file;
        } else {
          changed = true;
          made.file = `${next.generation}-${number}`;
          if (made.bytes) {
            makeFolder();
            files.writeFileSync(`${FOLDER}/${made.file}`, entry.contents.slice().buffer);
          }
        }
      } else if (!before) {
        changed = true;
      }
      next.entries[path] = made;
    });
  });
  if (!changed) return;
  makeFolder();
  const text = JSON.stringify(next);
  const place = next.generation % 2;
  files.writeFileSync(`${FOLDER}/list-${place}`, `${sum(letters(text))}\n${text}`, 'utf8');
  lists[place] = next;
  known = next;
  const used = new Set(['list-0', 'list-1']);
  lists.filter(Boolean).forEach(list => Object.keys(list.entries).forEach(path => used.add(list.entries[path].file)));
  names().filter(name => !used.has(name)).forEach(name => files.unlinkSync(`${FOLDER}/${name}`));
}

function makeFolder() {
  try {
    files.accessSync(FOLDER);
  } catch (problem) {
    files.mkdirSync(FOLDER, true);
  }
}

function attempt(operation) {
  try {
    operation();
    return null;
  } catch (problem) {
    console.error(`GREA：存档没有写进手机或读出来：${(problem && (problem.errMsg || problem.message)) || problem}`);
    return problem;
  }
}

/** The engine calls this instead of its copy to the browser's database: first with populate, later after every change. */
function sync(IDBFS, mount, populate, callback) {
  game = { IDBFS, mount };
  if (populate) {
    callback(attempt(() => load(IDBFS)));
    return;
  }
  const run = () => {
    waiting = null;
    last = Date.now();
    callback(attempt(save));
  };
  const rest = last + PAUSE - Date.now();
  if (rest <= 0) run();
  else waiting = { run, timer: setTimeout(run, rest) };
}

wx.onHide(() => {
  if (waiting) {
    clearTimeout(waiting.timer);
    waiting.run();
  } else if (game) attempt(save);
});
GameGlobal.greaFiles = { sync };
