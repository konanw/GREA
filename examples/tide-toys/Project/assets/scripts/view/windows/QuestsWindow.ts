import { _decorator, Button, instantiate, Label, Node, Prefab, Sprite, Toggle, tween, Tween } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
import { LIGHT } from '../Fx';
import { middle, pop, squash } from '../motion';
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
    /** The day of the tasks that are shown. */
    private day = 0;

    fill(): void {
        const { game, book } = app.session, { rules } = book, rank = (id: string) => game.state.claimed.includes(id) ? 2 : game.questDone(id) ? 0 : 1;
        this.listToday();
        // What can be claimed comes first, what is claimed last.
        for (const row of [...book.tables.quests].sort((a, b) => rank(a.id) - rank(b.id)))
            this.add(this.list, { ...row, text: questText(row.counter, row.goal), have: () => app.session.game.count(row.counter), taken: () => app.session.game.state.claimed.includes(row.id), take: () => app.session.run((one, now) => one.claim(row.id, now)) });
        this.chestGifts.getComponent(Gifts)!.show(rules.dailyGifts, rules.dailyCoins);
        this.chestGo.on(Button.EventType.CLICK, () => {
            const bag = this.chestPicture.node, wait = 0.36, at = middle(bag);
            app.screen.paying = { gifts: this.chestGifts.getComponent(Gifts)!, delay: wait + 0.1 };
            if (!app.session.run(one => one.chest()).ok) { app.screen.paying = null; return; }
            this.refresh();
            // The bag swells and trembles before it bursts open; the sound has its accent then.
            this.chestPicture.spriteFrame = app.picture('items/bag1');
            app.sounds.play('levelup');
            Tween.stopAllByTarget(bag);
            tween(bag).to(wait, {}, { onUpdate: (_, part = 0) => { const size = 1 + part * 0.32; bag.angle = Math.sin(part * 34) * 11 * part; bag.setScale(size * (1 + Math.sin(part * 30) * 0.05), size, 1); } }).call(() => {
                bag.angle = 0;
                this.chestPicture.spriteFrame = app.picture('icons/bag-open');
                pop(bag, 1.3, 1.5, 0.45);
                app.screen.over.shot({ picture: 'rays', at, tint: LIGHT.amber, from: 0.5, to: 2.3, time: 1.3, spin: 70, hold: 0.6, solid: true, behind: this.chest });
                app.screen.over.impact(at, 1, LIGHT.mint, LIGHT.amber, ['bit-star', 'icons/coin']);
                app.screen.over.confetti(at, 40);
                squash(this.chest, 0.04);
            }).start();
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

    private listToday(): void {
        const { game, book } = app.session;
        this.day = game.state.daily.day;
        this.todayList.removeAllChildren();
        for (const id of game.state.daily.tasks) {
            const row = book.daily.get(id)!;
            this.add(this.todayList, { ...row, gifts: [], text: questText(row.counter, row.goal), have: () => app.session.game.today(id), taken: () => app.session.game.state.daily.claimed.includes(id), take: () => app.session.run((one, now) => one.did(id, now)) });
        }
    }

    private turn(): void { this.today.active = this.todayTab.isChecked; this.long.active = !this.todayTab.isChecked; }

    private add(list: Node, task: TaskView): void {
        const node = instantiate(this.row), view = node.getComponent(QuestRowView)!;
        list.addChild(node);
        view.show(task);
        view.changed = () => {
            this.refresh();
            // The last of the three: point at the bag.
            if (list === this.todayList && this.chestGo.active) { squash(this.chest, 0.05); pop(this.chestGo, 0.4, 1.25, 0.4); app.screen.over.impact(middle(this.chestGo), 0, LIGHT.coral, LIGHT.amber, ['bit-star']); }
        };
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

    /** Time until the player's midnight; then the tasks of the new day take the place of the old ones. */
    private clock(): void {
        if (this.day !== app.session.game.state.daily.day) { this.listToday(); this.refresh(); }
        const now = new Date(app.session.now * 1000), night = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
        this.rest.string = word('daily.rest', { time: app.words.time((night.getTime() - now.getTime()) / 1000) });
    }
}
