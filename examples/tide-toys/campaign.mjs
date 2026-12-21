/**
 * Plays part 1 from an empty account with many simulated players and prints how it goes. Uses the rules and tables of the game itself.
 *   node examples/tide-toys/campaign.mjs [--players 1000] [--json]
 */
import { Book, Game, mistakes, tables } from './tools/rules.mjs';
import { act, next } from './tools/pilot.mjs';

const option = (name, value) => { const at = process.argv.indexOf('--' + name); return at < 0 ? value : process.argv[at + 1]; };
/** Seconds of play each step takes a person. */
const SECONDS = { tap: 0.9, move: 1.5, deliver: 4, build: 14, claim: 5, unpack: 1.5, collect: 3, use: 1.5, keep: 2, sell: 2, fetch: 3 };
/** Hours of the day at which a player opens the game. */
const VISITS = [8, 12.5, 18, 20.5, 22.5];
const DAY = 86400;

export function play(book, seed) {
    const start = 20000 * DAY + VISITS[0] * 3600;
    let now = start, active = 0, visits = 1, energy = 0, last = 0, steps = 0;
    let idle = 0;
    const game = Game.start(book, now, seed), gaps = [], built = [], sold = [];
    while (!game.finished() || game.state.delivered.length < book.tables.orders.length) {
        if (++steps > 40000) return { stuck: game.state };
        // There must always be something to work for.
        if (!game.state.orders.some(Boolean) && game.state.delivered.length < book.tables.orders.length) idle++;
        const step = next(game, now);
        if (!step) {
            if (game.energy(now) >= 1 && !game.state.orders.some(Boolean) && game.income() === 0) return { stuck: game.state };
            const hour = (now % DAY) / 3600, later = VISITS.find(visit => visit > hour + 0.02);
            now = Math.floor(now / DAY) * DAY + (later ?? VISITS[0] + 24) * 3600;
            visits++;
            if (visits > 200) return { stuck: game.state };
            continue;
        }
        const outcome = act(game, step, now);
        if (!outcome.ok) throw new Error(`the pilot chose ${JSON.stringify(step)}: ${outcome.reason}`);
        const jitter = 0.8 + ((seed * 7919 + steps * 104729) % 1000) / 2500;
        active += SECONDS[step.do] * jitter;
        now += SECONDS[step.do] * jitter;
        if (step.do === 'tap') energy++;
        if (step.do === 'sell') sold.push(1);
        if (step.do === 'deliver') { gaps.push(active - last); last = active; }
        if (step.do === 'build') built.push(active / 60);
    }
    return { hours: (now - start) / 3600, minutes: active / 60, visits, energy, gap: Math.max(...gaps) / 60, gaps, built, idle, sold: sold.length, coins: game.state.coins, level: game.state.level };
}

export function campaign(players) {
    const all = tables(), found = mistakes(all);
    if (found.length) throw new Error(found.join('\n'));
    const book = new Book(all), runs = Array.from({ length: players }, (_, seed) => play(book, seed + 1));
    const stuck = runs.filter(run => run.stuck), done = runs.filter(run => !run.stuck);
    const spread = pick => { const sorted = done.map(pick).sort((a, b) => a - b); return [.1, .5, .9].map(part => Math.round(sorted[Math.floor(part * sorted.length)] * 10) / 10); };
    if (!done.length) return { players, stuck: stuck.length, example: stuck[0].stuck };
    return {
        players, stuck: stuck.length, withoutOrders: done.filter(run => run.idle).length, example: stuck[0]?.stuck, minutes: spread(run => run.minutes), hours: spread(run => run.hours), visits: spread(run => run.visits),
        energy: spread(run => run.energy), longestGapMinutes: spread(run => run.gap), sold: spread(run => run.sold), coinsLeft: spread(run => run.coins), level: spread(run => run.level),
        gapByOrder: done[0].gaps.map((_, at) => Math.round(done.reduce((sum, run) => sum + run.gaps[at], 0) / done.length)),
        builtAtMinute: done[0].built.map((_, at) => Math.round(done.reduce((sum, run) => sum + run.built[at], 0) / done.length)),
    };
}

if (import.meta.filename === process.argv[1]) {
    const result = campaign(Number(option('players', 1000)));
    if (process.argv.includes('--json')) console.log(JSON.stringify(result));
    else {
        console.log(`${result.players} players, ${result.stuck} stuck, ${result.withoutOrders} without an order at some time. The numbers are for the 10th, 50th and 90th of 100 players.`);
        for (const [name, value] of Object.entries(result)) if (Array.isArray(value)) console.log(name.padEnd(18), value.join('  '));
    }
    if (result.stuck) console.error(JSON.stringify(result.example));
    if (result.stuck || result.withoutOrders) process.exitCode = 1;
}
