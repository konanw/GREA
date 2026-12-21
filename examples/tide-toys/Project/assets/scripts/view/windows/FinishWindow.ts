import { _decorator, Button, Label, Node, tween, Vec3, View } from 'cc';
import { app } from '../app';
import { GameWindow } from '../GameWindow';
const { ccclass, property } = _decorator;

/** The end of the first part. The game can be played on. */
@ccclass('FinishWindow')
export class FinishWindow extends GameWindow {
    @property(Node) rays: Node = null!;
    @property(Label) orders: Label = null!;
    @property(Label) merges: Label = null!;
    @property(Label) days: Label = null!;
    @property(Node) go: Node = null!;

    fill(): void {
        const { game } = app.session, { state } = game;
        this.orders.string = String(state.delivered.length);
        this.merges.string = String(game.count('merge'));
        this.days.string = String(Math.max(1, Math.ceil((state.finishedAt - state.startedAt) / 86400)));
        this.go.on(Button.EventType.CLICK, () => this.close());
        tween(this.rays).by(12, { angle: 360 }).repeatForever().start();
        const screen = View.instance.getVisibleSize();
        for (let shot = 0; shot < 9; shot++) app.screen.fx.firework(new Vec3(screen.width * (0.15 + Math.random() * 0.7), screen.height * (0.55 + Math.random() * 0.35)), 0.2 + shot * 0.3, shot);
        app.screen.fx.confetti(new Vec3(screen.width / 2, screen.height * 0.7), 110);
        app.sounds.play('fanfare');
    }
}
