/** A simple but sensible player. Says what to do next; the campaign carries it out in the rules, the acceptance run on the screen. */

const rank = (book, item) => book.row(item).level;

/** The next step, or null when the player can only wait for energy. Income is only collected on the way when collect is off. */
export function next(game, now, { collect = true, day = 0 } = {}) {
    if (day > game.state.daily.day) return { do: 'begin', day };
    const { state, book } = game;
    const cells = state.cells.map((cell, at) => cell && !cell.sand ? { at, item: cell.item, row: book.row(cell.item) } : null).filter(Boolean);
    const ready = state.orders.findIndex((_, place) => game.ready(place));
    if (ready >= 0) return { do: 'deliver', place: ready };
    const quest = book.tables.quests.find(row => !state.claimed.includes(row.id) && game.questDone(row.id));
    if (quest) return { do: 'claim', quest: quest.id };
    const task = state.daily.tasks.find(id => !state.daily.claimed.includes(id) && game.todayDone(id));
    if (task) return { do: 'did', task };
    if (state.daily.tasks.length && !state.daily.chest && state.daily.claimed.length === state.daily.tasks.length) return { do: 'chest' };
    const [reward] = game.findable();
    if (reward) return { do: 'find', reward };
    const site = book.tables.buildings.filter(row => game.canBuild(row.id)).sort((a, b) => game.nextStage(a.id).cost - game.nextStage(b.id).cost)[0];
    if (site && state.coins >= game.nextStage(site.id).cost) return { do: 'build', building: site.id, style: site.styles[state.delivered.length % site.styles.length] };
    const free = state.cells.filter(cell => !cell).length;
    if (state.inbox.length && free) return { do: 'unpack' };
    if (collect && game.waiting(now) >= Math.max(10, game.income() * 2)) return { do: 'collect' };

    // Merge what is there twice, unless an order wants exactly these two.
    const wants = state.orders.flatMap(id => id ? game.order(id).wants : []);
    const higher = item => wants.some(want => book.row(want).chain === book.row(item).chain && rank(book, want) > rank(book, item));
    const pairs = [];
    for (const one of cells) for (const two of cells) {
        if (one.at === two.at || one.item !== two.item || !book.next(one.item)) continue;
        const have = cells.filter(cell => cell.item === one.item).length, kept = wants.filter(want => want === one.item).length;
        if (have - 2 < kept && !(kept && higher(one.item) && have > kept + 1)) continue;
        const sand = game.neighbours(two.at).filter(at => state.cells[at]?.sand).length;
        pairs.push({ from: one.at, to: two.at, worth: sand * 10 - rank(book, one.item) });
    }
    if (pairs.length) { const best = pairs.sort((a, b) => b.worth - a.worth)[0]; return { do: 'move', from: best.from, to: best.to }; }
    const bag = cells.find(cell => cell.row.kind === 'bag');
    if (bag && free >= 2) return { do: 'open', cell: bag.at };
    // Glue goes on the best toy that then is what an order wants, or on any good one when the bench gets full.
    const glue = cells.find(cell => cell.row.kind === 'glue');
    if (glue) {
        const toys = cells.filter(cell => cell.row.kind === 'toy' && book.next(cell.item)).sort((a, b) => b.row.level - a.row.level);
        const best = toys.find(cell => cell.row.level >= 4 && wants.includes(book.next(cell.item)) && !cells.some(one => one.item === book.next(cell.item))) ?? (free < 4 ? toys[0] : null);
        if (best) return { do: 'move', from: glue.at, to: best.at };
    }
    // Scissors take apart what is one level above something that is wanted; when nothing is, they are sold.
    const scissors = cells.find(cell => cell.row.kind === 'scissors');
    if (scissors) {
        const large = cells.find(cell => cell.row.kind === 'toy' && cell.row.level > 1 && !wants.includes(cell.item) && wants.includes(book.chain(cell.row.chain)[cell.row.level - 2].id) && !cells.some(one => one.item === book.chain(cell.row.chain)[cell.row.level - 2].id));
        if (large) return { do: 'move', from: scissors.at, to: large.at };
        if (free < 8) return { do: 'sell', cell: scissors.at };
    }
    const pile = cells.find(cell => cell.row.kind === 'coins');
    if (pile) return { do: 'use', cell: pile.at };
    const energy = game.energy(now), snack = cells.filter(cell => cell.row.kind === 'snack').sort((a, b) => b.row.level - a.row.level)[0];
    if (snack && (energy < 1 || free < 3)) return { do: 'use', cell: snack.at };

    if (!free) {
        const odd = cells.find(cell => ['scissors', 'glue', 'bag'].includes(cell.row.kind));
        if (odd && state.store.length < state.storeSlots) return { do: 'keep', cell: odd.at };
        const spare = cells.filter(cell => cell.row.kind === 'toy' && !wants.includes(cell.item)).sort((a, b) => Number(higher(a.item)) - Number(higher(b.item)) || a.row.level - b.row.level)[0]
            ?? cells.filter(cell => cell.row.kind === 'toy').sort((a, b) => a.row.level - b.row.level)[0];
        if (!spare) return null;
        return state.store.length < state.storeSlots && spare.row.level > 2 ? { do: 'keep', cell: spare.at } : { do: 'sell', cell: spare.at };
    }
    const lost = state.store.findIndex(item => wants.includes(item) || ['glue', 'bag'].includes(book.row(item).kind) && free > 6 || cells.some(cell => cell.item === item));
    if (lost >= 0 && free > 2) return { do: 'fetch', slot: lost };
    if (energy < 1) return null;

    // Work for the order that is nearest to done.
    const missing = state.orders.filter(Boolean).map(id => {
        const lack = game.order(id).wants.map(want => {
            const row = book.row(want), goal = 2 ** (row.level - 1);
            const have = cells.filter(cell => cell.row.chain === row.chain && cell.row.level <= row.level).reduce((sum, cell) => sum + 2 ** (cell.row.level - 1), 0);
            return { chain: row.chain, lack: cells.some(cell => cell.item === want) ? 0 : Math.max(1, goal - have) };
        }).filter(one => one.lack);
        return { lack, sum: lack.reduce((sum, one) => sum + one.lack, 0) };
    }).sort((a, b) => a.sum - b.sum);
    for (const { lack } of missing) for (const { chain } of lack) {
        const source = cells.filter(cell => cell.row.chain === book.sourceOf(chain)).sort((a, b) => b.row.level - a.row.level)[0];
        if (source) return { do: 'tap', cell: source.at };
    }
    const any = cells.find(cell => cell.row.drops);
    return any && !missing.length ? null : any ? { do: 'tap', cell: any.at } : null;
}

/** Carry a step out in the rules. */
export function act(game, step, now, day = 0) {
    switch (step.do) {
        case 'deliver': return game.deliver(step.place, now);
        case 'begin': return game.begin(step.day);
        case 'did': return game.did(step.task, now);
        case 'chest': return game.chest();
        case 'find': return game.find(step.reward);
        case 'open': return game.open(step.cell);
        case 'claim': return game.claim(step.quest, now);
        case 'build': return game.build(step.building, step.style, now);
        case 'unpack': return game.unpack();
        case 'collect': return game.collect(now);
        case 'move': return game.move(step.from, step.to);
        case 'use': return game.use(step.cell, now);
        case 'keep': return game.keep(step.cell);
        case 'sell': return game.sell(step.cell);
        case 'fetch': return game.fetch(step.slot);
        case 'tap': return game.tap(step.cell, now);
        case 'refill': return game.refill(day, now);
    }
    throw new Error('unknown step ' + step.do);
}
