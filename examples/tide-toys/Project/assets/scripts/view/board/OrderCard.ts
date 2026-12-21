import { _decorator, Button, Component, Label, Node, Sprite, tween, Tween, UIOpacity, Vec3 } from 'cc';
import { app } from '../app';
import { pop, squash } from '../motion';
const { ccclass, property } = _decorator;

/** A customer and what they want. */
@ccclass('OrderCard')
export class OrderCard extends Component {
    @property(Node) body: Node = null!;
    @property(Sprite) card: Sprite = null!;
    @property(Sprite) person: Sprite = null!;
    @property([Sprite]) wants: Sprite[] = [];
    @property([Node]) ticks: Node[] = [];
    @property(Label) coins: Label = null!;
    @property(Node) deliver: Node = null!;
    /** The present of a passer-by in a festive mood. */
    @property(Node) gift: Node = null!;
    @property(Sprite) giftPicture: Sprite = null!;
    place = 0;
    /** Who stands here now. */
    customer = '';
    private order: string | null = null;
    private isReady = false;
    /** The customer got everything and is about to go; the state already has the next order here. */
    private served = false;
    /** Still on the way in: the button waits, or a touch would meet a card that is no longer there. */
    private walking = false;

    onLoad(): void {
        this.deliver.on(Button.EventType.CLICK, () => app.session.run((game, now) => game.deliver(this.place, now)));
        this.wants.forEach((want, at) => want.node.on(Button.EventType.CLICK, () => {
            if (this.order) app.screen.windows.open('Book', { item: app.session.game.order(this.order).wants[at] });
        }));
    }

    /** Show an order; the customer walks in when the order is new. */
    set(order: string | null, walk: boolean): void {
        this.order = order;
        this.isReady = this.served = false;
        this.walking = walk && !!order;
        const last = this.customer;
        this.customer = '';
        this.node.active = !!order;
        if (!order) return;
        const row = app.session.game.order(order);
        this.customer = app.screen.visitor(row.customer, last);
        this.person.spriteFrame = app.screen.portrait(this.customer);
        this.coins.string = String(row.coins);
        this.gift.active = !!row.gifts?.length;
        if (row.gifts?.length) this.giftPicture.spriteFrame = app.picture('items/' + row.gifts[0]);
        this.wants.forEach((want, at) => {
            want.node.active = at < row.wants.length;
            if (at < row.wants.length) want.spriteFrame = app.picture('items/' + row.wants[at]);
            want.node.setPosition(row.wants.length === 1 ? 0 : at ? 50 : -50, want.node.position.y);
        });
        this.refresh();
        const veil = this.body.getComponent(UIOpacity)!;
        Tween.stopAllByTarget(this.body);
        veil.opacity = 255;
        this.body.setPosition(0, 0);
        if (walk) {
            this.body.setPosition(0, 320);
            tween(this.body).to(0.42, { position: Vec3.ZERO }, { easing: 'backOut' }).call(() => { this.walking = false; squash(this.body, 0.06); this.refresh(); }).start();
        }
    }

    refresh(): void {
        if (!this.order || this.served) return;
        const { game } = app.session, row = app.session.game.order(this.order), left = game.state.cells.filter(cell => cell && !cell.sand).map(cell => cell!.item);
        row.wants.forEach((want, at) => { const found = left.indexOf(want); this.ticks[at].active = found >= 0; if (found >= 0) left.splice(found, 1); });
        const ready = !!game.ready(this.place), open = ready && !this.walking;
        this.card.spriteFrame = app.picture(ready ? 'ui/card-ready' : row.gifts?.length ? 'ui/card-festive' : 'ui/card');
        this.deliver.active = open;
        if (open && !this.isReady) { pop(this.deliver, 0.3, 1.3, 0.4); app.sounds.play('ready'); }
        this.isReady = open;
    }

    serve(): void { this.served = true; this.deliver.active = false; }

    /** Happy, and off. */
    leave(): Promise<void> {
        return new Promise(done => {
            Tween.stopAllByTarget(this.body);
            tween(this.body).to(0.12, { position: new Vec3(0, 34) }, { easing: 'quadOut' }).to(0.12, { position: Vec3.ZERO }, { easing: 'quadIn' })
                .to(0.12, { position: new Vec3(0, 26) }, { easing: 'quadOut' }).to(0.12, { position: Vec3.ZERO }, { easing: 'quadIn' }).delay(0.12)
                .to(0.26, { position: new Vec3(0, 330) }, { easing: 'backIn' }).call(() => done()).start();
        });
    }
}
