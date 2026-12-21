import { _decorator, Button, instantiate, Label, Node, ProgressBar, tween, Tween, Vec3, View } from 'cc';
import type { Happening } from '../../core/game';
import { app, word } from '../app';
import { GameScreen } from '../GameScreen';
import { middle, pop, shake } from '../motion';
import { Area } from './Area';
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
        app.sounds.sing('music-pier');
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
                if (!built) this.fx.shot({ picture: 'glow', at: middle(this.purse), from: 0.5, to: 3, time: 0.4 });
                this.reward('icons/coin', one.coins, middle(this.purse));
                app.sounds.play('coins');
                break;
            case 'claimed': case 'did': this.reward('icons/coin', one.coins, middle(this.questButton)); this.reward('icons/energy', one.energy, middle(this.questButton)); break;
            case 'chest': this.reward('icons/coin', one.coins, middle(this.questButton)); break;
            case 'found': this.reward('icons/coin', one.coins, middle(this.bookButton)); break;
            case 'built': this.build(one, happened); break;
        }
        if (!built) this.sites.forEach(site => site.refresh());
    }

    private build(one: Extract<Happening, { type: 'built' }>, happened: Happening[]): void {
        const site = this.site(one.building), at = site.node.worldPosition.clone(), grand = one.stage === 3;
        this.busy = true;
        app.sounds.play('hammer');
        // First the hammers and the dust, then the new building falls out of the sky.
        for (let blow = 0; blow < 5; blow++) this.scheduleOnce(() => {
            const place = new Vec3(at.x + (Math.random() - 0.5) * 220, at.y + 40 + Math.random() * 170);
            this.fx.shot({ picture: 'puff', at: place, from: 0.5, to: 1.35, time: 0.55, solid: true, spin: 30 });
            this.fx.shot({ picture: 'burst', at: place, from: 0.2, to: 0.8, time: 0.25, spin: 40 });
            shake(this.stage, 5, 0.15);
        }, blow * 0.16);
        this.scheduleOnce(() => site.drop(() => {
            this.fx.landed(at, grand);
            shake(this.stage, grand ? 26 : 17, 0.5);
            app.sounds.play('land');
            if (grand) this.scheduleOnce(() => app.sounds.play('fanfare'), 0.25);
            this.announce(grand ? word('build.done', { building: word(one.building) }) : word('build.stage', { step: word(`${one.building}.${one.stage}`) }));
            this.sites.forEach(other => { if (other !== site) other.refresh(); });
        }), 0.85);
        this.scheduleOnce(() => {
            this.busy = false;
            const levelled = happened.find(other => other.type === 'levelled'), finished = happened.find(other => other.type === 'finished') as Extract<Happening, { type: 'finished' }> | undefined;
            const next = levelled ? this.windows.open('LevelUp', levelled) : Promise.resolve();
            // A finished area opens the next one: show it on the map.
            if (finished) next.then(() => this.windows.open('Finish', { area: finished.area })).then(go => { if (go) this.windows.open('Map', { opened: go }); });
        }, grand ? 3.6 : 3);
    }

    private announce(text: string): void {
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
