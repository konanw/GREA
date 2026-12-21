import { _decorator, Button, Label, Node, tween, Vec3, View } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
const { ccclass, property } = _decorator;

/** An area is finished. Answers with the area that opens now. */
@ccclass('FinishWindow')
export class FinishWindow extends GameWindow {
    @property(Node) rays: Node = null!;
    @property(Label) heading: Label = null!;
    @property(Label) text: Label = null!;
    @property(Label) orders: Label = null!;
    @property(Label) merges: Label = null!;
    @property(Label) days: Label = null!;
    @property(Node) go: Node = null!;
    @property(Label) goWord: Label = null!;

    fill({ area }: { area: string }): void {
        const { game, book } = app.session, { state } = game, { areas } = book.tables, next = areas[areas.findIndex(row => row.id === area) + 1]?.id;
        this.heading.string = word(`finish.${area}`);
        this.text.string = word(`finish.${area}.text`);
        this.goWord.string = next ? word('finish.next') : word('finish.go');
        this.orders.string = String(game.count('deliver'));
        this.merges.string = String(game.count('merge'));
        this.days.string = String(Math.max(1, Math.ceil((state.finished[area] - state.startedAt) / 86400)));
        this.go.on(Button.EventType.CLICK, () => this.answer(next));
        tween(this.rays).by(12, { angle: 360 }).repeatForever().start();
        const screen = View.instance.getVisibleSize();
        for (let shot = 0; shot < 9; shot++) app.screen.over.firework(new Vec3(screen.width * (0.15 + Math.random() * 0.7), screen.height * (0.55 + Math.random() * 0.35)), 0.2 + shot * 0.3, shot);
        app.screen.over.confetti(new Vec3(screen.width / 2, screen.height * 0.7), 110);
        app.sounds.play('fanfare');
    }
}
