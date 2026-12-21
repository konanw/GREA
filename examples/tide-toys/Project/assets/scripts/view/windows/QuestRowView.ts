import { _decorator, Button, Component, Label, Node, ProgressBar, Vec3 } from 'cc';
import type { Outcome } from '../../core/game';
import { app, word } from '../app';
import { LIGHT } from '../Fx';
import { middle, squash, stamp } from '../motion';
import { Gifts } from './Gifts';
const { ccclass, property } = _decorator;

/** What a row shows: a task of today or one of the long ones. */
export interface TaskView { text: string; goal: number; coins: number; energy: number; gifts: string[]; have(): number; taken(): boolean; take(): Outcome }

@ccclass('QuestRowView')
export class QuestRowView extends Component {
    @property(Label) text: Label = null!;
    @property(ProgressBar) progress: ProgressBar = null!;
    @property(Label) count: Label = null!;
    @property(Node) gifts: Node = null!;
    @property(Node) go: Node = null!;
    @property(Node) done: Node = null!;
    private task: TaskView = null!;
    /** Called when the reward was taken. */
    changed: () => void = () => {};

    show(task: TaskView): void {
        this.task = task;
        this.text.string = task.text;
        // Three rewards have to fit between the bar and the button.
        const scale = this.gifts.getComponent(Gifts)!.show(task.gifts, task.coins, task.energy) > 2 ? 0.56 : 0.78;
        this.gifts.parent!.setScale(scale, scale, 1);
        this.go.on(Button.EventType.CLICK, () => {
            const at = middle(this.go);
            app.screen.paying = { gifts: this.gifts.getComponent(Gifts)! };
            const { ok } = task.take();
            app.screen.paying = null;
            this.refresh();
            if (ok) {
                const { over } = app.screen;
                app.sounds.play('coins');
                stamp(this.done);
                squash(this.node, 0.03);
                over.shot({ picture: 'shock', at, tint: LIGHT.mint, from: 0.3, to: 1.1, time: 0.4, delay: 0.12, hold: 0.2, solid: true });
                over.burst({ pictures: ['bit-star'], at, count: 9, tints: [LIGHT.gold, LIGHT.mint], speed: [240, 560], size: [22, 38], life: [0.45, 0.8], gravity: 900, start: 30, delay: 0.12 });
                // Light runs along the row.
                for (let step = 0; step < 6; step++) over.shot({ picture: 'sparkle', at: new Vec3(middle(this.node).x - 250 + step * 84, middle(this.node).y + (step % 2 ? 26 : -26)), tint: LIGHT.gold, from: 0.08, to: 0.3, time: 0.4, delay: step * 0.04, spin: 60, solid: true });
            }
            this.changed();
        });
        this.refresh();
    }

    private refresh(): void {
        const { task } = this, have = Math.min(task.goal, task.have()), taken = task.taken();
        this.progress.progress = have / task.goal;
        this.count.string = `${have} / ${task.goal}`;
        this.go.active = !taken && have >= task.goal;
        this.done.active = taken;
    }
}

export const questText = (counter: string, goal: number): string => word('quest.' + counter, { goal, level: app.session.book.rules.fineLevel });
