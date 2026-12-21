import { _decorator, Component, director, Node, SpriteFrame, Vec3 } from 'cc';
import type { Happening } from '../core/game';
import { app, word } from './app';
import { Curtain } from './Curtain';
import { Fx } from './Fx';
import { Guide } from './Guide';
import { Toast } from './Toast';
import { TopBar } from './TopBar';
import { Windows } from './Windows';
const { ccclass, property } = _decorator;

/** What the board and the pier have in common: the bar at the top, windows, effects and the introduction. */
@ccclass('GameScreen')
export abstract class GameScreen extends Component {
    /** The layer that shakes. */
    @property(Node) stage: Node = null!;
    @property(Node) topBar: Node = null!;
    @property(Fx) fx: Fx = null!;
    /** Effects in front of the windows. */
    @property(Fx) over: Fx = null!;
    @property(Windows) windows: Windows = null!;
    @property(Toast) toast: Toast = null!;
    @property(Guide) guide: Guide = null!;
    @property(Node) curtain: Node = null!;
    abstract readonly screenName: string;
    private stop: (() => void) | null = null;
    private leaving = false;

    get top(): TopBar { return this.topBar.getComponent(TopBar)!; }

    onLoad(): void {
        app.screen = this;
        app.go = name => this.leave(name);
    }

    start(): void {
        this.stop = app.session.listen(happened => { this.show(happened); this.guide.happened(happened); });
        this.open();
        this.curtain.getComponent(Curtain)!.rise();
        this.scheduleOnce(() => this.arrived(), 0.45);
        this.schedule(() => this.dawn(), 5);
    }

    onDestroy(): void { this.stop?.(); }

    /** Fill the screen from the state. */
    protected abstract open(): void;

    /** Show what a command did. */
    protected abstract show(happened: Happening[]): void;

    /** What the introduction points at. */
    abstract target(name: string): Node[];

    /** Picture of a customer. */
    portrait(_name: string): SpriteFrame | null { return null; }

    /** Who comes for an order: the customer it names, or somebody else while that one is still here or has only just left. */
    visitor(name: string, _last: string): string { return name; }

    /** New tasks at the beginning of a day; the game may stay open over midnight. */
    private dawn(): void { if (app.session.day > app.session.game.state.daily.day) app.session.run(game => game.begin(app.session.day)); }

    protected arrived(): void {
        const { session } = app;
        this.dawn();
        if (session.notice) {
            const text = 'notice.' + session.notice;
            session.notice = '';
            this.windows.open('Notice', { title: 'notice.title', text }).then(() => this.guide.begin());
            return;
        }
        this.guide.begin();
    }

    private leave(name: string): void {
        if (this.leaving) return;
        this.leaving = true;
        this.guide.leaving();
        app.sounds.play('wave');
        this.curtain.getComponent(Curtain)!.fall(async () => {
            if (name === 'pier') {
                try { app.areaPrefab = await app.fetchArea(app.area); } catch (error) {
                    // Without a network the other areas may be missing: stay here.
                    console.warn(error);
                    this.leaving = false;
                    this.curtain.getComponent(Curtain)!.rise();
                    this.toast.say(word('loading.failed'));
                    return;
                }
            }
            director.loadScene(name === 'pier' ? 'Pier' : 'Board');
        });
    }

    /** Coins and energy that are on their way to the top bar. */
    protected reward(picture: string, amount: number, from: Node | Vec3): void {
        if (!amount) return;
        const at = from instanceof Node ? from.worldPosition.clone() : from, goal = picture === 'icons/coin' ? this.top.coinIcon : picture === 'icons/energy' ? this.top.energyIcon : this.top.levelIcon;
        this.top.expect(picture);
        (this.windows.stack.length ? this.over : this.fx).fly(picture, at, goal, Math.max(3, Math.min(9, Math.ceil(amount / 6))), () => this.top.settle(picture));
    }
}
