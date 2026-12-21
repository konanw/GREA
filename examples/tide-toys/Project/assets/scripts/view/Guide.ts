import { _decorator, Component, EventTouch, Node, RichText, Sprite, tween, Tween, UITransform, Vec3 } from 'cc';
import type { Happening } from '../core/game';
import { app, word } from './app';
import { inside, middle, pop } from './motion';
const { ccclass, property } = _decorator;

/** Leads through the first minutes. A round hole shows what to touch; everything else is out of reach until then. */
@ccclass('Guide')
export class Guide extends Component {
    /** The node with the inverted round mask. */
    @property(Node) hole: Node = null!;
    @property(Node) shade: Node = null!;
    @property(Node) hand: Node = null!;
    @property(Node) talk: Node = null!;
    @property(RichText) text: RichText = null!;
    @property(Sprite) face: Sprite = null!;
    @property(Node) more: Node = null!;
    private targets: Node[] = [];
    private waiting = false;

    private get step() { return app.guide[app.session.game.state.guide]; }

    get running(): boolean { return this.node.active; }

    /** Whether it waits for the player, not for an animation. */
    get ready(): boolean { return this.node.active && !this.waiting; }

    onLoad(): void {
        for (const type of [Node.EventType.TOUCH_START, Node.EventType.TOUCH_MOVE, Node.EventType.TOUCH_END, Node.EventType.TOUCH_CANCEL]) this.node.on(type, this.touched, this);
    }

    begin(): void {
        const step = this.step;
        if (!step || step.scene !== app.screen.screenName) { this.node.active = false; return; }
        this.targets = step.target ? app.screen.target(step.target) : [];
        // A save from the middle of a step may already be past what it points at.
        if (step.target && !this.targets.length) { if (step.target === 'build') this.node.active = false; else this.next(); return; }
        this.node.active = true;
        this.waiting = false;
        this.talk.active = !!step.say;
        this.more.active = !step.target;
        if (step.say) {
            this.text.string = word(step.say);
            this.face.spriteFrame = app.picture(step.happy ? 'people/keeper-happy' : 'people/keeper');
            pop(this.talk, 0.7, 1.05, 0.3);
        }
        this.aim();
    }

    private aim(): void {
        const box = this.hole.getComponent(UITransform)!, places = this.targets.map(node => inside(this.node, middle(node)));
        this.hand.active = places.length > 0;
        Tween.stopAllByTarget(this.hand);
        if (!places.length) { box.setContentSize(0, 0); this.talk.setPosition(0, -120); return; }
        const last = places[places.length - 1], centre = new Vec3((places[0].x + last.x) / 2, (places[0].y + last.y) / 2);
        const size = Math.max(...this.targets.map(node => Math.max(node.getComponent(UITransform)!.width, node.getComponent(UITransform)!.height))) * 1.3 + Vec3.distance(places[0], last);
        this.hole.setPosition(centre);
        // The dim picture inside the mask must stay where the screen is.
        this.shade.setPosition(-centre.x, -centre.y);
        box.setContentSize(size * 3, size * 3);
        tween(box).to(0.35, { width: size, height: size }, { easing: 'quadOut' }).start();
        const half = this.node.getComponent(UITransform)!.height / 2;
        this.talk.setPosition(0, centre.y > 0 ? Math.max(centre.y - size / 2 - 250, -half + 230) : Math.min(centre.y + size / 2 + 250, half - 330));
        const down = new Vec3(26, -34);
        if (places.length > 1) {
            this.hand.setPosition(places[0].clone().add(down));
            tween(this.hand).repeatForever(tween(this.hand).to(0.15, { scale: new Vec3(0.86, 0.86, 1) }).to(0.7, { position: last.clone().add(down) }, { easing: 'sineInOut' })
                .to(0.15, { scale: Vec3.ONE }).delay(0.25).call(() => this.hand.setPosition(places[0].clone().add(down)))).start();
        } else {
            this.hand.setPosition(last.clone().add(down));
            tween(this.hand).repeatForever(tween(this.hand).to(0.3, { scale: new Vec3(0.82, 0.82, 1) }, { easing: 'sineIn' }).to(0.4, { scale: Vec3.ONE }, { easing: 'sineOut' })).start();
        }
    }

    private touched(event: EventTouch): void {
        const step = this.step;
        if (!step) return;
        if (!step.target) { if (event.type === Node.EventType.TOUCH_END) this.next(); return; }
        const at = event.getUILocation(), start = event.getUIStartLocation(), within = (x: number, y: number) => this.targets.some(node => node.getComponent(UITransform)!.getBoundingBoxToWorld().contains({ x, y } as any));
        // Let the touch through to what is below when it began on a target.
        if (!this.waiting && within(start.x, start.y)) event.preventSwallow = true;
        else if (event.type === Node.EventType.TOUCH_START && !within(at.x, at.y)) pop(this.hand, 0.8, 1.2, 0.3);
    }

    happened(happened: Happening[]): void {
        const until = this.step?.until;
        if (this.node.active && until && happened.some(one => one.type === until)) this.later();
    }

    /** The screen opened the window the step asked for. */
    opened(): void { if (this.node.active && this.step?.until === 'window') this.later(0.35); }

    leaving(): void {
        if (this.step?.until === 'scene' && this.step.scene === app.screen.screenName) app.session.guided(app.session.game.state.guide + 1);
        this.node.active = false;
    }

    private later(seconds = 0.8): void {
        this.waiting = true;
        this.hand.active = this.talk.active = false;
        this.hole.getComponent(UITransform)!.setContentSize(3000, 3000);
        app.session.guided(app.session.game.state.guide + 1);
        const { scene, target } = this.step ?? {};
        // After a building is finished the screen has something to show first.
        this.scheduleOnce(() => this.begin(), scene === 'pier' && target === 'board' ? 3.6 : seconds);
    }

    private next(): void { app.session.guided(app.session.game.state.guide + 1); this.begin(); }
}
