import type { OrderRow } from './tables';

/** Everything that is saved. Plain data: no classes, no functions, no undefined. */

/** An item, an item under sand, or nothing. */
export type Cell = { item: string; sand: number } | null;

/** The tasks of one day. */
export interface Daily {
    day: number;
    /** Counters at the beginning of the day. */
    from: Record<string, number>;
    tasks: string[];
    claimed: string[];
    chest: boolean;
}

export interface State {
    version: number;
    /** State of the random numbers, so that a game can be replayed. */
    random: number;
    cells: Cell[];
    /** Gifts that wait for a free cell. */
    inbox: string[];
    store: string[];
    storeSlots: number;
    coins: number;
    energy: number;
    /** When the last point of energy was filled in, in seconds. */
    energyAt: number;
    xp: number;
    level: number;
    /** Open orders; an empty place is null. */
    orders: (string | null)[];
    delivered: string[];
    stages: Record<string, number>;
    styles: Record<string, string>;
    incomeAt: number;
    /** Energy bought with coins on this day. */
    bought: { day: number; times: number };
    counters: Record<string, number>;
    claimed: string[];
    /** Items the player has had, for the item book. */
    seen: string[];
    /** Steps of the introduction that are done. */
    guide: number;
    startedAt: number;
    /** Orders of passers-by that are open now. */
    passers: Record<string, OrderRow>;
    /** How many passers-by there have been. */
    passerCount: number;
    daily: Daily;
    /** Rewards of the item book that were taken. */
    collected: string[];
    /** When the last building of an area was finished. */
    finished: Record<string, number>;
}

/** Version 2 came with the second part of the game. */
export const VERSION = 2;
