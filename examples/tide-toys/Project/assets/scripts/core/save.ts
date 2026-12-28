import { VERSION } from './state';
import type { State } from './state';
import type { Book } from './tables';

/** Turns a save of version n into one of version n + 1; the first entry is for version 1. */
export type Upgrade = (old: any) => any;
export const UPGRADES: Upgrade[] = [
    // Version 1 had one area, three chains and only the orders of the table.
    ({ finishedAt, ...old }) => ({
        ...old, passers: {}, passerCount: 0, daily: { day: 0, from: {}, tasks: [], claimed: [], chest: false }, collected: [], finished: finishedAt ? { harbor: finishedAt } : {},
    }),
];

export type Loaded = { state: State } | { problem: 'empty' | 'damaged' | 'newer' };

/** A short check value: it notices a cut or changed save, it is no protection against cheating. */
function digest(text: string): string {
    let value = 0x811c9dc5;
    for (let at = 0; at < text.length; at++) value = Math.imul(value ^ text.charCodeAt(at), 0x01000193);
    return (value >>> 0).toString(16).padStart(8, '0');
}

export function pack(state: State): string {
    const text = JSON.stringify(state);
    return digest(text) + text;
}

export function unpack(raw: string | null, book: Book, upgrades = UPGRADES, version = VERSION): Loaded {
    if (!raw) return { problem: 'empty' };
    const text = raw.slice(8);
    if (digest(text) !== raw.slice(0, 8)) return { problem: 'damaged' };
    let state: any;
    try { state = JSON.parse(text); } catch { return { problem: 'damaged' }; }
    if (!state || !Number.isInteger(state.version) || state.version < 1) return { problem: 'damaged' };
    if (state.version > version) return { problem: 'newer' };
    while (state.version < version) { const from = state.version; state = upgrades[from - 1](state); state.version = from + 1; }
    return sound(state, book) ? { state } : { problem: 'damaged' };
}

/** Whether every item and order in the save still exists. */
function sound(state: State, book: Book): boolean {
    const { columns, rows } = book.rules;
    return Array.isArray(state.cells) && state.cells.length === columns * rows
        && state.cells.every(cell => !cell || book.item.has(cell.item))
        && [...state.inbox, ...state.store].every(item => book.item.has(item))
        && state.orders.every(id => !id || book.order.has(id) || !!state.passers[id])
        && Object.values(state.passers).every(row => row.wants.every(item => book.item.has(item)))
        && [state.coins, state.energy, state.xp, state.level].every(value => Number.isFinite(value) && value >= 0);
}
