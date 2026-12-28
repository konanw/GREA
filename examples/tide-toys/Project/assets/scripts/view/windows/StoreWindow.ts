import { _decorator, Button, instantiate, Label, Node, Prefab, Sprite } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
const { ccclass, property } = _decorator;

@ccclass('StoreWindow')
export class StoreWindow extends GameWindow {
    @property(Node) shelf: Node = null!;
    @property(Prefab) slot: Prefab = null!;
    @property(Node) widen: Node = null!;
    @property(Label) price: Label = null!;
    @property(Label) most: Label = null!;

    fill(): void {
        this.widen.on(Button.EventType.CLICK, () => {
            const { reason } = app.session.run(game => game.widen());
            if (reason) { app.screen.toast.say(word('toast.coins')); app.sounds.play('no'); }
            this.refresh();
        });
        this.refresh();
    }

    private refresh(): void {
        const { game, book } = app.session, { state } = game, most = book.rules.storeSlots + book.rules.storePrices.length;
        this.shelf.removeAllChildren();
        for (let at = 0; at < most; at++) {
            const node = instantiate(this.slot), item = state.store[at], picture = node.getChildByName('Picture')!;
            picture.active = !!item;
            if (item) picture.getComponent(Sprite)!.spriteFrame = app.picture('items/' + item);
            node.getChildByName('Lock')!.active = at >= state.storeSlots;
            node.on(Button.EventType.CLICK, () => {
                if (!state.store[at]) return;
                if (app.session.run(one => one.fetch(at)).reason) { app.screen.toast.say(word('toast.nospace')); app.sounds.play('no'); }
                this.refresh();
            });
            this.shelf.addChild(node);
        }
        const price = book.rules.storePrices[state.storeSlots - book.rules.storeSlots];
        this.widen.active = price !== undefined;
        this.most.node.active = price === undefined;
        this.price.string = String(price ?? '');
        this.widen.getComponent(Sprite)!.spriteFrame = app.picture(state.coins >= (price ?? 0) ? 'ui/button-coral' : 'ui/button-grey');
    }
}
