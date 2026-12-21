import { _decorator, Button, Label, Node, tween, Vec3, View } from 'cc';
import { app, word } from '../app';
import { Fx, LIGHT } from '../Fx';
import { GameWindow } from '../GameWindow';
import { middle, pop, squash } from '../motion';
const { ccclass, property } = _decorator;

/** An area is finished. Answers with the area that opens now. */
@ccclass('FinishWindow')
export class FinishWindow extends GameWindow {
    @property(Node) rays: Node = null!;
    @property(Node) keeper: Node = null!;
    @property(Label) heading: Label = null!;
    @property(Label) text: Label = null!;
    @property(Label) orders: Label = null!;
    @property(Label) merges: Label = null!;
    @property(Label) days: Label = null!;
    @property(Node) go: Node = null!;
    @property(Label) goWord: Label = null!;
    /** The sky behind the window: fireworks end with it and never cover the words. */
    @property(Fx) sky: Fx = null!;

    fill({ area }: { area: string }): void {
        const { game, book } = app.session, { state } = game, { areas } = book.tables, next = areas[areas.findIndex(row => row.id === area) + 1]?.id, { sky, go, keeper, rays } = this;
        this.heading.string = word(`finish.${area}`);
        this.text.string = word(`finish.${area}.text`);
        this.goWord.string = next ? word('finish.next') : word('finish.go');
        go.on(Button.EventType.CLICK, () => this.answer(next));
        go.active = false;
        tween(rays).by(12, { angle: 360 }).repeatForever().start();
        app.sounds.play('fanfare');

        const screen = View.instance.getVisibleSize();
        // Around the window, left and right in turn.
        const rocket = (delay: number, turn: number) => sky.firework(new Vec3(screen.width * (turn % 2 ? 0.55 + Math.random() * 0.4 : 0.05 + Math.random() * 0.4), screen.height * (0.84 + Math.random() * 0.1)), delay, turn);
        for (let turn = 0; turn < 6; turn++) rocket(0.42 + turn * 0.26, turn);
        let turn = 6;
        this.schedule(() => rocket(0.4, turn++), 0.85, 40, 2);

        this.scheduleOnce(() => {
            const at = middle(keeper), { over } = app.screen;
            sky.shot({ picture: 'shock', at, tint: LIGHT.gold, from: 1, to: 5, time: 0.7, hold: 0.2 });
            over.cannon(new Vec3(at.x - 330, at.y - 420), 40, [60, 84]);
            over.cannon(new Vec3(at.x + 330, at.y - 420), 40, [96, 120]);
            over.burst({ pictures: ['icons/heart'], at, count: 8, tints: [LIGHT.white], speed: [320, 620], angle: [30, 150], size: [34, 58], life: [0.9, 1.4], gravity: 420, drag: 1.7, spin: 120, start: 60 });
        }, 0.27);
        const hop = () => tween(keeper).by(0.2, { position: new Vec3(0, 34) }, { easing: 'quadOut' }).by(0.18, { position: new Vec3(0, -34) }, { easing: 'quadIn' }).call(() => squash(keeper, 0.07)).start();
        this.schedule(hop, 0.9, 40, 0.3);

        // The numbers count up one after the other.
        const numbers: [Label, number][] = [[this.orders, game.count('deliver')], [this.merges, game.count('merge')], [this.days, Math.max(1, Math.ceil((state.finished[area] - state.startedAt) / 86400))]];
        numbers.forEach(([label, goal], one) => {
            label.string = '0';
            const count = { value: 0 };
            tween(count).delay(0.6 + one * 0.3).to(0.4, { value: goal }, { easing: 'quadOut', onUpdate: () => { if (label.isValid) label.string = String(Math.round(count.value)); } }).call(() => {
                if (!label.isValid) return;
                pop(label.node, 0.7, 1.3, 0.3);
                app.sounds.play('clink', 0.8);
            }).start();
        });
        this.scheduleOnce(() => { go.active = true; pop(go, 0.4, 1.15, 0.35); }, 1.7);
    }
}
