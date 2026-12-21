/**
 * Plays from an empty account with many simulated players and prints how it goes. Uses the rules and tables of the game itself.
 *   node examples/tide-toys/campaign.mjs [--players 1000] [--save examples/tide-toys/saves/phase-1-middle.txt] [--json]
 */
import { readFileSync } from 'node:fs';
import { Book, Game, mistakes, tables, unpack } from './tools/rules.mjs';
import { act, next } from './tools/pilot.mjs';

const option = (name, value) => { const at = process.argv.indexOf('--' + name); return at < 0 ? value : process.argv[at + 1]; };
/** Seconds of play each step takes a person. */
const SECONDS = { tap: 0.9, move: 1.5, deliver: 4, build: 14, claim: 5, unpack: 1.5, collect: 3, use: 1.5, open: 3, keep: 2, sell: 2, fetch: 3, begin: 0, did: 4, chest: 4, find: 4 };
/** Hours of the day at which a player opens the game. */
const VISITS = [8, 12.5, 18, 20.5, 22.5];
const DAY = 86400, FIRST = 20000;

/** One player until the whole coast is finished. What happened is given for each area. */
export function play(book, seed, save = null) {
    const start = FIRST * DAY + VISITS[0] * 3600, areas = book.tables.areas.map(row => row.id);
    let now = start, active = 0, last = 0, steps = 0, idle = 0, energy = 0;
    const game = save ? new Game(book, structuredClone(save)) : Game.start(book, now, seed);
    if (save) { Object.assign(game.state, { random: seed, energyAt: now, incomeAt: now }); game.settle(now); }
    const parts = areas.map(() => ({ gaps: [], minutes: 0, energy: 0, days: 0, orders: 0, sold: 0 }));
    let part = Math.max(0, areas.findIndex(area => !game.finished(area))), visits = 1;
    const began = part;
    while (!game.finished()) {
        if (++steps > 200000 || visits > 600) return { stuck: game.state };
        // There must always be something to work for.
        if (!game.state.orders.some(Boolean)) idle++;
        const day = Math.floor(now / DAY), step = next(game, now, { day });
        if (!step) {
            const hour = (now % DAY) / 3600, later = VISITS.find(visit => visit > hour + 0.02);
            now = Math.floor(now / DAY) * DAY + (later ?? VISITS[0] + 24) * 3600;
            visits++;
            continue;
        }
        const outcome = act(game, step, now);
        if (!outcome.ok) throw new Error(`the pilot chose ${JSON.stringify(step)}: ${outcome.reason}`);
        const seconds = SECONDS[step.do] * (0.8 + ((seed * 7919 + steps * 104729) % 1000) / 2500), here = parts[part];
        active += seconds;
        now += seconds;
        here.minutes += seconds / 60;
        if (step.do === 'tap') { here.energy++; energy++; }
        if (step.do === 'sell') here.sold++;
        if (step.do === 'deliver') { here.gaps.push(active - last); last = active; here.orders++; }
        if (outcome.happened.some(one => one.type === 'finished')) { here.days = (now - start) / DAY; part++; }
    }
    return { parts: parts.slice(began), areas: areas.slice(began), idle, visits, days: (now - start) / DAY, minutes: active / 60, energy, coins: game.state.coins, level: game.state.level };
}

export function campaign(players, save = null) {
    const all = tables(), found = mistakes(all);
    if (found.length) throw new Error(found.join('\n'));
    const book = new Book(all), runs = Array.from({ length: players }, (_, seed) => play(book, seed + 1, save));
    const stuck = runs.filter(run => run.stuck), done = runs.filter(run => !run.stuck);
    const spread = values => { const sorted = values.sort((a, b) => a - b); return [.1, .5, .9].map(part => Math.round(sorted[Math.floor(part * sorted.length)] * 10) / 10); };
    if (!done.length) return { players, stuck: stuck.length, example: stuck[0].stuck };
    return {
        players, stuck: stuck.length, withoutOrders: done.filter(run => run.idle).length, example: stuck[0]?.stuck,
        days: spread(done.map(run => run.days)), minutes: spread(done.map(run => run.minutes)), coinsLeft: spread(done.map(run => run.coins)), level: spread(done.map(run => run.level)),
        areas: done[0].areas.map((id, at) => {
            const parts = done.map(run => run.parts[at]);
            return {
                id, finishedOnDay: spread(parts.map(one => one.days)), minutes: spread(parts.map(one => one.minutes)), energy: spread(parts.map(one => one.energy)), orders: spread(parts.map(one => one.orders)), sold: spread(parts.map(one => one.sold)),
                longestGapMinutes: spread(parts.map(one => Math.max(...one.gaps) / 60)),
                // Of all waits between two deliveries, and of all players, the share that is over three minutes.
                gapsOver3: Math.round(parts.reduce((sum, one) => sum + one.gaps.filter(gap => gap > 180).length, 0) / parts.reduce((sum, one) => sum + one.gaps.length, 0) * 1000) / 10,
                playersOver3: Math.round(parts.filter(one => one.gaps.some(gap => gap > 180)).length / parts.length * 100),
            };
        }),
    };
}

if (import.meta.filename === process.argv[1]) {
    const file = option('save'), loaded = file ? unpack(readFileSync(file, 'utf8').trim(), new Book(tables())) : null;
    if (loaded && !loaded.state) throw new Error('the save cannot be read: ' + loaded.problem);
    const result = campaign(Number(option('players', 1000)), loaded?.state ?? null);
    if (process.argv.includes('--json')) console.log(JSON.stringify(result));
    else {
        console.log(`${result.players} players, ${result.stuck} stuck, ${result.withoutOrders} without an order at some time. Three numbers are the 10th, 50th and 90th of 100 players.`);
        for (const name of ['days', 'minutes', 'coinsLeft', 'level']) console.log(name.padEnd(18), result[name]?.join('  '));
        for (const { id, ...area } of result.areas ?? []) { console.log(id); for (const [name, value] of Object.entries(area)) console.log('  ' + name.padEnd(18), Array.isArray(value) ? value.join('  ') : value + ' %'); }
    }
    if (result.stuck) console.error(JSON.stringify(result.example));
    if (result.stuck || result.withoutOrders) process.exitCode = 1;
}
