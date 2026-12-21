import { _decorator, Button, Label, Node } from 'cc';
import { word } from '../app';
import { GameWindow } from '../GameWindow';
const { ccclass, property } = _decorator;

/** A text with one button, or a question with two. */
@ccclass('NoticeWindow')
export class NoticeWindow extends GameWindow {
    @property(Label) heading: Label = null!;
    @property(Label) text: Label = null!;
    @property(Node) yes: Node = null!;
    @property(Node) no: Node = null!;

    fill({ title, text, ask = false }: { title: string; text: string; ask?: boolean }): void {
        this.heading.string = word(title);
        this.text.string = word(text);
        this.no.active = ask;
        this.yes.setPosition(ask ? 135 : 0, this.yes.position.y);
        this.yes.on(Button.EventType.CLICK, () => this.answer(true));
        this.no.on(Button.EventType.CLICK, () => this.answer(false));
    }
}
