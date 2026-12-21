import { _decorator, Component, Label } from 'cc';
import { app } from './app';
const { ccclass, property, requireComponent } = _decorator;

/** Shows the text of a key and follows the language. */
@ccclass('WordLabel')
@requireComponent(Label)
export class WordLabel extends Component {
    @property key = '';
    private values: Record<string, string | number> = {};
    private stop: (() => void) | null = null;

    onEnable(): void {
        this.stop = app.words?.listen(() => this.refresh()) ?? null;
        this.refresh();
    }

    onDisable(): void { this.stop?.(); this.stop = null; }

    set(key: string, values: Record<string, string | number> = {}): void { this.key = key; this.values = values; this.refresh(); }

    private refresh(): void { if (app.words && this.key) this.getComponent(Label)!.string = app.words.get(this.key, this.values); }
}
