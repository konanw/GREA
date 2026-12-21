import { _decorator, Button, Component, Label, Node, ProgressBar } from 'cc';
import type { QuestRow } from '../../core/tables';
import { app, word } from '../app';
import { middle } from '../motion';
import { Gifts } from './Gifts';
const { ccclass, property } = _decorator;

@ccclass('QuestRowView')
export class QuestRowView extends Component {
    @property(Label) text: Label = null!;
    @property(ProgressBar) progress: ProgressBar = null!;
    @property(Label) count: Label = null!;
    @property(Node) gifts: Node = null!;
    @property(Node) go: Node = null!;
    @property(Node) done: Node = null!;
    private quest: QuestRow = null!;

    show(quest: QuestRow): void {
        this.quest = quest;
        this.text.string = word('quest.' + quest.counter, { goal: quest.goal });
        this.gifts.getComponent(Gifts)!.show(quest.gifts, quest.coins, quest.energy);
        this.go.on(Button.EventType.CLICK, () => {
            const at = middle(this.go);
            if (app.session.run((game, now) => game.claim(quest.id, now)).ok) { app.screen.fx.shot({ picture: 'burst', at, from: 0.3, to: 1.6, time: 0.4, spin: 20 }); app.sounds.play('coins'); }
            this.refresh();
        });
        this.refresh();
    }

    private refresh(): void {
        const { game } = app.session, have = Math.min(this.quest.goal, game.count(this.quest.counter)), claimed = game.state.claimed.includes(this.quest.id);
        this.progress.progress = have / this.quest.goal;
        this.count.string = `${have} / ${this.quest.goal}`;
        this.go.active = !claimed && have >= this.quest.goal;
        this.done.active = claimed;
    }
}
