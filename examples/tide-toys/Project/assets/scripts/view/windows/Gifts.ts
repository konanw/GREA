import { _decorator, Component, instantiate, Label, Node, Prefab, Sprite } from 'cc';
import { app } from '../app';
const { ccclass, property } = _decorator;

/** A row of rewards: coins, energy and items. */
@ccclass('Gifts')
export class Gifts extends Component {
    @property(Prefab) slot: Prefab = null!;

    /** Gives the number of slots. */
    show(items: string[], coins = 0, energy = 0): number {
        this.node.removeAllChildren();
        const add = (picture: string, text: string) => {
            const node: Node = instantiate(this.slot);
            node.getChildByName('Picture')!.getComponent(Sprite)!.spriteFrame = app.picture(picture);
            node.getChildByName('Count')!.getComponent(Label)!.string = text;
            this.node.addChild(node);
        };
        if (coins) add('icons/coin', '+' + coins);
        if (energy) add('icons/energy', '+' + energy);
        const counts = new Map<string, number>();
        items.forEach(item => counts.set(item, (counts.get(item) ?? 0) + 1));
        counts.forEach((count, item) => add('items/' + item, count > 1 ? '×' + count : ''));
        return this.node.children.length;
    }
}
