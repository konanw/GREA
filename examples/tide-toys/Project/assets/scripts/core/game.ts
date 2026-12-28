import { roll } from './random';
import { VERSION } from './state';
import type { Cell, State } from './state';
import type { Book, Counter, OrderRow, StageRow } from './tables';

/** What happened, in order. The screen shows these; the rules never wait for the screen. */
export type Happening =
    | { type: 'made'; cell: number; item: string; from: number }          // a source handed out an item
    | { type: 'moved'; from: number; to: number; swapped: boolean }
    | { type: 'merged'; from: number; to: number; item: string; level: number; first: boolean }
    | { type: 'dug'; cell: number; left: number; item: string }           // sand went away; left 0 frees the item
    | { type: 'used'; cell: number; item: string; coins: number; energy: number }
    | { type: 'glued'; from: number; to: number; item: string; level: number; first: boolean }
    | { type: 'cut'; from: number; to: number; item: string }
    | { type: 'opened'; cell: number; items: { cell: number; item: string }[]; waiting: number }  // a bag; what found no cell waits with the gifts
    | { type: 'sold'; cell: number; item: string; coins: number }
    | { type: 'stored'; cell: number; slot: number; item: string }
    | { type: 'placed'; cell: number; item: string; origin: 'inbox' | 'store' }
    | { type: 'delivered'; place: number; order: string; wants: string[]; cells: number[]; coins: number; xp: number; gifts: string[] }
    | { type: 'ordered'; place: number; order: string }
    | { type: 'levelled'; level: number; coins: number; energy: number; gifts: string[] }
    | { type: 'built'; building: string; stage: number; style: string; gifts: string[]; coins: number }
    | { type: 'collected'; coins: number }
    | { type: 'claimed'; quest: string; coins: number; energy: number; gifts: string[] }
    | { type: 'refilled'; energy: number; coins: number }
    | { type: 'widened'; slots: number; coins: number }
    | { type: 'today'; tasks: string[] }
    | { type: 'did'; task: string; coins: number; energy: number }
    | { type: 'chest'; coins: number; gifts: string[] }
    | { type: 'found'; reward: string; coins: number; gifts: string[] }
    | { type: 'finished'; area: string };

export type Refusal = 'nothing' | 'sand' | 'energy' | 'full' | 'coins' | 'level' | 'items' | 'limit' | 'done' | 'fixed';

export interface Outcome { ok: boolean; reason?: Refusal; happened: Happening[] }

const no = (reason: Refusal): Outcome => ({ ok: false, reason, happened: [] });
const yes = (happened: Happening[]): Outcome => ({ ok: true, happened });

/**
 * The whole game. A command changes the state at once and says what happened; a refused command changes nothing.
 * Times are seconds since 1970 and come from the caller.
 */
export class Game {
    readonly book: Book;
    state: State;

    constructor(book: Book, state: State) { this.book = book; this.state = state; }

    static start(book: Book, now: number, seed: number): Game {
        const { rules } = book, buried = [...rules.buried];
        const cells: Cell[] = Array.from(rules.ground.join('')).map(mark => mark === '.' ? null : { item: buried.shift()!, sand: Number(mark) });
        for (const one of rules.start) cells[one.cell] = { item: one.item, sand: 0 };
        const game = new Game(book, {
            version: VERSION, random: seed | 0, cells, inbox: [], store: [], storeSlots: rules.storeSlots, coins: rules.coins,
            energy: rules.energyCap, energyAt: now, xp: 0, level: 1, orders: Array(rules.openOrders).fill(null), delivered: [],
            stages: {}, styles: {}, incomeAt: now, bought: { day: 0, times: 0 }, counters: {}, claimed: [],
            seen: rules.start.map(one => one.item), guide: 0, startedAt: now,
            passers: {}, passerCount: 0, daily: { day: 0, from: {}, tasks: [], claimed: [], chest: false }, collected: [], finished: {},
        });
        game.fillOrders([]);
        return game;
    }

    // Reading

    /** Energy at this moment; the state itself is brought up to date by commands. */
    energy(now: number): number {
        const { energyCap, energySeconds } = this.book.rules, { energy, energyAt } = this.state;
        return energy >= energyCap ? energy : Math.min(energyCap, energy + Math.max(0, Math.floor((now - energyAt) / energySeconds)));
    }

    /** Seconds until the next point, or 0 when full. */
    nextEnergy(now: number): number {
        const { energyCap, energySeconds } = this.book.rules;
        if (this.energy(now) >= energyCap) return 0;
        const passed = Math.max(0, now - this.state.energyAt) % energySeconds;
        return Math.ceil(energySeconds - passed);
    }

    /** Coins per hour of all repaired buildings. */
    income(): number {
        let sum = 0;
        for (const row of this.book.tables.buildings) row.stages.slice(0, this.stage(row.id)).forEach(stage => sum += stage.income);
        return sum;
    }

    waiting(now: number): number {
        const hours = Math.min(this.book.rules.incomeCapHours, Math.max(0, now - this.state.incomeAt) / 3600);
        return Math.floor(hours * this.income());
    }

    stage(building: string): number { return this.state.stages[building] ?? 0; }

    nextStage(building: string): StageRow | null { return this.book.building.get(building)?.stages[this.stage(building)] ?? null; }

    count(counter: Counter): number { return this.state.counters[counter] ?? 0; }

    /** Cells that hold what the order at this place wants, or null while something is missing. */
    ready(place: number): number[] | null {
        const id = this.state.orders[place];
        if (!id) return null;
        const cells: number[] = [];
        for (const want of this.order(id).wants) {
            const cell = this.state.cells.findIndex((one, at) => one && !one.sand && one.item === want && !cells.includes(at));
            if (cell < 0) return null;
            cells.push(cell);
        }
        return cells;
    }

    /** Items the open orders still ask for. */
    wanted(): Set<string> {
        const wants = new Set<string>();
        for (const id of this.state.orders) if (id) this.order(id).wants.forEach(want => wants.add(want));
        return wants;
    }

    free(): number { return this.state.cells.findIndex(cell => !cell); }

    questDone(id: string): boolean { const row = this.book.quest.get(id)!; return this.count(row.counter) >= row.goal; }

    /** Whether all buildings of an area, or of the whole coast, are finished. */
    finished(area?: string): boolean { return this.book.tables.buildings.every(row => area !== undefined && row.area !== area || this.stage(row.id) >= row.stages.length); }

    /** An area opens when the one before it is finished. */
    isOpen(area: string): boolean {
        const { areas } = this.book.tables, at = areas.findIndex(row => row.id === area);
        return at === 0 || at > 0 && this.finished(areas[at - 1].id);
    }

    canBuild(building: string): boolean {
        const row = this.book.building.get(building);
        return !!row && !!this.nextStage(building) && this.state.level >= row.level && this.isOpen(row.area);
    }

    /** An open order, of the table or of a passer-by. */
    order(id: string): OrderRow {
        const row = this.state.passers[id] ?? this.book.order.get(id);
        if (!row) throw new Error('unknown order ' + id);
        return row;
    }

    /** What was done of a task today. */
    today(task: string): number { const { counter } = this.book.daily.get(task)!; return this.count(counter) - (this.state.daily.from[counter] ?? 0); }

    todayDone(task: string): boolean { return this.today(task) >= this.book.daily.get(task)!.goal; }

    /** Whether something of today can be taken. */
    todayWaits(): boolean {
        const { daily } = this.state;
        return daily.tasks.some(task => !daily.claimed.includes(task) && this.todayDone(task)) || !daily.chest && daily.tasks.length > 0 && daily.claimed.length === daily.tasks.length;
    }

    /** Rewards of the item book that can be taken. */
    findable(): string[] {
        return this.book.tables.collection.filter(row => !this.state.collected.includes(row.id) && this.book.chain(row.chain).slice(0, row.upTo).every(item => this.state.seen.includes(item.id))).map(row => row.id);
    }

    neighbours(cell: number): number[] {
        const { columns, rows } = this.book.rules, x = cell % columns, y = Math.floor(cell / columns);
        const near: number[] = [];
        if (y > 0) near.push(cell - columns);
        if (x > 0) near.push(cell - 1);
        if (x < columns - 1) near.push(cell + 1);
        if (y < rows - 1) near.push(cell + columns);
        return near;
    }

    // Commands

    /** Take one item out of a source. */
    tap(cell: number, now: number): Outcome {
        const source = this.held(cell);
        if (!source) return no('nothing');
        const row = this.book.row(source);
        if (!row.drops) return no('nothing');
        const to = this.nearestFree(cell);
        if (to < 0) return no('full');
        this.refresh(now);
        if (this.state.energy < 1) return no('energy');
        this.spend(1, now);
        const item = this.pick(row.drops);
        this.state.cells[to] = { item, sand: 0 };
        this.see(item);
        this.add('spend', 1);
        return yes([{ type: 'made', cell: to, item, from: cell }]);
    }

    /** Drop the item of one cell on another: merge, move or change places. */
    move(from: number, to: number): Outcome {
        const item = this.held(from), { cells } = this.state;
        if (!item || from === to || to < 0 || to >= cells.length) return no('nothing');
        const target = cells[to];
        if (target?.sand) return no('sand');
        const tool = this.book.row(item).kind, toy = target ? this.book.row(target.item) : null;
        if (tool === 'glue' && toy?.kind === 'toy') return this.glue(from, to);
        if (tool === 'scissors' && toy?.kind === 'toy') return this.cut(from, to);
        if (!target) { cells[to] = cells[from]; cells[from] = null; return yes([{ type: 'moved', from, to, swapped: false }]); }
        const next = target.item === item ? this.book.next(item) : null;
        if (!next) { cells[to] = cells[from]; cells[from] = target; return yes([{ type: 'moved', from, to, swapped: true }]); }
        const first = !this.state.seen.includes(next), level = this.book.row(next).level;
        cells[from] = null;
        cells[to] = { item: next, sand: 0 };
        this.see(next);
        this.add('merge', 1);
        if (this.book.row(next).kind === 'toy' && level >= this.book.rules.fineLevel) this.add('fine', 1);
        this.raise('make', this.book.row(next).kind === 'toy' ? level : 0);
        const happened: Happening[] = [{ type: 'merged', from, to, item: next, level, first }];
        for (const near of this.neighbours(to)) {
            const cell = cells[near];
            if (!cell?.sand) continue;
            cell.sand--;
            if (!cell.sand) { this.see(cell.item); this.add('dig', 1); }
            happened.push({ type: 'dug', cell: near, left: cell.sand, item: cell.item });
        }
        return yes(happened);
    }

    /** Glue makes a toy one level better, all by itself. */
    private glue(from: number, to: number): Outcome {
        const { cells } = this.state, next = this.book.next(cells[to]!.item);
        if (!next) return no('done');
        const first = !this.state.seen.includes(next), { level } = this.book.row(next);
        cells[from] = null;
        cells[to] = { item: next, sand: 0 };
        this.see(next);
        this.raise('make', level);
        return yes([{ type: 'glued', from, to, item: next, level, first }]);
    }

    /** Scissors take a toy apart into the two it was made of. */
    private cut(from: number, to: number): Outcome {
        const { cells } = this.state, row = this.book.row(cells[to]!.item);
        if (row.level < 2) return no('done');
        const item = this.book.chain(row.chain)[row.level - 2].id;
        cells[from] = { item, sand: 0 };
        cells[to] = { item, sand: 0 };
        return yes([{ type: 'cut', from, to, item }]);
    }

    /** Open a lucky bag: toys of the chains the player has, better ones for a better shop. */
    open(cell: number): Outcome {
        const held = this.held(cell);
        if (!held || this.book.row(held).kind !== 'bag') return no('nothing');
        const { cells } = this.state, band = this.band(), chains = this.owned(), items: { cell: number; item: string }[] = [];
        cells[cell] = null;
        let waiting = 0;
        for (let one = 0; one < this.book.rules.bagItems; one++) {
            const chain = this.book.chain(chains[this.random(chains.length)]), item = chain[Math.max(0, band.low - 1 + this.random(2))].id;
            const free = one ? this.nearestFree(cell) : cell;
            this.see(item);
            if (free < 0) { this.state.inbox.push(item); waiting++; continue; }
            cells[free] = { item, sand: 0 };
            items.push({ cell: free, item });
        }
        return yes([{ type: 'opened', cell, items, waiting }]);
    }

    /** Eat a snack or pocket a pile of coins. */
    use(cell: number, now: number): Outcome {
        const item = this.held(cell);
        const row = item ? this.book.row(item) : null;
        if (!row?.gives) return no('nothing');
        const energy = row.kind === 'snack' ? row.gives : 0, coins = row.kind === 'coins' ? row.gives : 0;
        this.state.cells[cell] = null;
        this.gainEnergy(energy, now);
        this.state.coins += coins;
        return yes([{ type: 'used', cell, item: row.id, coins, energy }]);
    }

    sell(cell: number): Outcome {
        const item = this.held(cell);
        if (!item) return no('nothing');
        const coins = this.book.row(item).sell;
        if (!coins) return no('fixed');
        this.state.cells[cell] = null;
        this.state.coins += coins;
        this.add('sell', 1);
        return yes([{ type: 'sold', cell, item, coins }]);
    }

    /** Put the item of a cell into the storeroom. */
    keep(cell: number): Outcome {
        const item = this.held(cell);
        if (!item) return no('nothing');
        if (this.state.store.length >= this.state.storeSlots) return no('full');
        this.state.cells[cell] = null;
        this.state.store.push(item);
        return yes([{ type: 'stored', cell, slot: this.state.store.length - 1, item }]);
    }

    fetch(slot: number): Outcome {
        const item = this.state.store[slot], cell = this.free();
        if (!item) return no('nothing');
        if (cell < 0) return no('full');
        this.state.store.splice(slot, 1);
        this.state.cells[cell] = { item, sand: 0 };
        return yes([{ type: 'placed', cell, item, origin: 'store' }]);
    }

    widen(): Outcome {
        const { storePrices, storeSlots } = this.book.rules, price = storePrices[this.state.storeSlots - storeSlots];
        if (price === undefined) return no('limit');
        if (this.state.coins < price) return no('coins');
        this.state.coins -= price;
        this.state.storeSlots++;
        return yes([{ type: 'widened', slots: this.state.storeSlots, coins: price }]);
    }

    /** Unpack the first gift. */
    unpack(): Outcome {
        const item = this.state.inbox[0], cell = this.free();
        if (!item) return no('nothing');
        if (cell < 0) return no('full');
        this.state.inbox.shift();
        this.state.cells[cell] = { item, sand: 0 };
        this.see(item);
        return yes([{ type: 'placed', cell, item, origin: 'inbox' }]);
    }

    deliver(place: number, now: number): Outcome {
        const cells = this.ready(place);
        if (!cells) return no(this.state.orders[place] ? 'items' : 'nothing');
        const order = this.order(this.state.orders[place]!), gifts = [...order.gifts ?? []];
        for (const cell of cells) this.state.cells[cell] = null;
        this.state.orders[place] = null;
        if (this.state.passers[order.id]) delete this.state.passers[order.id]; else this.state.delivered.push(order.id);
        this.state.coins += order.coins;
        this.state.inbox.push(...gifts);
        this.add('deliver', 1);
        const happened: Happening[] = [{ type: 'delivered', place, order: order.id, wants: [...order.wants], cells, coins: order.coins, xp: order.xp, gifts }];
        this.learn(order.xp, now, happened);
        this.fillOrders(happened);
        return yes(happened);
    }

    build(building: string, style: string, now: number): Outcome {
        const row = this.book.building.get(building), stage = this.nextStage(building);
        if (!row) return no('nothing');
        if (!stage) return no('done');
        if (this.state.level < row.level || !this.isOpen(row.area)) return no('level');
        const last = this.stage(building) === row.stages.length - 1;
        if (last && !row.styles.includes(style)) return no('nothing');
        if (this.state.coins < stage.cost) return no('coins');
        const waiting = this.waiting(now);  // What was earned at the old rate stays earned.
        this.state.coins += waiting - stage.cost;
        this.state.incomeAt = now;
        this.state.stages[building] = this.stage(building) + 1;
        if (last) this.state.styles[building] = style;
        this.state.inbox.push(...stage.gifts);
        this.add('build', 1);
        const happened: Happening[] = [{ type: 'built', building, stage: this.stage(building), style: last ? style : '', gifts: [...stage.gifts], coins: stage.cost }];
        if (waiting) happened.push({ type: 'collected', coins: waiting });
        this.learn(stage.xp, now, happened);
        this.fillOrders(happened);
        if (this.finished(row.area) && !this.state.finished[row.area]) { this.state.finished[row.area] = now; happened.push({ type: 'finished', area: row.area }); }
        return yes(happened);
    }

    /** Change the decoration of a finished building; free. */
    restyle(building: string, style: string): Outcome {
        const row = this.book.building.get(building);
        if (!row || this.nextStage(building) || !row.styles.includes(style)) return no('nothing');
        this.state.styles[building] = style;
        return yes([]);
    }

    collect(now: number): Outcome {
        const coins = this.waiting(now);
        if (!coins) return no('nothing');
        this.state.coins += coins;
        this.state.incomeAt = now;
        this.add('collect', 1);
        return yes([{ type: 'collected', coins }]);
    }

    claim(quest: string, now: number): Outcome {
        const row = this.book.quest.get(quest);
        if (!row || this.state.claimed.includes(quest)) return no('done');
        if (!this.questDone(quest)) return no('items');
        this.state.claimed.push(quest);
        this.state.coins += row.coins;
        this.gainEnergy(row.energy, now);
        this.state.inbox.push(...row.gifts);
        return yes([{ type: 'claimed', quest, coins: row.coins, energy: row.energy, gifts: [...row.gifts] }]);
    }

    /** Price of the next pack of energy today, or null when there is none left. */
    energyPrice(day: number): number | null {
        const { bought } = this.state;
        return this.book.rules.energyPrices[bought.day === day ? bought.times : 0] ?? null;
    }

    /** Buy energy with coins. The caller says which day it is, because days start at the player's midnight. */
    refill(day: number, now: number): Outcome {
        const price = this.energyPrice(day), { energyBought } = this.book.rules;
        if (price === null) return no('limit');
        if (this.state.coins < price) return no('coins');
        this.state.coins -= price;
        this.state.bought = { day, times: this.state.bought.day === day ? this.state.bought.times + 1 : 1 };
        this.gainEnergy(energyBought, now);
        return yes([{ type: 'refilled', energy: energyBought, coins: price }]);
    }

    /** Begin a day with new tasks. A clock that was set back does not bring a day twice. */
    begin(day: number): Outcome {
        const { daily } = this.state;
        if (day <= daily.day) return no('done');
        const pool = this.book.tables.daily.filter(row => row.level <= this.state.level), tasks: string[] = [];
        while (tasks.length < this.book.rules.dailyCount && pool.length) {
            const [row] = pool.splice(this.random(pool.length), 1);
            tasks.push(row.id);
            // One task for each kind of work.
            for (let at = pool.length - 1; at >= 0; at--) if (pool[at].counter === row.counter) pool.splice(at, 1);
        }
        this.state.daily = { day, from: { ...this.state.counters }, tasks, claimed: [], chest: false };
        return yes([{ type: 'today', tasks }]);
    }

    /** Take the reward of a task of today. */
    did(task: string, now: number): Outcome {
        const { daily } = this.state, row = this.book.daily.get(task);
        if (!row || !daily.tasks.includes(task) || daily.claimed.includes(task)) return no('done');
        if (!this.todayDone(task)) return no('items');
        daily.claimed.push(task);
        this.state.coins += row.coins;
        this.gainEnergy(row.energy, now);
        return yes([{ type: 'did', task, coins: row.coins, energy: row.energy }]);
    }

    /** The chest for all tasks of a day. */
    chest(): Outcome {
        const { daily } = this.state, { dailyCoins, dailyGifts } = this.book.rules;
        if (daily.chest || !daily.tasks.length) return no('done');
        if (daily.claimed.length < daily.tasks.length) return no('items');
        daily.chest = true;
        this.state.coins += dailyCoins;
        this.state.inbox.push(...dailyGifts);
        return yes([{ type: 'chest', coins: dailyCoins, gifts: [...dailyGifts] }]);
    }

    /** Take a reward of the item book. */
    find(reward: string): Outcome {
        const row = this.book.tables.collection.find(one => one.id === reward);
        if (!row || this.state.collected.includes(reward)) return no('done');
        if (!this.findable().includes(reward)) return no('items');
        this.state.collected.push(reward);
        this.state.coins += row.coins;
        this.state.inbox.push(...row.gifts);
        return yes([{ type: 'found', reward, coins: row.coins, gifts: [...row.gifts] }]);
    }

    /**
     * After a save was read: fill places that an older version of the game left empty, and mend times that lie ahead,
     * because the clock of the device was set back. Otherwise nothing would be earned until that time comes.
     */
    settle(now: number): void {
        this.fillOrders([]);
        this.state.incomeAt = Math.min(this.state.incomeAt, now);
        this.state.energyAt = Math.min(this.state.energyAt, now);
    }

    guided(step: number): void { this.state.guide = Math.max(this.state.guide, step); }

    // Inside

    private held(cell: number): string | null { const one = this.state.cells[cell]; return one && !one.sand ? one.item : null; }

    /** The free cell closest to a source, so that new items land next to it. */
    private nearestFree(from: number): number {
        const { columns } = this.book.rules;
        let best = -1, least = Infinity;
        this.state.cells.forEach((cell, at) => {
            const far = Math.hypot(at % columns - from % columns, Math.floor(at / columns) - Math.floor(from / columns));
            if (!cell && far < least) { least = far; best = at; }
        });
        return best;
    }

    private refresh(now: number): void {
        const { energyCap, energySeconds } = this.book.rules, before = this.state.energy, after = this.energy(now);
        this.state.energy = after;
        // Keep the part of a point that has already passed; a clock that was set back starts again from now.
        if (after >= energyCap || now < this.state.energyAt) this.state.energyAt = now;
        else this.state.energyAt += (after - before) * energySeconds;
    }

    private spend(amount: number, now: number): void {
        if (this.state.energy >= this.book.rules.energyCap) this.state.energyAt = now;
        this.state.energy -= amount;
    }

    private gainEnergy(amount: number, now: number): void { if (amount) { this.refresh(now); this.state.energy += amount; } }

    /** A whole number from 0 up to but not including the limit. */
    private random(limit: number): number {
        const step = roll(this.state.random);
        this.state.random = step.state;
        return Math.floor(step.value * limit);
    }

    /** What passers-by want at this level. */
    private band() { const rows = this.book.tables.passers; return [...rows].reverse().find(row => row.level <= this.state.level) ?? rows[0]; }

    /** Chains the player can make. */
    private owned(): string[] { return this.book.toyChains.filter(chain => this.possible([this.book.chain(chain)[0].id])); }

    private pick(drops: { item: string; weight: number }[]): string {
        const step = roll(this.state.random);
        this.state.random = step.state;
        let left = step.value * drops.reduce((sum, drop) => sum + drop.weight, 0);
        for (const drop of drops) { left -= drop.weight; if (left < 0) return drop.item; }
        return drops[drops.length - 1].item;
    }

    private add(counter: Counter, amount: number): void { this.state.counters[counter] = this.count(counter) + amount; }

    private raise(counter: Counter, value: number): void { this.state.counters[counter] = Math.max(this.count(counter), value); }

    private see(item: string): void { if (!this.state.seen.includes(item)) this.state.seen.push(item); }

    private learn(xp: number, now: number, happened: Happening[]): void {
        this.state.xp += xp;
        const { levels } = this.book.tables;
        while (levels[this.state.level] && this.state.xp >= levels[this.state.level].xp) {
            const row = levels[this.state.level++];
            this.state.coins += row.coins;
            this.gainEnergy(row.energy, now);
            this.state.inbox.push(...row.gifts);
            happened.push({ type: 'levelled', level: this.state.level, coins: row.coins, energy: row.energy, gifts: [...row.gifts] });
        }
    }

    /** Whether the player has a source for everything the order wants. */
    private possible(wants: string[]): boolean {
        return wants.every(want => {
            const source = this.book.sourceOf(this.book.row(want).chain);
            return this.state.seen.some(item => this.book.row(item).chain === source) || this.state.inbox.some(item => this.book.row(item).chain === source);
        });
    }

    /** How many items of the first level go into these. */
    private effort(wants: string[]): number { return wants.reduce((sum, want) => sum + 2 ** (this.book.row(want).level - 1), 0); }

    private fillOrders(happened: Happening[]): void {
        const { rules, tables } = this.book;
        this.state.orders.forEach((open, place) => {
            if (open) return;
            const waiting = tables.orders.filter(row => !this.state.delivered.includes(row.id) && !this.state.orders.includes(row.id)), street = this.state.level >= rules.passerLevel;
            // Orders for tools the player does not have yet are passed over.
            const story = waiting.slice(0, rules.orderReach).find(row => this.possible(row.wants));
            let next: string;
            if (street && (place === rules.passerPlace || !story)) next = this.passer(place).id;
            else {
                const row = story ?? waiting.filter(one => this.possible(one.wants)).sort((a, b) => this.effort(a.wants) - this.effort(b.wants))[0];
                if (!row) return;
                next = row.id;
            }
            this.state.orders[place] = next;
            happened.push({ type: 'ordered', place, order: next });
        });
    }

    /** Somebody comes along with an order of their own. */
    private passer(place: number): OrderRow {
        const { rules, tables } = this.book, band = this.band(), chains = this.owned(), taken = this.wanted(), wants: string[] = [];
        // The place for passers-by gets the easy ones; elsewhere they stand in for the story and want more.
        const high = place === rules.passerPlace ? band.high - 1 : band.high, count = this.random(1000) < band.pairs * 1000 ? 2 : 1;
        for (let tries = 0; wants.length < count && tries < 20; tries++) {
            const chain = chains[this.random(chains.length)], level = band.low + this.random(Math.max(1, high - band.low + 1)), item = this.book.chain(chain)[level - 1].id;
            // Two of the same thing on the counter would only be half as much to do.
            if (!wants.includes(item) && (!taken.has(item) || tries > 12)) wants.push(item);
        }
        const number = ++this.state.passerCount, festive = number % rules.festiveEvery === 0, effort = this.effort(wants), here = this.state.orders.filter(Boolean).map(id => this.order(id!).customer);
        const people = tables.orders.map(row => row.customer).filter((name, at, all) => all.indexOf(name) === at && !here.includes(name));
        const row: OrderRow = {
            id: 'p' + number, customer: people[this.random(people.length)], wants,
            coins: Math.max(5, Math.round((rules.payBase + rules.payRate * effort ** rules.payPower) * band.pay / 5) * 5), xp: Math.round(3 + effort ** 0.8),
        };
        if (festive) row.gifts = [rules.festiveGifts[(number / rules.festiveEvery - 1) % rules.festiveGifts.length]];
        this.state.passers[row.id] = row;
        return row;
    }
}
