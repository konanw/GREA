import { _decorator, Color, instantiate, Label, Node, Prefab, Sprite } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
const { ccclass, property } = _decorator;

/** All levels of one chain; what the player has not had yet is a shadow. */
@ccclass('BookWindow')
export class BookWindow extends GameWindow {
    @property(Label) chain: Label = null!;
    @property(Label) source: Label = null!;
    @property(Node) list: Node = null!;
    @property(Prefab) entry: Prefab = null!;

    fill({ item }: { item: string }): void {
        const { book, game } = app.session, row = book.row(item), from = book.sourceOf(row.chain);
        this.chain.string = word('chain.' + row.chain);
        this.source.string = from ? word('book.from', { source: word('chain.' + from) }) : '';
        for (const one of book.chain(row.chain)) {
            const node = instantiate(this.entry), seen = game.state.seen.includes(one.id), picture = node.getChildByName('Picture')!.getComponent(Sprite)!;
            picture.spriteFrame = app.picture('items/' + one.id);
            picture.color = seen ? Color.WHITE : new Color(70, 52, 44, 150);
            node.getChildByName('Name')!.getComponent(Label)!.string = seen ? word(one.id) : '?';
            node.getChildByName('Level')!.getComponent(Label)!.string = String(one.level);
            node.getChildByName('Here')!.active = one.id === item;
            this.list.addChild(node);
        }
    }
}
