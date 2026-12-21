export type Labels = Record<string, string>;

/** All texts of the game in the chosen language. */
export class Words {
    language: string;
    private readonly books: Record<string, Labels>;
    private readonly listeners = new Set<() => void>();

    constructor(books: Record<string, Labels>, language: string) { this.books = books; this.language = books[language] ? language : 'en'; }

    get languages(): string[] { return Object.keys(this.books); }

    /** The text of a key; {name} is replaced by the value with that name. */
    get(key: string, values: Record<string, string | number> = {}): string {
        const text = this.books[this.language][key];
        return text === undefined ? key : text.replace(/\{(\w+)\}/g, (_, name) => String(values[name] ?? ''));
    }

    choose(language: string): void { this.language = language; for (const listener of Array.from(this.listeners)) listener(); }

    listen(listener: () => void): () => void { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; }

    /** 1:05 or 2:03:10. */
    time(seconds: number): string {
        const whole = Math.max(0, Math.ceil(seconds)), two = (value: number) => String(value).padStart(2, '0');
        const hours = Math.floor(whole / 3600), minutes = Math.floor(whole / 60) % 60;
        return hours ? `${hours}:${two(minutes)}:${two(whole % 60)}` : `${minutes}:${two(whole % 60)}`;
    }
}
