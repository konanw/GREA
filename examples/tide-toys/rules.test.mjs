/** Tests of the rules and the save. node --test examples/tide-toys/rules.test.mjs */
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { Book, Game, Session, pack, tables, unpack } from './tools/rules.mjs';

const book = new Book(tables()), NOW = 1_000_000;
const start = (seed = 1) => Game.start(book, NOW, seed);
/** A board with exactly these items. */
function board(items) {
    const game = start();
    game.state.cells = game.state.cells.map((_, at) => items[at] ? { item: items[at], sand: 0 } : null);
    return game;
}

test('the same seed gives the same game', () => {
    const [left, right] = [start(7), start(7)];
    for (const game of [left, right]) for (let time = 0; time < 9; time++) game.tap(20, NOW + time);
    assert.deepEqual(left.state, right.state);
    assert.notDeepEqual(left.state, start(8).state);
});

test('two of the same become one of the next level, and the last level stays', () => {
    const game = board({ 8: 'gear1', 9: 'gear1', 14: 'gear8', 15: 'gear8', 21: 'gear2' });
    const { happened } = game.move(8, 9);
    assert.equal(happened[0].type, 'merged');
    assert.equal(game.state.cells[8], null);
    assert.equal(game.state.cells[9].item, 'gear2');
    game.move(14, 15);
    assert.deepEqual([game.state.cells[14].item, game.state.cells[15].item], ['gear8', 'gear8']);
    game.move(21, 15);
    assert.deepEqual([game.state.cells[21].item, game.state.cells[15].item], ['gear8', 'gear2']);
});

test('a merge clears one layer of sand from the cells beside it, not at the corners', () => {
    const game = board({ 14: 'gear1', 15: 'gear1' });
    game.state.cells[9] = { item: 'cloth1', sand: 1 };
    game.state.cells[16] = { item: 'cloth2', sand: 2 };
    game.state.cells[8] = { item: 'cloth3', sand: 1 };
    game.move(14, 15);
    assert.deepEqual([9, 16, 8].map(at => game.state.cells[at].sand), [0, 1, 1]);
    assert.equal(game.move(15, 16).reason, 'sand');
    assert.equal(game.move(16, 15).reason, 'nothing');
});

test('energy comes back with time, keeps the part of a point that has passed, and stops at the limit', () => {
    const game = start(), { energyCap, energySeconds } = book.rules;
    game.tap(20, NOW);
    assert.equal(game.energy(NOW), energyCap - 1);
    game.tap(20, NOW + energySeconds * 0.5);
    assert.equal(game.energy(NOW + energySeconds * 0.99), energyCap - 2);
    assert.equal(game.energy(NOW + energySeconds), energyCap - 1);
    assert.equal(game.energy(NOW + energySeconds * 900), energyCap);
    assert.equal(game.energy(NOW - 5000), energyCap - 2, 'a clock that was set back takes nothing away');
});

test('without energy or a free cell a source gives nothing', () => {
    const game = start();
    game.state.energy = 0;
    assert.equal(game.tap(20, NOW).reason, 'energy');
    const full = board(Object.fromEntries(Array.from({ length: 42 }, (_, at) => [at, at === 20 ? 'toolbox1' : 'gear1'])));
    assert.equal(full.tap(20, NOW).reason, 'full');
    assert.equal(full.state.energy, book.rules.energyCap);
});

test('an order takes exactly its items and is replaced by one the player can do', () => {
    const game = board({ 0: 'gear2', 1: 'gear2', 20: 'toolbox1' }), [first] = game.state.orders, row = book.order.get(first);
    assert.deepEqual(row.wants, ['gear2']);
    const { happened } = game.deliver(0, NOW);
    assert.equal(happened[0].cells.length, 1);
    assert.equal(game.state.cells.filter(cell => cell?.item === 'gear2').length, 1);
    assert.equal(game.state.coins, row.coins);
    for (const id of game.state.orders) for (const want of book.order.get(id).wants) assert.equal(book.row(want).chain, 'gear');
    assert.equal(game.deliver(0, NOW).ok, false);
});

test('repairs cost coins, need a level, and keep what was already earned', () => {
    const game = start();
    assert.equal(game.build('boat', '', NOW).reason, 'coins');
    assert.equal(game.build('carousel', '', NOW).reason, 'level');
    game.state.level = 26;
    assert.equal(game.build('juice', '', NOW).reason, 'level', 'the market is closed until the pier is finished');
    game.state.level = 1;
    game.state.coins = 5000;
    game.build('boat', '', NOW);
    const income = game.income(), before = game.state.coins;
    const reached = game.build('boat', '', NOW + 3600).happened.filter(one => one.type === 'levelled').reduce((sum, one) => sum + one.coins, 0);
    assert.equal(game.state.coins, before - book.building.get('boat').stages[1].cost + income + reached);
    assert.equal(game.build('boat', 'purple', NOW + 3600).ok, false);
    assert.ok(game.build('boat', 'mint', NOW + 3600).ok);
    assert.equal(game.state.styles.boat, 'mint');
    assert.equal(game.build('boat', 'mint', NOW + 3600).reason, 'done');
});

test('income stops growing after the limit and is paid once', () => {
    const game = start();
    game.state.coins = 5000;
    game.build('boat', '', NOW);
    const later = NOW + 100 * 3600, most = game.income() * book.rules.incomeCapHours;
    assert.equal(game.waiting(later), most);
    const before = game.state.coins;
    game.collect(later);
    assert.equal(game.state.coins, before + most);
    assert.equal(game.collect(later).ok, false);
});

test('a task is paid once', () => {
    const game = start(), quest = book.tables.quests[0];
    assert.equal(game.claim(quest.id, NOW).reason, 'items');
    game.state.counters[quest.counter] = quest.goal;
    assert.ok(game.claim(quest.id, NOW).ok);
    assert.equal(game.claim(quest.id, NOW).reason, 'done');
});

test('bought energy gets dearer and starts over the next day', () => {
    const game = start(), { energyPrices } = book.rules;
    game.state.coins = 5000;
    energyPrices.forEach(price => { assert.equal(game.energyPrice(1), price); assert.ok(game.refill(1, NOW).ok); });
    assert.equal(game.refill(1, NOW).reason, 'limit');
    assert.equal(game.energyPrice(2), energyPrices[0]);
});

test('a refused command changes nothing', () => {
    const game = start(), before = JSON.stringify(game.state);
    game.deliver(0, NOW); game.sell(20); game.sell(0); game.use(20, NOW); game.fetch(0); game.unpack(); game.widen(); game.move(0, 20); game.move(20, 0); game.claim('merge-10', NOW); game.collect(NOW); game.refill(1, NOW); game.open(20); game.did('day-merge-30', NOW); game.chest(); game.find('gear-4'); game.begin(0);
    assert.equal(JSON.stringify(game.state), before);
});

test('a save comes back as it was; a changed or cut one is noticed', () => {
    const { state } = start(), raw = pack(state);
    assert.deepEqual(unpack(raw, book), { state });
    assert.deepEqual(unpack(null, book), { problem: 'empty' });
    assert.deepEqual(unpack(raw.slice(0, -5), book), { problem: 'damaged' });
    assert.deepEqual(unpack(raw.replace('"coins":0', '"coins":9'), book), { problem: 'damaged' });
    assert.deepEqual(unpack(pack({ ...state, version: 99 }), book), { problem: 'newer' });
    assert.deepEqual(unpack(pack({ ...state, inbox: ['sword'] }), book), { problem: 'damaged' });
});

test('an old save is brought up to date step by step', () => {
    const { state } = start(), old = { ...state, version: 1 };
    delete old.guide;
    const upgrades = [save => ({ ...save, guide: 5 }), save => ({ ...save, coins: save.coins + 1 })];
    const loaded = unpack(pack(old), book, upgrades, 3);
    assert.equal(loaded.state.version, 3);
    assert.equal(loaded.state.guide, 5);
    assert.equal(loaded.state.coins, state.coins + 1);
});

function device() {
    const files = new Map();
    return { files, read: name => files.get(name) ?? null, write: (name, text) => { files.set(name, text); return true; } };
}
const clock = { seconds: () => NOW, day: () => 11 };

test('when the last save is damaged the one before it is used', () => {
    const disk = device(), session = new Session(book, disk, clock, 'zh');
    session.run((game, now) => game.tap(20, now));
    const before = structuredClone(session.game.state);
    session.run((game, now) => game.tap(20, now));
    disk.files.set('tide-toys.save', disk.files.get('tide-toys.save').slice(0, 90));
    const again = new Session(book, disk, clock, 'zh');
    assert.equal(again.notice, 'restored');
    assert.deepEqual(again.game.state, before);
    // The damaged save must not replace the good copy.
    again.run((game, now) => game.tap(20, now));
    assert.ok('state' in unpack(disk.files.get('tide-toys.spare'), book) && 'state' in unpack(disk.files.get('tide-toys.save'), book));
});

test('a save of a newer game is left alone', () => {
    const disk = device(), session = new Session(book, disk, clock, 'zh');
    session.save();
    const newer = pack({ ...session.game.state, version: 99 });
    disk.files.set('tide-toys.save', newer);
    const older = new Session(book, disk, clock, 'zh');
    assert.equal(older.notice, 'newer');
    older.run((game, now) => game.tap(20, now));
    assert.equal(disk.files.get('tide-toys.save'), newer);
});

const later = (changes = {}) => { const game = start(); Object.assign(game.state, { level: 15, seen: [...game.state.seen, 'basket1', 'bucket1'], ...changes }); return game; };

test('from level 3 on the third customer is a passer-by, and after the story all are', () => {
    const early = start();
    assert.equal(Object.keys(early.state.passers).length, 0);
    const game = later({ orders: [null, null, null] });
    game.settle(NOW);
    assert.equal(game.state.orders[0][0], 'o');
    assert.equal(game.state.orders[2][0], 'p');
    game.state.delivered = book.tables.orders.map(row => row.id);
    game.state.orders = [null, null, null];
    game.settle(NOW);
    assert.ok(game.state.orders.every(id => id[0] === 'p'));
});

test('passers-by want what the player can make, pay for it, and are gone after the delivery', () => {
    const chains = new Set(['gear', 'cloth', 'shell']);
    for (let seed = 1; seed <= 60; seed++) {
        const game = later({ orders: [null, null, null], random: seed, delivered: book.tables.orders.map(row => row.id) });
        game.settle(NOW);
        const people = game.state.orders.map(id => game.order(id).customer);
        assert.equal(new Set(people).size, 3, 'three different people');
        for (const id of game.state.orders) {
            const row = game.order(id);
            assert.ok(row.wants.length >= 1 && row.wants.length <= 2 && new Set(row.wants).size === row.wants.length);
            assert.ok(row.coins >= 5 && row.xp > 0);
            for (const want of row.wants) assert.ok(chains.has(book.row(want).chain) && book.row(want).level >= 3);
        }
    }
    const game = later({ orders: [null, null, null] });
    game.settle(NOW);
    const id = game.state.orders[2], row = game.order(id);
    game.state.cells = game.state.cells.map((_, at) => row.wants[at] ? { item: row.wants[at], sand: 0 } : null);
    const { happened } = game.deliver(2, NOW);
    assert.deepEqual(happened[0].wants, row.wants);
    assert.equal(game.state.passers[id], undefined);
    assert.ok(!game.state.delivered.includes(id));
    assert.notEqual(game.state.orders[2], id);
});

test('every few passers-by one brings a gift, which waits in the box', () => {
    const { festiveEvery, festiveGifts } = book.rules, game = later({ orders: [null, null, null], passerCount: festiveEvery - 1 });
    game.settle(NOW);
    const row = game.order(game.state.orders[2]);
    assert.deepEqual(row.gifts, [festiveGifts[0]]);
    game.state.cells = game.state.cells.map((_, at) => row.wants[at] ? { item: row.wants[at], sand: 0 } : null);
    game.deliver(2, NOW);
    assert.deepEqual(game.state.inbox, [festiveGifts[0]]);
});

test('glue lifts a toy one level, scissors split it, and neither works where it makes no sense', () => {
    const game = board({ 0: 'glue1', 1: 'wood4', 2: 'scissors1', 3: 'paper3', 4: 'glue1', 5: 'gear8', 6: 'scissors1', 7: 'shell1', 8: 'toolbox1' });
    assert.equal(game.move(0, 1).happened[0].type, 'glued');
    assert.equal(game.state.cells[1].item, 'wood5');
    assert.equal(game.state.cells[0], null);
    assert.equal(game.move(2, 3).happened[0].type, 'cut');
    assert.deepEqual([game.state.cells[2].item, game.state.cells[3].item], ['paper2', 'paper2']);
    assert.equal(game.move(4, 5).reason, 'done');
    assert.equal(game.move(6, 7).reason, 'done');
    assert.equal(game.move(4, 8).happened[0].type, 'moved', 'on a tool it only changes places');
});

test('a lucky bag holds toys the player can make; what has no room waits', () => {
    const game = later();
    game.state.cells = game.state.cells.map((_, at) => ({ item: at === 5 ? 'bag1' : at === 20 ? 'toolbox1' : 'gear1', sand: 0 }));
    game.state.cells[6] = null;
    const { happened: [one] } = game.open(5);
    assert.equal(one.items.length + one.waiting, book.rules.bagItems);
    assert.equal(one.waiting, book.rules.bagItems - 2);
    assert.equal(game.state.inbox.length, one.waiting);
    for (const { item } of one.items) assert.ok(['gear', 'cloth', 'shell'].includes(book.row(item).chain));
});

test('a day has different tasks, counts only what happens on it, and comes once', () => {
    const game = later();
    game.state.counters.merge = 500;
    assert.ok(game.begin(50).ok);
    const { tasks } = game.state.daily;
    assert.equal(tasks.length, book.rules.dailyCount);
    assert.equal(new Set(tasks.map(id => book.daily.get(id).counter)).size, tasks.length);
    assert.ok(tasks.every(id => game.today(id) === 0));
    assert.equal(game.begin(50).ok, false);
    assert.equal(game.begin(49).ok, false, 'a clock that was set back brings no second day');
    assert.equal(game.chest().reason, 'items');
    for (const id of tasks) {
        const row = book.daily.get(id);
        assert.equal(game.did(id, NOW).reason, 'items');
        game.state.counters[row.counter] = (game.state.counters[row.counter] ?? 0) + row.goal;
        assert.ok(game.did(id, NOW).ok);
        assert.equal(game.did(id, NOW).reason, 'done');
    }
    assert.ok(game.chest().ok);
    assert.equal(game.chest().reason, 'done');
    assert.ok(game.begin(51).ok);
    assert.equal(game.state.daily.claimed.length, 0);
});

test('rewards of the item book need every item up to theirs', () => {
    const game = later({ seen: ['wood1', 'wood2', 'wood4'] });
    assert.equal(game.find('wood-4').reason, 'items');
    game.state.seen.push('wood3');
    assert.deepEqual(game.findable(), ['wood-4']);
    assert.ok(game.find('wood-4').ok);
    assert.equal(game.find('wood-4').reason, 'done');
});

test('an area opens when the one before is finished', () => {
    const game = later({ level: 26, coins: 1e6 });
    assert.deepEqual(book.tables.areas.map(({ id }) => game.isOpen(id)), [true, false, false]);
    let last;
    for (const row of book.area('harbor')) for (let stage = 0; stage < 3; stage++) last = game.build(row.id, 'coral', NOW);
    assert.ok(last.happened.some(one => one.type === 'finished' && one.area === 'harbor'));
    assert.deepEqual(book.tables.areas.map(({ id }) => game.isOpen(id)), [true, true, false]);
    assert.ok(game.canBuild('juice') && !game.canBuild('windmill'));
});

test('saves of the first version keep everything and can be played on', () => {
    const folder = new URL('saves/', import.meta.url), files = readdirSync(folder);
    assert.equal(files.length, 4);
    for (const file of files) {
        const raw = readFileSync(new URL(file, folder), 'utf8').trim(), before = JSON.parse(raw.slice(8)), { state } = unpack(raw, book);
        assert.equal(before.version, 1);
        assert.equal(state.version, 2);
        for (const [name, value] of Object.entries(before)) if (!['version', 'finishedAt'].includes(name)) assert.deepEqual(state[name], value, `${file}: ${name}`);
        assert.equal(state.finished.harbor ?? 0, before.finishedAt);
        const disk = device();
        disk.files.set('tide-toys.save', raw);
        const session = new Session(book, disk, clock, 'zh');
        assert.equal(session.notice, '');
        assert.ok(session.game.state.orders.every(Boolean), file + ': every place has an order');
        session.save();
        assert.equal(JSON.parse(disk.files.get('tide-toys.save').slice(8)).version, 2);
    }
});

test('a save from the future, after the clock was set back, earns from now on', () => {
    const game = later({ coins: 5000, incomeAt: NOW + 90000, energyAt: NOW + 90000, energy: 10 });
    game.state.stages.boat = 2;
    assert.equal(game.waiting(NOW + 3600), 0);
    game.settle(NOW);
    assert.equal(game.waiting(NOW + 3600), game.income());
    assert.equal(game.energy(NOW + book.rules.energySeconds), 11);
});
