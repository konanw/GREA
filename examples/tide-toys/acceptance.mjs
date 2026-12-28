/**
 * Plays a finished debug build from a new account to the last repair of the coast, with real touches in a Chrome in the background.
 * Then it opens the game again and compares the save, and damages the save to see what the player gets.
 *
 *   python3 examples/tide-toys/build.py --output outputs/tide-toys
 *   node examples/tide-toys/acceptance.mjs --build outputs/tide-toys/project/build/web-mobile --output outputs/tide-toys-acceptance
 *
 * Everything takes about half an hour. Shorter runs:
 *   --only introduction   the introduction and the checks of the save, about a minute
 *   --until harbor        stop when this area is finished
 *   --save <file>         begin with a save, such as those in examples/tide-toys/saves
 *   --steps 300           stop after so many steps
 *
 * What to do next is decided by tools/pilot.mjs. After every step the state of the game has to be the one the rules give for that step.
 */
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { Browser, pause, serve } from './tools/browser.mjs';
import { act, next } from './tools/pilot.mjs';
import { Book, Game, read, tables } from './tools/rules.mjs';

const option = (name, value) => { const at = process.argv.indexOf('--' + name); return at < 0 ? value : process.argv[at + 1]; };
const BUILD = option('build'), OUTPUT = option('output'), SAVE = option('save'), UNTIL = option('until'), STEPS = Number(option('steps', Infinity));
if (!BUILD || !OUTPUT) throw new Error('--build and --output are needed');
const folder = resolve(OUTPUT), profile = join(folder, 'device'), pictures = join(folder, 'screens');
const book = new Book(tables()), guide = read('common/config/guide.json');
const BOARD = 'Canvas/Stage/', WINDOWS = 'Canvas/Windows/';
const report = { steps: {}, touches: 0, shots: [], seconds: 0 };

class Player {
    constructor(site) { this.site = site; }

    async open(page = '') {
        this.browser ??= await Browser.start({ profile });
        await this.browser.open(this.site.url + page);
        // The old page is still there for a moment.
        await this.browser.until(`location.href.endsWith(${JSON.stringify(page)}) && globalThis.tideToys && tideToys.state()`, 40, 'the page').catch(() => {});
        await this.browser.until("globalThis.tideToys && tideToys.scene() === 'Board' && !tideToys.busy()", 40, 'the workbench');
    }

    async close() { await this.browser.close(); this.browser = null; }

    ask(code) { return this.browser.run('tideToys.' + code); }

    async see() { const [state, now] = await this.browser.run('[tideToys.state(), tideToys.now()]'); const game = new Game(book, state); game.now = now; return game; }

    where(path) { return this.ask(`where(${JSON.stringify(path)})`); }

    /** Touch a node as soon as it is there and stands still. */
    async touch(path) {
        const look = () => this.browser.until(`tideToys.where(${JSON.stringify(path)})`, 8, path);
        let point = await look();
        for (const over = this.browser.patience(3); !await over();) { await pause(0.04); const again = await look(); const still = Math.hypot(again.x - point.x, again.y - point.y) < 1; point = again; if (still) break; }
        report.touches++;
        await this.browser.tap(point);
    }

    async cell(index) { return this.ask(`cell(${index})`); }

    async tapCell(index) { report.touches++; await this.browser.tap(await this.cell(index)); }

    async drag(from, to) { report.touches++; await this.browser.drag(from, to, 3, 0.03); }

    async shot(name) { report.shots.push(name); await this.browser.shot(join(pictures, `${String(report.shots.length).padStart(2, '0')}-${name}.png`)); }

    /** Touch something that opens a window. The window for a new level may come up at any moment and is answered first. */
    async window(name, touch = async () => {}) {
        for (const over = this.browser.patience(10); !await over();) {
            const stack = await this.ask('windows()');
            if (stack.at(-1) === name) { await pause(0.35); if ((await this.ask('windows()')).at(-1) === name) return; continue; }
            if (stack.length) { await this.answer(name); continue; }
            await touch();
            await this.browser.until('tideToys.windows().length', 1).catch(() => {});
        }
        throw new Error('window ' + name + ' did not open');
    }

    async shut(name) { await this.browser.until(`!tideToys.windows().includes(${JSON.stringify(name)})`, 8, 'closing ' + name); await pause(0.2); }

    /** Answer windows that open by themselves. */
    async answer(keep = '') {
        for (let top = (await this.ask('windows()')).at(-1); top && top !== keep; top = (await this.ask('windows()')).at(-1)) {
            if (!this.known.has(top)) { this.known.add(top); await pause(0.7); await this.shot('window-' + top); }
            const button = { LevelUp: 'Body/Go', Finish: 'Body/Go', Away: 'Body/Go', Notice: 'Body/Yes' }[top] ?? 'Frame/Close';
            await this.touch(`${WINDOWS}${top}/${button}`);
            await this.shut(top);
        }
    }

    /** Visit an area over the map. */
    async visit(area) {
        await this.go('Pier');
        if (await this.ask('area()') === area) return;
        await this.window('Map', () => this.touch(BOARD + 'Bottom/Map'));
        if (!this.known.has('Map-' + area)) { this.known.add('Map-' + area); await this.shot('map-' + area); }
        await this.touch(`${WINDOWS}Map/Body/${area[0].toUpperCase() + area.slice(1)}/Go`);
        await this.browser.until(`tideToys.scene() === 'Pier' && tideToys.area() === '${area}' && !tideToys.busy() && !tideToys.windows().length`, 15, area);
        await pause(0.8);
        if (!this.known.has(area)) { this.known.add(area); await this.shot('area-' + area); }
    }

    /** Move the clock. A new day brings new tasks, which the game notices within seconds. */
    async ahead(seconds) {
        await this.ask(`ahead(${seconds})`);
        await this.browser.until('tideToys.state().daily.day === tideToys.day()', 12, 'the tasks of the new day');
    }

    async go(name) {
        if (await this.ask('scene()') === name) return;
        await this.answer();
        await this.touch(BOARD + (name === 'Pier' ? 'Bottom/Pier' : 'Bottom/Board'));
        await this.browser.until(`tideToys.scene() === '${name}' && !tideToys.busy()`, 15, name);
    }

    known = new Set();
}

const equal = (left, right) => JSON.stringify(left) === JSON.stringify(right);

/** At midnight the game hands out new tasks by itself, just before a step or just after it. Gives the game for which the state is right. */
function overnight(step, before, have, pick) {
    const { day } = have.state.daily;
    if (day <= before.state.daily.day) return null;
    const goals = [game => { act(game, step, before.now); game.begin(day); }, game => { game.begin(day); act(game, step, before.now); }];
    return goals.map(play => { const game = new Game(book, structuredClone(before.state)); play(game); return game; }).find(game => pick(game.state) === pick(have.state)) ?? null;
}

/** Wait until the state is the one the rules give. Times pass between looking and touching, so they are left out. */
async function expect(player, step, before, stalls = Infinity) {
    let want = new Game(book, structuredClone(before.state));
    const outcome = act(want, step, before.now);
    if (!outcome.ok) throw new Error(`the rules refuse ${JSON.stringify(step)}: ${outcome.reason}`);
    const pick = ({ coins, energy, energyAt, incomeAt, guide, finished, startedAt, storeSlots, bought, version, ...same }) => JSON.stringify({ ...same, finished: Object.keys(finished) });
    const goal = pick(want.state), begun = pick(before.state);
    let have;
    for (const over = player.browser.patience(6); !await over(); await pause(0.01)) {
        if (player.browser.problems.length) break;
        have = await player.see();
        const night = overnight(step, before, have, pick);
        if (night) want = night;
        if (night || pick(have.state) === goal) {
            // Coins may differ by the income of the seconds in between.
            if (Math.abs(have.state.coins - want.state.coins) > 2) throw new Error(`${JSON.stringify(step)}: ${have.state.coins} coins, the rules give ${want.state.coins}`);
            have.happened = outcome.happened;
            return have;
        }
    }
    // Chrome drops a touch when the page stands still for too long; a person would touch again. Only then, and only once, the step is repeated.
    if (['tap', 'move', 'deliver', 'unpack'].includes(step.do) && have && pick(have.state) === begun && (await player.browser.stalls()).length > stalls) {
        (report.repeated ??= []).push(step);
        await perform(player, step, before);
        return expect(player, step, before);
    }
    await player.shot('failed');
    throw new Error(`${JSON.stringify(step)} did not do what the rules say.\n${player.browser.problems.join('\n')}\nwanted ${goal}\nfound  ${have && pick(have.state)}`);
}

/** Do on the screen what the pilot decided. */
async function perform(player, step, game) {
    if (!['build', 'collect', 'find'].includes(step.do)) await player.go('Board');
    switch (step.do) {
        case 'tap': await player.tapCell(step.cell); break;
        case 'move': await player.drag(await player.cell(step.from), await player.cell(step.to)); break;
        case 'deliver': await player.touch(`${BOARD}Orders/Order${step.place + 1}/Body/Deliver`); break;
        case 'unpack': await player.touch(BOARD + 'Bottom/Gift'); break;
        case 'use': case 'sell': await player.tapCell(step.cell); await player.touch(BOARD + 'Bottom/Info/Use'); break;
        case 'open': await player.tapCell(step.cell); await pause(0.05); await player.tapCell(step.cell); break;
        case 'did': case 'chest': {
            await player.window('Quests', () => player.touch(BOARD + 'Bottom/Quests'));
            if (!await player.where(WINDOWS + 'Quests/Body/Today/Rest')) await player.touch(WINDOWS + 'Quests/Body/Tabs/Today');
            if (step.do === 'chest') await player.touch(WINDOWS + 'Quests/Body/Today/Chest/Go');
            else await player.touch(`${WINDOWS}Quests/Body/Today/List/${game.state.daily.tasks.indexOf(step.task)}/Go`);
            await pause(0.1);
            if (!player.known.has('Quests-' + step.do)) { player.known.add('Quests-' + step.do); await player.shot('tasks-' + step.do); }
            await player.touch(WINDOWS + 'Quests/Frame/Close'); await player.shut('Quests');
            break;
        }
        case 'find':
            // The book opens at the page that has a reward.
            await player.go('Pier');
            await player.window('Book', () => player.touch(BOARD + 'Bottom/Book'));
            await player.touch(WINDOWS + 'Book/Body/Prize/Go'); await pause(0.15);
            if (!player.known.has('Book')) { player.known.add('Book'); await player.shot('window-Book'); }
            await player.touch(WINDOWS + 'Book/Frame/Close'); await player.shut('Book');
            break;
        case 'keep': await player.drag(await player.cell(step.cell), await player.where(BOARD + 'Bottom/Store')); break;
        case 'fetch':
            await player.window('Store', () => player.touch(BOARD + 'Bottom/Store'));
            await player.touch(`${WINDOWS}Store/Body/Shelf/${step.slot}`); await pause(0.05);
            await player.touch(WINDOWS + 'Store/Frame/Close'); await player.shut('Store');
            break;
        case 'claim':
            // Rows that can be claimed stand first, in the order of the table.
            await player.window('Quests', () => player.touch(BOARD + 'Bottom/Quests'));
            if (!player.known.has('Quests')) { player.known.add('Quests'); await player.shot('window-Quests'); }
            if (!await player.where(WINDOWS + 'Quests/Body/Long/Scroll')) await player.touch(WINDOWS + 'Quests/Body/Tabs/Long');
            await player.touch(WINDOWS + 'Quests/Body/Long/Scroll/View/List/0/Go'); await pause(0.05);
            await player.touch(WINDOWS + 'Quests/Frame/Close'); await player.shut('Quests');
            break;
        case 'build': {
            await player.visit(book.building.get(step.building).area);
            const name = step.building[0].toUpperCase() + step.building.slice(1), stage = game.stage(step.building);
            await player.window('Build', () => player.touch(`${BOARD}Scenery/Area/${name}/Sign`));
            if (stage === 2) { await player.touch(`${WINDOWS}Build/Body/Styles/${step.style}`); await pause(0.1); }
            if (step.building === 'boat') await player.shot(`build-boat-${stage + 1}`);
            await player.touch(WINDOWS + 'Build/Body/Go');
            break;
        }
    }
}

async function introduction(player) {
    await player.browser.until('tideToys.guide()', 8, 'the introduction');
    for (;;) {
        const at = (await player.see()).state.guide, step = guide[at];
        if (!step) break;
        await player.browser.until('tideToys.guide() && !tideToys.busy()', 12, `step ${at} of the introduction`);
        await pause(0.45);
        await player.shot(`introduction-${at}`);
        const { state } = await player.see(), find = item => state.cells.map((cell, index) => cell && !cell.sand && cell.item === item ? index : -1).filter(index => index >= 0);
        // A touch beside the hole must do nothing.
        if (step.target === 'source') { await player.browser.tap(await player.where(BOARD + 'Bottom/Quests')); await pause(0.2); if ((await player.ask('windows()')).length) throw new Error('the introduction let a touch through'); }
        switch (step.target) {
            case 'source': await player.tapCell(find('toolbox1')[0]); break;
            case 'pair': { const [a, b] = find('gear1'); await player.drag(await player.cell(a), await player.cell(b)); break; }
            case 'order': await player.touch(BOARD + 'Orders/Order1/Body/Deliver'); break;
            case 'pier': await player.touch(BOARD + 'Bottom/Pier'); break;
            case 'site': await player.touch(BOARD + 'Scenery/Area/Boat/Sign'); break;
            case 'build': await player.touch(WINDOWS + 'Build/Body/Go'); break;
            case 'board': await player.touch(BOARD + 'Bottom/Board'); break;
            case 'gift': await player.touch(BOARD + 'Bottom/Gift'); break;
            case 'boxes': { const [a, b] = find('toolbox1'); await player.drag(await player.cell(a), await player.cell(b)); break; }
            default: await player.browser.tap({ x: 180, y: 320 });
        }
        await player.browser.until(`tideToys.state().guide > ${at}`, 12, `the end of step ${at}`);
    }
    await pause(0.5);
    if (await player.ask('guide()')) throw new Error('the introduction did not end');
}

async function campaign(player) {
    let count = 0, waits = 0;
    const milestones = new Set([10, 40, 100, 200, 300, 400]);
    for (let game = await player.see(); !(UNTIL ? game.finished(UNTIL) : game.finished()) && count < STEPS; game = await player.see()) {
        await player.answer();
        const step = next(game, game.now, { collect: false });
        if (!step) {
            if (++waits > 400) throw new Error('the pilot waits for ever');
            if (waits === 1) { // Out of energy: the first time, buy some.
                await player.go('Board');
                const source = game.state.cells.findIndex(cell => cell && !cell.sand && book.row(cell.item).drops);
                await player.window('Energy', () => player.tapCell(source)); await player.shot('window-Energy');
                if (game.state.coins >= game.energyPrice(await player.ask('day()'))) { await player.touch(WINDOWS + 'Energy/Body/Buy'); await player.browser.until(`tideToys.state().energy > ${game.energy(game.now)}`, 5, 'the bought energy'); }
                await player.touch(WINDOWS + 'Energy/Frame/Close'); await player.shut('Energy');
                continue;
            }
            await player.ahead(4 * 3600);
            await player.go('Pier');
            await player.browser.until(`tideToys.where('${BOARD}PursePlace/Purse')`, 5, 'the purse');
            if (waits === 2) await player.shot('pier-income');
            const { coins } = (await player.see()).state;
            await player.touch(BOARD + 'PursePlace/Purse');
            await player.browser.until(`tideToys.state().coins > ${coins}`, 5, 'the income');
            continue;
        }
        const stalls = (await player.browser.stalls()).length;
        await perform(player, step, game);
        const after = await expect(player, step, game, stalls);
        count++;
        report.steps[step.do] = (report.steps[step.do] ?? 0) + 1;
        if (step.do === 'build') {
            if (after.stage(step.building) === 3) { await pause(1.6); await player.shot('finished-' + step.building); }
            await player.browser.until('!tideToys.busy()', 12, 'the end of the building work');
            await pause(0.3);
        }
        // The window for the new level comes a moment later; what is touched until then would land on it.
        if (after.happened.some(one => one.type === 'levelled')) { await player.browser.until("tideToys.windows().includes('LevelUp')", 6, 'the window for the new level'); await player.answer(); }
        if (step.do === 'deliver') for (const mark of milestones) if (after.count('deliver') >= mark) { milestones.delete(mark); await pause(1.2); await player.shot(`orders-${mark}`); }
    }
    await pause(1);
    await player.answer();
    return { count, waits };
}

const begun = Date.now();
rmSync(folder, { recursive: true, force: true });
mkdirSync(pictures, { recursive: true });
const site = await serve(resolve(BUILD));
const player = new Player(site);
try {
    if (!SAVE) await player.open();
    if (SAVE) {
        const old = readFileSync(SAVE, 'utf8').trim();
        await player.open();
        await player.browser.run(`localStorage.setItem('tide-toys.save', ${JSON.stringify(old)}); localStorage.removeItem('tide-toys.spare')`);
        await player.open('?old');
        const before = JSON.parse(old.slice(8)), { state } = await player.see(), same = ['cells', 'store', 'coins', 'xp', 'level', 'delivered', 'stages', 'styles', 'claimed', 'seen'];
        // Nothing of an old save may be lost; level and coins may only grow.
        for (const name of same) if (!equal(before[name], state[name])) throw new Error(`${name} of the old save changed: ${JSON.stringify(before[name])} became ${JSON.stringify(state[name])}`);
        report.oldSave = { file: SAVE, version: before.version, now: state.version, delivered: before.delivered.length };
        await pause(0.8); await player.shot('old-save'); await player.answer();
    }
    if ((await player.see()).state.guide < guide.length) { await introduction(player); console.log('introduction done'); }
    if (option('only') !== 'introduction') Object.assign(report, await campaign(player));
    await player.go('Pier'); await pause(1); await player.shot('end');
    const end = (await player.see()).state;
    report.end = { orders: end.counters.deliver, story: end.delivered.length, passers: end.passerCount, stages: end.stages, level: end.level, coins: end.coins, merges: end.counters.merge, day: end.daily.day };
    console.log(`${report.count ?? 0} steps after the introduction, ${end.counters.deliver} orders`);
    report.stalls = await player.browser.stalls();
    await player.close();

    await player.open();
    const seen = await player.see(), again = seen.state;
    // The run has moved the clock forward and the restart sets it back: times that now lie ahead are mended by the game.
    for (const name of ['incomeAt', 'energyAt']) end[name] = Math.min(end[name], again[name] <= seen.now ? again[name] : end[name]);
    if (!equal(again, end)) throw new Error(`the save changed over a restart\nbefore ${JSON.stringify(end)}\nafter  ${JSON.stringify(again)}`);
    report.restart = 'equal';
    await pause(0.6); await player.shot('restart');

    // A save that was cut off: the copy from one step earlier has to take over.
    await player.browser.run("localStorage.setItem('tide-toys.save', localStorage.getItem('tide-toys.save').slice(0, 400))");
    await player.open('?damaged');
    await player.window('Notice'); await pause(0.5); await player.shot('save-restored');
    const restored = (await player.see()).state;
    // The copy is one step older, and that step may have been a delivery.
    if (![0, 1].includes(end.counters.deliver - restored.counters.deliver)) throw new Error('the copy of the save was not used');
    await player.browser.run("for (const name of ['save', 'spare']) localStorage.setItem('tide-toys.' + name, 'x')");
    await player.open('?lost');
    await player.window('Notice'); await pause(0.5); await player.shot('save-lost');
    if ((await player.see()).state.counters.deliver) throw new Error('a new game was expected');
    report.damaged = 'handled';
    if (player.browser.problems.length) throw new Error('the game reported problems:\n' + player.browser.problems.join('\n'));
    report.status = 'passed';
} catch (error) {
    report.status = 'failed';
    report.error = error.message;
    process.exitCode = 1;
    report.stalls = await player.browser.stalls();
    await player.shot('stopped').catch(() => {});
} finally {
    report.seconds = Math.round((Date.now() - begun) / 1000);
    await player.close().catch(() => {});
    site.close();
    writeFileSync(join(folder, 'report.json'), JSON.stringify(report, null, 2) + '\n');
    console.log(JSON.stringify({ ...report, shots: report.shots.length }, null, 2).slice(0, 4000));
}
