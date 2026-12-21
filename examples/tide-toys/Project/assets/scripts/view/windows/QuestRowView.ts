import { _decorator, Button, Component, Label, Node, ProgressBar } from 'cc';
import type { Outcome } from '../../core/game';
import { app, word } from '../app';
import { middle } from '../motion';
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
            if (task.take().ok) { app.screen.over.taken(at); app.sounds.play('coins'); }
            this.refresh();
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
