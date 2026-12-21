import { _decorator, Button, instantiate, Label, Node, Prefab, Sprite, Toggle } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
import { middle, pop } from '../motion';
import { Gifts } from './Gifts';
import { questText, QuestRowView, TaskView } from './QuestRowView';
const { ccclass, property } = _decorator;

/** Tasks of today, with a chest for all of them, and the long tasks. */
@ccclass('QuestsWindow')
export class QuestsWindow extends GameWindow {
    @property(Toggle) todayTab: Toggle = null!;
    @property(Toggle) longTab: Toggle = null!;
    @property(Node) todayBadge: Node = null!;
    @property(Node) longBadge: Node = null!;
    @property(Node) today: Node = null!;
    @property(Node) long: Node = null!;
    @property(Node) todayList: Node = null!;
    @property(Node) list: Node = null!;
    @property(Prefab) row: Prefab = null!;
    @property(Label) rest: Label = null!;
    @property(Node) chest: Node = null!;
    @property(Sprite) chestPicture: Sprite = null!;
    @property(Label) chestCount: Label = null!;
    @property(Node) chestGo: Node = null!;
    @property(Node) chestDone: Node = null!;
    @property(Node) chestGifts: Node = null!;

    fill(): void {
        const { game, book } = app.session, { rules } = book, rank = (id: string) => game.state.claimed.includes(id) ? 2 : game.questDone(id) ? 0 : 1;
        for (const id of game.state.daily.tasks) {
            const row = book.daily.get(id)!;
            this.add(this.todayList, { ...row, gifts: [], text: questText(row.counter, row.goal), have: () => app.session.game.today(id), taken: () => app.session.game.state.daily.claimed.includes(id), take: () => app.session.run((one, now) => one.did(id, now)) });
        }
        // What can be claimed comes first, what is claimed last.
        for (const row of [...book.tables.quests].sort((a, b) => rank(a.id) - rank(b.id)))
            this.add(this.list, { ...row, text: questText(row.counter, row.goal), have: () => app.session.game.count(row.counter), taken: () => app.session.game.state.claimed.includes(row.id), take: () => app.session.run((one, now) => one.claim(row.id, now)) });
        this.chestGifts.getComponent(Gifts)!.show(rules.dailyGifts, rules.dailyCoins);
        this.chestGo.on(Button.EventType.CLICK, () => {
            if (!app.session.run(one => one.chest()).ok) return;
            app.screen.over.bag(middle(this.chestPicture.node));
            app.sounds.play('levelup');
            this.refresh();
            pop(this.chestPicture.node, 0.6, 1.3, 0.5);
        });
        this.todayTab.node.on(Toggle.EventType.TOGGLE, () => { this.turn(); app.sounds.play('tick'); });
        const waits = game.todayWaits() || !book.tables.quests.some(row => rank(row.id) === 0);
        this.todayTab.isChecked = waits;
        this.longTab.isChecked = !waits;
        this.schedule(() => this.clock(), 1);
        this.clock();
        this.turn();
        this.refresh();
    }

    private turn(): void { this.today.active = this.todayTab.isChecked; this.long.active = !this.todayTab.isChecked; }

    private add(list: Node, task: TaskView): void {
        const node = instantiate(this.row), view = node.getComponent(QuestRowView)!;
        list.addChild(node);
        view.show(task);
        view.changed = () => this.refresh();
    }

    private refresh(): void {
        const { game, book } = app.session, { daily } = game.state, all = daily.tasks.length, done = daily.claimed.length;
        this.chestCount.string = `${done} / ${all}`;
        this.chestGo.active = !daily.chest && all > 0 && done === all;
        this.chestDone.active = daily.chest;
        this.chestPicture.spriteFrame = app.picture(daily.chest ? 'icons/bag-open' : 'items/bag1');
        this.todayBadge.active = game.todayWaits();
        this.longBadge.active = book.tables.quests.some(row => !game.state.claimed.includes(row.id) && game.questDone(row.id));
    }

    /** Time until the player's midnight. */
    private clock(): void {
        const now = new Date(app.session.now * 1000), night = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
        this.rest.string = word('daily.rest', { time: app.words.time((night.getTime() - now.getTime()) / 1000) });
    }
}
