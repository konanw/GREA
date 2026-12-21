import { _decorator, Button, Color, instantiate, Label, Node, Prefab, Sprite, UITransform, Vec3 } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
import { LIGHT } from '../Fx';
import { middle, pop, squash } from '../motion';
import { Gifts } from './Gifts';
const { ccclass, property } = _decorator;

/** The item book: one page for each chain. What the player has not had yet is a shadow; seeing more of a chain brings rewards. */
@ccclass('BookWindow')
export class BookWindow extends GameWindow {
    @property(Label) chain: Label = null!;
    @property(Label) source: Label = null!;
    @property(Node) list: Node = null!;
    @property(Prefab) entry: Prefab = null!;
    @property(Node) before: Node = null!;
    @property(Node) after: Node = null!;
    @property(Node) prize: Node = null!;
    @property(Label) prizeText: Label = null!;
    @property(Node) prizeGifts: Node = null!;
    @property(Node) prizeGo: Node = null!;
    private pages: string[] = [];
    private page = 0;
    private item = '';
    private reward = '';

    fill({ item }: { item?: string }): void {
        const { book, game } = app.session, waits = game.findable()[0];
        this.item = item ?? '';
        this.pages = [...book.toyChains];
        const chain = item ? book.row(item).chain : waits ? book.tables.collection.find(row => row.id === waits)!.chain : this.pages[0];
        // Tools, snacks and the like have a page only when asked for.
        if (!this.pages.includes(chain)) this.pages.push(chain);
        this.page = this.pages.indexOf(chain);
        const turn = (by: number) => { this.page = (this.page + by + this.pages.length) % this.pages.length; app.sounds.play('tick'); this.show(); };
        this.before.on(Button.EventType.CLICK, () => turn(-1));
        this.after.on(Button.EventType.CLICK, () => turn(1));
        this.prizeGo.on(Button.EventType.CLICK, () => {
            const at = middle(this.prizeGo), { over } = app.screen;
            app.screen.paying = { gifts: this.prizeGifts.getComponent(Gifts)! };
            const { ok } = app.session.run(one => one.find(this.reward));
            app.screen.paying = null;
            this.show();
            if (!ok) return;
            app.sounds.play('gift');
            over.impact(at, 1, LIGHT.amber, LIGHT.coral, ['bit-star']);
            over.confetti(middle(this.prize), 30);
            squash(this.prize, 0.04);
            // The things the player has found jump for joy, one after the other.
            this.list.children.forEach((node, turn) => {
                if (!app.session.game.state.seen.includes(app.session.book.chain(this.pages[this.page])[turn].id)) return;
                const picture = node.getChildByName('Picture')!;
                this.scheduleOnce(() => {
                    if (!picture.isValid) return;
                    pop(picture, 0.8, 1.32, 0.4);
                    over.shot({ picture: 'rays', at: middle(picture), tint: LIGHT.gold, from: 0.2, to: 0.62, time: 0.5, spin: 50, hold: 0.5, solid: true, behind: node });
                    over.shot({ picture: 'sparkle', at: new Vec3(middle(picture).x + 34, middle(picture).y + 34), tint: LIGHT.gold, from: 0.1, to: 0.34, time: 0.45, spin: 60, solid: true });
                }, 0.08 + turn * 0.06);
            });
        });
        this.show();
    }

    private show(): void {
        const { book, game } = app.session, name = this.pages[this.page], from = book.sourceOf(name), rows = book.chain(name);
        this.chain.string = word('chain.' + name);
        this.source.string = from ? word('book.from', { source: word('chain.' + from) }) : word('book.tool.' + rows[0].kind);
        this.list.removeAllChildren();
        for (const one of rows) {
            const node = instantiate(this.entry), seen = game.state.seen.includes(one.id), picture = node.getChildByName('Picture')!.getComponent(Sprite)!;
            picture.spriteFrame = app.picture('items/' + one.id);
            picture.color = seen ? Color.WHITE : new Color(70, 52, 44, 150);
            node.getChildByName('Name')!.getComponent(Label)!.string = seen ? word(one.id) : '?';
            node.getChildByName('Level')!.getComponent(Label)!.string = String(one.level);
            node.getChildByName('Here')!.active = one.id === this.item;
            this.list.addChild(node);
        }
        const next = book.tables.collection.find(row => row.chain === name && !game.state.collected.includes(row.id)), prizes = book.tables.collection.some(row => row.chain === name);
        this.prize.active = prizes;
        this.prizeGifts.active = !!next;
        this.reward = next?.id ?? '';
        const have = rows.filter(row => game.state.seen.includes(row.id)).length;
        this.prizeText.string = next ? word('book.prize', { count: Math.min(have, next.upTo), goal: next.upTo }) : word('book.complete');
        this.prizeText.node.setPosition(next ? -150 : 0, 0);
        this.prizeText.node.getComponent(UITransform)!.width = next ? 230 : 480;
        if (next) this.prizeGifts.getComponent(Gifts)!.show(next.gifts, next.coins);
        this.prizeGo.active = !!next && game.findable().includes(next.id);
    }
}
