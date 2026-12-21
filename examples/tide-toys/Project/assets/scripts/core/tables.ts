/** The shapes of the tables in assets/common/config. Nothing in this folder may import the engine, so that the rules also run in Node. */

export type ItemKind = 'toy' | 'source' | 'snack' | 'coins' | 'glue' | 'scissors' | 'bag';

export interface ItemRow {
    id: string;
    /** Two items merge when they are the same item and their chain has a next level. */
    chain: string;
    level: number;
    kind: ItemKind;
    /** Coins for selling it; 0 means it cannot be sold. */
    sell: number;
    /** A snack gives this much energy, a pile of coins this many coins. */
    gives?: number;
    /** What a source hands out, with its weights. */
    drops?: { item: string; weight: number }[];
}

export interface OrderRow { id: string; customer: string; wants: string[]; coins: number; xp: number; gifts?: string[] }

/** What passers-by ask for from a player level on; the last row that fits is used. */
export interface PasserRow {
    level: number;
    /** Lowest and highest level of the items. */
    low: number;
    high: number;
    /** How often, from 0 to 1, they want two things. */
    pairs: number;
    /** What they pay compared with the usual price. */
    pay: number;
}

export interface StageRow { cost: number; xp: number; income: number; gifts: string[] }

/** A part of the coast. It opens when all buildings of the one before are finished. */
export interface AreaRow {
    id: string;
    /** Its music, from common/sounds. Several songs take turns. */
    songs: string[];
}

export interface BuildingRow {
    id: string;
    area: string;
    /** Player level from which it can be repaired. */
    level: number;
    stages: StageRow[];
    /** The last stage lets the player choose one of these. */
    styles: string[];
}

export interface LevelRow { xp: number; energy: number; coins: number; gifts: string[] }

export type Counter = 'merge' | 'deliver' | 'spend' | 'build' | 'dig' | 'sell' | 'collect' | 'make' | 'fine';

export interface QuestRow { id: string; counter: Counter; goal: number; coins: number; energy: number; gifts: string[] }

/** A task that can be drawn for a day. Only what happens on that day counts. */
export interface DailyRow { id: string; level: number; counter: Counter; goal: number; coins: number; energy: number }

/** A reward for having seen the first items of a chain. */
export interface CollectionRow { id: string; chain: string; upTo: number; coins: number; gifts: string[] }

export interface Rules {
    columns: number;
    rows: number;
    /** One text per row: '.' is free, a digit is a cell under that much sand. */
    ground: string[];
    /** What lies under the sand, in reading order. */
    buried: string[];
    /** Items on the board at the start: cell number and item. */
    start: { cell: number; item: string }[];
    coins: number;
    /** Passers-by come to this place from this level on; when the story orders are done, to all places. */
    passerPlace: number;
    passerLevel: number;
    /** Every so many passers-by one brings a gift, taken in turn from this list. */
    festiveEvery: number;
    festiveGifts: string[];
    /** Pay for an order made by the rules: base + rate × effort to the power, rounded to 5. */
    payBase: number;
    payRate: number;
    payPower: number;
    /** How many tasks a day has, and what the chest for all of them holds. */
    dailyCount: number;
    dailyCoins: number;
    dailyGifts: string[];
    /** From this level on a merge counts as fine work. */
    fineLevel: number;
    bagItems: number;
    energyCap: number;
    energySeconds: number;
    openOrders: number;
    /** How many of the waiting orders are looked at for one the player can do. */
    orderReach: number;
    storeSlots: number;
    storePrices: number[];
    energyPrices: number[];
    energyBought: number;
    incomeCapHours: number;
    /** Being away for this long opens the window with the income. */
    awaySeconds: number;
}

export interface Tables {
    rules: Rules;
    items: ItemRow[];
    orders: OrderRow[];
    areas: AreaRow[];
    buildings: BuildingRow[];
    levels: LevelRow[];
    quests: QuestRow[];
    passers: PasserRow[];
    daily: DailyRow[];
    collection: CollectionRow[];
}

/** The tables with the lookups the rules need. */
export class Book {
    readonly item = new Map<string, ItemRow>();
    readonly order = new Map<string, OrderRow>();
    readonly building = new Map<string, BuildingRow>();
    readonly quest = new Map<string, QuestRow>();
    readonly daily = new Map<string, DailyRow>();
    readonly tables: Tables;
    private readonly byLevel = new Map<string, string>();

    constructor(tables: Tables) {
        this.tables = tables;
        for (const row of tables.items) { this.item.set(row.id, row); this.byLevel.set(row.chain + ':' + row.level, row.id); }
        for (const row of tables.orders) this.order.set(row.id, row);
        for (const row of tables.buildings) this.building.set(row.id, row);
        for (const row of tables.quests) this.quest.set(row.id, row);
        for (const row of tables.daily) this.daily.set(row.id, row);
    }

    get rules(): Rules { return this.tables.rules; }

    row(id: string): ItemRow {
        const row = this.item.get(id);
        if (!row) throw new Error('unknown item ' + id);
        return row;
    }

    /** What two of this item become, or null at the end of the chain. */
    next(id: string): string | null {
        const row = this.row(id);
        return this.byLevel.get(row.chain + ':' + (row.level + 1)) ?? null;
    }

    chain(name: string): ItemRow[] { return this.tables.items.filter(row => row.chain === name).sort((a, b) => a.level - b.level); }

    /** Chains of toys, in the order of the table. */
    get toyChains(): string[] { return this.tables.items.filter(row => row.kind === 'toy' && row.level === 1).map(row => row.chain); }

    area(id: string): BuildingRow[] { return this.tables.buildings.filter(row => row.area === id); }

    /** The source that hands out items of this chain. */
    sourceOf(chain: string): string | null {
        const row = this.tables.items.find(one => one.drops?.some(drop => this.row(drop.item).chain === chain));
        return row ? row.chain : null;
    }
}

/** Every mistake in the tables, as text; empty when they are correct. */
export function mistakes(tables: Tables): string[] {
    const found: string[] = [], items = new Map(tables.items.map(row => [row.id, row]));
    const known = (id: string, where: string) => { if (!items.has(id)) found.push(`${where}: unknown item ${id}`); };
    const positive = (value: number, where: string) => { if (!Number.isInteger(value) || value < 0) found.push(`${where}: ${value} is not a whole number from 0 up`); };
    const unique = (ids: string[], where: string) => ids.forEach((id, at) => { if (ids.indexOf(id) !== at) found.push(`${where}: ${id} appears twice`); });
    const { rules } = tables;
    unique(tables.items.map(row => row.id), 'items');
    unique(tables.orders.map(row => row.id), 'orders');
    unique(tables.quests.map(row => row.id), 'quests');
    unique(tables.items.map(row => row.chain + ' ' + row.level), 'items, chain and level');
    for (const row of tables.items) {
        positive(row.sell, 'items ' + row.id);
        if (row.level > 1 && !tables.items.some(one => one.chain === row.chain && one.level === row.level - 1)) found.push(`items ${row.id}: level ${row.level - 1} is missing`);
        if ((row.kind === 'source') !== !!row.drops?.length) found.push(`items ${row.id}: only a source has drops`);
        if ((row.kind === 'snack' || row.kind === 'coins') !== !!row.gives) found.push(`items ${row.id}: a snack or pile of coins needs gives`);
        for (const drop of row.drops ?? []) { known(drop.item, 'items ' + row.id); if (!(drop.weight > 0)) found.push(`items ${row.id}: weight of ${drop.item}`); }
    }
    for (const row of tables.orders) {
        positive(row.coins, 'orders ' + row.id); positive(row.xp, 'orders ' + row.id);
        if (row.wants.length < 1 || row.wants.length > 2) found.push(`orders ${row.id}: an order wants one or two items`);
        for (const id of row.wants) { known(id, 'orders ' + row.id); if (items.get(id)?.kind !== 'toy') found.push(`orders ${row.id}: ${id} is not a toy`); }
    }
    for (const row of tables.buildings) {
        if (row.stages.length !== 3) found.push(`buildings ${row.id}: three stages are drawn`);
        for (const stage of row.stages) { positive(stage.cost, 'buildings ' + row.id); positive(stage.income, 'buildings ' + row.id); stage.gifts.forEach(id => known(id, 'buildings ' + row.id)); }
    }
    tables.levels.forEach((row, at) => { if (at && row.xp <= tables.levels[at - 1].xp) found.push(`levels ${at + 1}: needs more experience than the level before`); row.gifts.forEach(id => known(id, 'levels ' + (at + 1))); });
    for (const row of tables.quests) { positive(row.goal, 'quests ' + row.id); row.gifts.forEach(id => known(id, 'quests ' + row.id)); }
    for (const row of tables.buildings) if (!tables.areas.some(area => area.id === row.area)) found.push(`buildings ${row.id}: unknown area ${row.area}`);
    unique(tables.areas.map(row => row.id), 'areas');
    unique(tables.daily.map(row => row.id), 'daily');
    unique(tables.collection.map(row => row.id), 'collection');
    for (const row of tables.passers) for (const level of [row.low, row.high]) if (!tables.items.some(one => one.kind === 'toy' && one.level === level)) found.push(`passers ${row.level}: no toys of level ${level}`);
    for (const row of tables.collection) { if (!tables.items.some(one => one.chain === row.chain && one.level === row.upTo)) found.push(`collection ${row.id}: ${row.chain} has no level ${row.upTo}`); row.gifts.forEach(id => known(id, 'collection ' + row.id)); }
    for (const row of tables.orders) row.gifts?.forEach(id => known(id, 'orders ' + row.id));
    [...rules.festiveGifts, ...rules.dailyGifts].forEach(id => known(id, 'rules gifts'));
    if (tables.daily.filter(row => row.level <= 1).length < rules.dailyCount) found.push('daily: too few tasks for the first level');
    if (rules.ground.length !== rules.rows || rules.ground.some(line => line.length !== rules.columns)) found.push('rules: ground does not have the size of the board');
    const sand = rules.ground.join('').replace(/\./g, '').length;
    if (sand !== rules.buried.length) found.push(`rules: ${sand} cells under sand, ${rules.buried.length} items buried`);
    rules.buried.forEach(id => known(id, 'rules buried'));
    rules.start.forEach(one => { known(one.item, 'rules start'); if (rules.ground.join('')[one.cell] !== '.') found.push(`rules start: cell ${one.cell} is not free`); });
    return found;
}
