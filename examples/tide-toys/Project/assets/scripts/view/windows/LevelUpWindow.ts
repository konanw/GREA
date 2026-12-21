import { _decorator, Button, Label, Node, tween, Vec3 } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
import { middle, pop } from '../motion';
import { Gifts } from './Gifts';
const { ccclass, property } = _decorator;

@ccclass('LevelUpWindow')
export class LevelUpWindow extends GameWindow {
    @property(Node) rays: Node = null!;
    @property(Node) medal: Node = null!;
    @property(Label) level: Label = null!;
    @property(Label) text: Label = null!;
    @property(Label) opens: Label = null!;
    @property(Node) gifts: Node = null!;
    @property(Node) go: Node = null!;

    fill(up: { level: number; coins: number; energy: number; gifts: string[] }): void {
        this.level.string = String(up.level);
        this.text.string = word('levelup.text', { level: up.level });
        const opened = app.session.book.tables.buildings.find(row => row.level === up.level);
        this.opens.string = opened ? word('levelup.opens', { building: word(opened.id) }) : '';
        this.gifts.getComponent(Gifts)!.show(up.gifts, up.coins, up.energy);
        this.go.on(Button.EventType.CLICK, () => this.close());
        tween(this.rays).by(9, { angle: 360 }).repeatForever().start();
        this.scheduleOnce(() => {
            pop(this.medal, 0.2, 1.35, 0.5);
            const at = middle(this.medal);
            app.screen.fx.shot({ picture: 'burst', at, from: 0.6, to: 3, time: 0.5, spin: 20 });
            app.screen.fx.confetti(new Vec3(at.x, at.y + 40), 70);
            app.sounds.play('levelup');
        }, 0.18);
    }
}
