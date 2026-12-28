import { Game } from '../core/game';
import type { Happening, Outcome } from '../core/game';
import { pack, unpack } from '../core/save';
import { Book } from '../core/tables';

/** Where saves are written. Returns false when the device refuses. */
export interface Disk { read(name: string): string | null; write(name: string, text: string): boolean }

export interface Clock {
    /** Seconds since 1970. */
    seconds(): number;
    /** Number of the player's day; it changes at midnight. */
    day(): number;
}

export interface Settings { language: string; music: boolean; sound: boolean }

const MAIN = 'tide-toys.save', SPARE = 'tide-toys.spare', SETTINGS = 'tide-toys.settings';

/** One player at one device: the game, its save and the settings. Every change goes through run(). */
export class Session {
    readonly book: Book;
    readonly settings: Settings;
    game: Game;
    /** Something the player has to know about the save: the older copy was used, everything was lost, or a newer game wrote it. */
    notice: '' | 'restored' | 'lost' | 'newer' = '';
    private readonly disk: Disk;
    private readonly clock: Clock;
    private readonly listeners = new Set<(happened: Happening[]) => void>();
    /** A save of a newer game must not be overwritten. */
    private locked = false;

    constructor(book: Book, disk: Disk, clock: Clock, language: string) {
        this.book = book;
        this.disk = disk;
        this.clock = clock;
        this.settings = { language, music: true, sound: true };
        try { Object.assign(this.settings, JSON.parse(disk.read(SETTINGS) ?? '{}')); } catch { /* keep the standard settings */ }
        this.game = this.load();
        this.game.settle(this.now);
    }

    get now(): number { return this.clock.seconds(); }

    get day(): number { return this.clock.day(); }

    private load(): Game {
        const main = unpack(this.disk.read(MAIN), this.book);
        if ('state' in main) return new Game(this.book, main.state);
        if (main.problem === 'newer') { this.notice = 'newer'; this.locked = true; return this.fresh(); }
        const spare = unpack(this.disk.read(SPARE), this.book);
        if ('state' in spare) { this.notice = 'restored'; return new Game(this.book, spare.state); }
        if (main.problem === 'damaged') this.notice = 'lost';
        return this.fresh();
    }

    private fresh(): Game { return Game.start(this.book, this.now, Math.floor(this.now * 1000) % 2147483647); }

    /** Carry out a command, save, and tell the screens. */
    run(command: (game: Game, now: number) => Outcome): Outcome {
        const outcome = command(this.game, this.now);
        if (outcome.ok) { this.save(); this.tell(outcome.happened); }
        return outcome;
    }

    /** Remember how far the introduction is. */
    guided(step: number): void { this.game.guided(step); this.save(); }

    save(): boolean {
        if (this.locked) return false;
        const before = this.disk.read(MAIN);
        // The copy is only replaced by a save that can be read, so one of the two is always whole.
        if (before && 'state' in unpack(before, this.book)) this.disk.write(SPARE, before);
        return this.disk.write(MAIN, pack(this.game.state));
    }

    restart(): void { this.locked = false; this.notice = ''; this.game = this.fresh(); this.save(); this.tell([]); }

    keepSettings(): void { this.disk.write(SETTINGS, JSON.stringify(this.settings)); }

    listen(listener: (happened: Happening[]) => void): () => void {
        this.listeners.add(listener);
        return () => { this.listeners.delete(listener); };
    }

    private tell(happened: Happening[]): void { for (const listener of Array.from(this.listeners)) listener(happened); }
}
