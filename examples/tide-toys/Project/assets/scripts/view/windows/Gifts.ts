import { _decorator, Component, instantiate, Label, Node, Prefab, Sprite, Vec3 } from 'cc';
import { app } from '../app';
import { middle, pop } from '../motion';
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

    /** Where the slot with this picture is on the screen. */
    where(picture: string): Vec3 | null {
        const frame = app.picture(picture), slot = this.node.children.find(one => one.getChildByName('Picture')!.getComponent(Sprite)!.spriteFrame === frame);
        return slot ? middle(slot) : null;
    }

    /** Pop up one after the other. */
    appear(first: number, step: number, each: (at: Vec3) => void): void {
        this.node.children.forEach((slot, one) => {
            slot.setScale(0, 0, 1);
            this.scheduleOnce(() => { pop(slot, 0.2, 1.35, 0.36); each(middle(slot)); }, first + one * step);
        });
    }
}
