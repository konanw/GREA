import { _decorator, Component, Label, Node, ProgressBar, tween, Tween } from 'cc';
import { app, word } from './app';
import { LIGHT } from './Fx';
import { middle, pop } from './motion';
const { ccclass, property } = _decorator;

/** Level, energy and coins. Numbers wait for the coins that are still in the air. */
@ccclass('TopBar')
export class TopBar extends Component {
    @property(Label) level: Label = null!;
    @property(ProgressBar) progress: ProgressBar = null!;
    @property(Label) energy: Label = null!;
    @property(Label) clock: Label = null!;
    @property(Label) coins: Label = null!;
    @property(Node) levelIcon: Node = null!;
    @property(Node) energyIcon: Node = null!;
    @property(Node) coinIcon: Node = null!;
    private readonly shown = { coins: 0, energy: 0 };
    private readonly flying = new Set<string>();
    private readonly counter = { value: 0 };
    private readonly star = { part: 0 };
    private shownLevel = 0;
    private goal = -1;

    start(): void {
        const { game, now } = app.session;
        this.shown.coins = this.counter.value = game.state.coins;
        this.shown.energy = game.energy(now);
        this.coins.string = String(this.shown.coins);
        this.shownLevel = game.state.level;
        this.star.part = this.progress.progress = this.part();
        this.refresh();
        this.schedule(() => this.refresh(), 0.25);
    }

    expect(picture: string): void { this.flying.add(picture); }

    settle(picture: string): void { this.flying.delete(picture); this.refresh(); }

    refresh(): void {
        const { game, now } = app.session, { state } = game;
        if (!this.flying.has('icons/energy')) this.energy.string = String(this.shown.energy = game.energy(now));
        const next = game.nextEnergy(now);
        this.clock.string = next ? app.words.time(next) : '';
        if (!this.flying.has('icons/coin') && this.shown.coins !== state.coins) this.count(state.coins);
        if (!this.flying.has('icons/star')) this.climb();
    }

    private part(): number {
        const { state, book } = app.session.game, { levels } = book.tables, from = levels[state.level - 1].xp, to = levels[state.level]?.xp;
        return to ? (state.xp - from) / (to - from) : 1;
    }

    /** The bar follows the stars; with a new level it fills up first. */
    private climb(): void {
        const { level } = app.session.game.state, goal = this.part(), show = () => { this.progress.progress = this.star.part; };
        this.level.string = String(this.shownLevel);
        if (this.goal === goal && this.shownLevel === level) return;
        this.goal = goal;
        Tween.stopAllByTarget(this.star);
        const run = tween(this.star);
        if (this.shownLevel !== level) {
            this.shownLevel = level;
            run.to(0.25, { part: 1 }, { onUpdate: show }).call(() => {
                this.star.part = 0;
                this.level.string = String(level);
                pop(this.levelIcon, 0.7, 1.5, 0.45);
                app.screen.fx.impact(middle(this.levelIcon), 0, LIGHT.amber, LIGHT.coral, ['bit-star']);
            });
        }
        run.to(0.35, { part: goal }, { easing: 'quadOut', onUpdate: show }).start();
    }

    private count(goal: number): void {
        this.shown.coins = goal;
        Tween.stopAllByTarget(this.counter);
        pop(this.coins.node, 0.85, 1.18, 0.3);
        tween(this.counter).to(0.4, { value: goal }, { onUpdate: () => { this.coins.string = String(Math.round(this.counter.value)); } }).start();
    }

    onDestroy(): void { Tween.stopAllByTarget(this.counter); Tween.stopAllByTarget(this.star); }

    // Buttons of the prefab

    openEnergy(): void { app.screen.windows.open('Energy'); }

    openSettings(): void { app.screen.windows.open('Settings'); }

    tellLevel(): void {
        const { game, book } = app.session, next = book.tables.levels[game.state.level];
        app.screen.toast.say(word('level', { level: game.state.level }) + (next ? `  ${game.state.xp} / ${next.xp}` : ''));
    }
}
