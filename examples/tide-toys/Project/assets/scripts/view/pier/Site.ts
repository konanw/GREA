import { _decorator, Animation, Button, Component, Label, Node, Sprite, SpriteFrame, tween, Tween, UITransform, Vec3 } from 'cc';
import { app, word } from '../app';
import { pop, squash } from '../motion';
const { ccclass, property } = _decorator;

/** One building of the pier with its sign. */
@ccclass('Site')
export class Site extends Component {
    @property building = '';
    @property(Sprite) picture: Sprite = null!;
    /** The three states of repair, then the three decorations in the order of the table. */
    @property([SpriteFrame]) states: SpriteFrame[] = [];
    @property(Node) sign: Node = null!;
    @property(Node) signTools: Node = null!;
    @property(Node) signLock: Node = null!;
    @property(Label) signLabel: Label = null!;
    /** Shown from this many finished steps on: things that move only when the building works again. */
    @property(Node) life: Node = null!;
    @property lifeFrom = 3;
    private landed: (() => void) | null = null;

    onLoad(): void {
        this.node.on(Button.EventType.CLICK, () => this.press());
        this.sign.on(Button.EventType.CLICK, () => this.press());
    }

    private press(): void {
        const { game, book } = app.session, row = book.building.get(this.building)!;
        squash(this.picture.node, 0.06);
        if (game.nextStage(this.building) && game.state.level < row.level) { app.screen.toast.say(word('toast.level', { level: row.level })); app.sounds.play('no'); return; }
        app.screen.windows.open('Build', { building: this.building });
        app.screen.guide.opened();
    }

    frame(stage: number, style: string): SpriteFrame { return this.states[stage < 3 ? stage : 3 + app.session.book.building.get(this.building)!.styles.indexOf(style)]; }

    refresh(): void {
        const { game, book } = app.session, row = book.building.get(this.building)!, stage = game.stage(this.building), next = game.nextStage(this.building), locked = game.state.level < row.level;
        this.picture.spriteFrame = this.frame(stage, game.state.styles[this.building]);
        this.life.active = stage >= this.lifeFrom;
        this.sign.active = !!next;
        if (!next) return;
        this.signTools.active = !locked;
        this.signLock.active = locked;
        this.signLabel.string = locked ? word('pier.locked', { level: row.level }) : String(next.cost);
        Tween.stopAllByTarget(this.sign);
        this.sign.setScale(Vec3.ONE);
        if (!locked && game.state.coins >= next.cost) tween(this.sign).repeatForever(tween(this.sign).to(0.45, { scale: new Vec3(1.1, 1.1, 1) }, { easing: 'sineInOut' }).to(0.45, { scale: Vec3.ONE }, { easing: 'sineInOut' })).start();
    }

    /** Drop the new building in. The clip calls onLanded on the frame it hits the planks. */
    drop(landed: () => void): void {
        this.landed = landed;
        this.refresh();
        const { life, sign } = this, alive = life.active, signed = sign.active;
        life.active = sign.active = false;
        const animation = this.picture.getComponent(Animation)!;
        animation.once(Animation.EventType.FINISHED, () => {
            life.active = alive;
            sign.active = signed;
            if (alive) pop(life, 0.6, 1.1, 0.4);
            if (signed) pop(sign, 0.3, 1.2, 0.4);
        });
        animation.play();
    }

    /** How high it reaches on the screen, with everything that moves on it. */
    get top(): number { return Math.max(...[this.picture.node, this.life].map(node => node.getComponent(UITransform)!.getBoundingBoxToWorld().yMax)); }

    /** Give a light of the effects the shape of this building. */
    shine(light: Node): void { light.getComponent(Sprite)!.spriteFrame = this.picture.spriteFrame; }

    /** Called through LandingEvents by the clip. */
    onLanded(): void { this.landed?.(); this.landed = null; }
}
