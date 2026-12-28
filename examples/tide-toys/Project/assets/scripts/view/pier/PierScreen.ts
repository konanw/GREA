import { _decorator, Button, instantiate, Label, Node, ProgressBar, tween, Tween, Vec3, View } from 'cc';
import type { Happening } from '../../core/game';
import { app, word } from '../app';
import { GameScreen } from '../GameScreen';
import { LIGHT } from '../Fx';
import { inside, middle, pop } from '../motion';
import { Area } from './Area';
import { LONG, showBuild } from './buildShow';
import { Site } from './Site';
const { ccclass, property } = _decorator;

/** One area of the coast: repair buildings and collect what they earn. */
@ccclass('PierScreen')
export class PierScreen extends GameScreen {
    readonly screenName = 'pier';
    /** The area prefab is put in here. */
    @property(Node) place: Node = null!;
    @property(Node) boardButton: Node = null!;
    @property(Node) questButton: Node = null!;
    @property(Node) questBadge: Node = null!;
    @property(Node) bookButton: Node = null!;
    @property(Node) bookBadge: Node = null!;
    @property(Node) mapButton: Node = null!;
    @property(Node) mapBadge: Node = null!;
    @property(Node) purse: Node = null!;
    @property(Label) purseLabel: Label = null!;
    @property(Label) incomeLabel: Label = null!;
    @property(ProgressBar) progress: ProgressBar = null!;
    @property(Label) progressLabel: Label = null!;
    @property(Node) banner: Node = null!;
    @property(Label) bannerLabel: Label = null!;
    private busy = false;
    private area: Area = null!;

    /** Gifts wait at the workbench. */
    protected get giftGoal(): Node { return this.boardButton; }

    get sites(): Site[] { return this.area.all; }

    private site(building: string): Site { return this.sites.find(site => site.building === building)!; }

    protected open(): void {
        const node = instantiate(app.areaPrefab);
        node.name = 'Area';
        this.place.addChild(node);
        this.area = node.getComponent(Area)!;
        this.boardButton.on(Button.EventType.CLICK, () => { if (!this.busy) app.go('board'); });
        this.questButton.on(Button.EventType.CLICK, () => this.windows.open('Quests'));
        this.bookButton.on(Button.EventType.CLICK, () => this.windows.open('Book', {}));
        this.mapButton.on(Button.EventType.CLICK, () => { if (!this.busy) this.windows.open('Map'); });
        this.purse.on(Button.EventType.CLICK, () => app.session.run((game, now) => game.collect(now)));
        this.refresh();
        this.sites.forEach(site => site.refresh());
        this.schedule(() => this.earned(), 1);
        this.schedule(() => {
            const screen = View.instance.getVisibleSize();
            this.fx.shot({ picture: 'sparkle', at: new Vec3(Math.random() * screen.width, Math.random() * screen.height * 0.85), from: 0.05, to: 0.22, time: 0.9, spin: 60, hold: 0.4, alpha: 200 });
        }, 0.35);
        app.sounds.sing(...app.session.book.tables.areas.find(row => row.id === app.area)!.songs);
    }

    private refresh(): void {
        const { game, book } = app.session, buildings = book.area(app.area), done = buildings.reduce((sum, row) => sum + game.stage(row.id), 0), all = buildings.reduce((sum, row) => sum + row.stages.length, 0);
        this.progress.progress = done / all;
        this.progressLabel.string = `${word('area.' + app.area)}  ${done} / ${all}`;
        this.questBadge.active = book.tables.quests.some(row => !game.state.claimed.includes(row.id) && game.questDone(row.id)) || game.todayWaits();
        this.bookBadge.active = game.findable().length > 0;
        // Another area has something to do.
        this.mapBadge.active = book.tables.buildings.some(row => row.area !== app.area && game.canBuild(row.id) && game.nextStage(row.id)!.cost <= game.state.coins);
        this.earned();
    }

    private earned(): void {
        const { game, now } = app.session, coins = game.waiting(now), income = game.income();
        const shown = coins > 0;
        if (shown && !this.purse.active) { this.purse.active = true; pop(this.purse, 0.4, 1.15, 0.4); }
        this.purse.active = shown;
        this.purseLabel.string = '+' + coins;
        this.incomeLabel.string = word('pier.income', { coins: income });
        this.incomeLabel.node.parent!.active = income > 0;
    }

    protected show(happened: Happening[]): void {
        const built = happened.find(one => one.type === 'built');
        this.refresh();
        for (const one of happened) switch (one.type) {
            case 'collected':
                if (!built) this.fx.impact(middle(this.purse), 1, LIGHT.amber, LIGHT.gold, ['icons/coin']);
                this.reward('icons/coin', one.coins, middle(this.purse));
                app.sounds.play('coins');
                break;
            case 'claimed': case 'did': case 'chest': this.earn(one, this.questButton); break;
            case 'found': this.earn(one, this.bookButton); break;
            case 'built': this.build(one, happened); break;
        }
        if (!built) this.sites.forEach(site => site.refresh());
    }

    private build(one: Extract<Happening, { type: 'built' }>, happened: Happening[]): void {
        const site = this.site(one.building), grand = one.stage === 3;
        this.busy = true;
        app.sounds.play('hammer');
        showBuild({
            fx: this.fx, scenery: this.place, site, grand, style: app.session.game.state.styles[one.building],
            landed: () => {
                app.sounds.play('land');
                this.announce(grand ? word('build.done', { building: word(one.building) }) : word('build.stage', { step: word(`${one.building}.${one.stage}`) }), site);
                this.sites.forEach(other => { if (other !== site) other.refresh(); });
            },
        });
        this.scheduleOnce(() => {
            this.busy = false;
            const levelled = happened.find(other => other.type === 'levelled'), finished = happened.find(other => other.type === 'finished') as Extract<Happening, { type: 'finished' }> | undefined;
            const next = levelled ? this.windows.open('LevelUp', levelled) : Promise.resolve();
            // A finished area opens the next one: show it on the map.
            if (finished) next.then(() => this.windows.open('Finish', { area: finished.area })).then(go => { if (go) this.windows.open('Map', { opened: go }); });
        }, grand ? LONG.grand : LONG.step);
    }

    /** A banner above the building it is about, or below it when there is no room. */
    private announce(text: string, site: Site): void {
        const stage = this.banner.parent!.parent!, foot = inside(stage, site.node.worldPosition).y, top = inside(stage, new Vec3(0, site.top)).y, most = View.instance.getVisibleSize().height / 2 - 240;
        this.banner.parent!.setPosition(0, top > most + 60 ? foot - 190 : Math.min(top + 90, most));
        this.banner.active = true;
        this.bannerLabel.string = text;
        Tween.stopAllByTarget(this.banner);
        this.banner.setScale(0.2, 0.2, 1);
        tween(this.banner).to(0.32, { scale: Vec3.ONE }, { easing: 'backOut' }).delay(1.5).to(0.2, { scale: new Vec3(1.1, 0, 1) }, { easing: 'quadIn' }).call(() => { this.banner.active = false; }).start();
    }

    target(name: string): Node[] {
        switch (name) {
            case 'site': return [this.site('boat').sign];
            case 'board': return [this.boardButton];
            case 'build': { const top = this.windows.stack[this.windows.stack.length - 1]; const go = top?.node.getChildByPath('Body/Go'); return go ? [go] : []; }
        }
        return [];
    }
}
