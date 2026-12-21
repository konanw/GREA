/** Tests of the rules and the save. node --test examples/tide-toys/rules.test.mjs */
import assert from 'node:assert/strict';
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
    game.deliver(0, NOW); game.sell(20); game.sell(0); game.use(20, NOW); game.fetch(0); game.unpack(); game.widen(); game.move(0, 20); game.move(20, 0); game.claim('merge-10', NOW); game.collect(NOW); game.refill(1, NOW);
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
    const { state } = start(), old = { ...state };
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
