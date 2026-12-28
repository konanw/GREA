/**
 * Checks without the engine: the tables, both languages, the font, and that every picture, text and prefab the game asks for exists.
 *   node examples/tide-toys/check.mjs
 */
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { mistakes, path, read, tables } from './tools/rules.mjs';

const all = tables(), found = mistakes(all), zh = read('common/labels/zh.json'), en = read('common/labels/en.json');
const picture = name => { if (!existsSync(path(name + '.png'))) found.push('no picture ' + name); };
const holes = text => [...text.matchAll(/\{(\w+)\}/g)].map(one => one[1]).sort().join();

for (const key of new Set([...Object.keys(zh), ...Object.keys(en)])) {
    if (zh[key] === undefined || en[key] === undefined) found.push('text in one language only: ' + key);
    else if (holes(zh[key]) !== holes(en[key])) found.push('texts with different values: ' + key);
}
const text = key => { if (zh[key] === undefined) found.push('no text ' + key); };
for (const row of all.items) { picture('common/items/' + row.id); text(row.id); text('chain.' + row.chain); }
for (const row of all.orders) { picture('board/people/' + row.customer); text(row.customer); }
/** The bundle of every area. */
const BUNDLES = { harbor: 'pier', market: 'market', bay: 'bay' };
for (const { id } of all.areas) {
    text('area.' + id); text(`finish.${id}`); text(`finish.${id}.text`);
    if (!existsSync(path(`${BUNDLES[id]}/areas/${id}.prefab`))) found.push('no area ' + id);
    if (!existsSync(path(`common/views/${id}.jpg`))) found.push('no view of ' + id);
}
for (const row of all.buildings) {
    const folder = BUNDLES[row.area];
    text(row.id);
    row.stages.forEach((_, at) => { picture(`${folder}/buildings/${row.id}-${at}`); text(`${row.id}.${at + 1}`); });
    row.styles.forEach(style => { picture(`${folder}/buildings/${row.id}-${style}`); text('style.' + style); });
}
for (const row of [...all.quests, ...all.daily]) text('quest.' + row.counter);
for (const row of all.items) { text('hint.' + row.kind); if (row.kind !== 'toy') text('book.tool.' + row.kind); }
for (const step of read('common/config/guide.json')) if (step.say) text(step.say);

for (const name of [...all.items.map(row => 'merge-' + Math.max(2, row.level)), 'clink', 'coins', 'use', 'music-shop', 'music-shop-2', ...all.areas.flatMap(row => row.songs)]) if (!existsSync(path(`common/sounds/${name}.mp3`))) found.push('no sound ' + name);

// Keys written in scripts, scenes and prefabs.
const files = (folder, ending) => readdirSync(path(folder), { recursive: true }).filter(name => name.endsWith(ending)).map(name => readFileSync(path(folder + '/' + name), 'utf8'));
for (const code of files('scripts', '.ts')) {
    for (const [, key] of code.matchAll(/\bword\('([\w.-]+)'(?!\s*\+)/g)) text(key);
    for (const [, name] of code.matchAll(/app\.picture\('([\w/-]+)'\)/g)) picture('common/' + name);
    for (const [, name] of code.matchAll(/picture: '([\w-]+)'/g)) picture('common/fx/' + name);
    for (const [, name] of code.matchAll(/(?:play|sing)\('([\w-]+)'(?!\s*\+)/g)) if (!existsSync(path(`common/sounds/${name}.mp3`))) found.push('no sound ' + name);
    for (const [, name] of code.matchAll(/windows\.open\('(\w+)'/g)) if (!existsSync(path(`common/windows/${name}.prefab`))) found.push('no window ' + name);
}
for (const folder of ['common', 'board', 'pier', 'market', 'bay', 'boot']) for (const ending of ['.prefab', '.scene']) for (const file of files(folder, ending))
    for (const part of JSON.parse(file)) if (typeof part.key === 'string' && part.key) text(part.key);

/** Characters of a TrueType font, from its table "cmap", format 4. */
function characters(file) {
    const data = readFileSync(file), known = new Set();
    let at = 12;
    while (data.toString('latin1', at, at + 4) !== 'cmap') at += 16;
    const cmap = data.readUInt32BE(at + 8);
    for (let table = 0; table < data.readUInt16BE(cmap + 2); table++) {
        const start = cmap + data.readUInt32BE(cmap + 4 + table * 8 + 4);
        if (data.readUInt16BE(start) !== 4) continue;
        const count = data.readUInt16BE(start + 6) / 2;
        for (let part = 0; part < count; part++) {
            const end = data.readUInt16BE(start + 14 + part * 2), first = data.readUInt16BE(start + 16 + count * 2 + part * 2);
            for (let code = first; code <= end && code !== 0xffff; code++) known.add(code);
        }
    }
    return known;
}
const shown = new Set([...Object.values(zh), ...Object.values(en)].join(''));
for (const font of ['TideSans-Medium', 'TideSans-Heavy']) {
    const known = characters(path(`common/fonts/${font}.ttf`)), missing = [...shown].filter(one => one >= ' ' && !known.has(one.codePointAt(0)));
    if (missing.length) found.push(`${font} lacks ${missing.join('')}: run font.py`);
}

if (found.length) { console.error(found.join('\n')); process.exitCode = 1; }
else console.log(`${all.items.length} items, ${all.orders.length} orders, ${all.buildings.length} buildings, ${all.quests.length} tasks, ${Object.keys(zh).length} texts in 2 languages: no mistakes`);
