import { _decorator, instantiate, Node, Prefab } from 'cc';
import { app } from '../app';
import { GameWindow } from '../GameWindow';
import { QuestRowView } from './QuestRowView';
const { ccclass, property } = _decorator;

@ccclass('QuestsWindow')
export class QuestsWindow extends GameWindow {
    @property(Node) list: Node = null!;
    @property(Prefab) row: Prefab = null!;

    fill(): void {
        const { game, book } = app.session, rank = (id: string) => game.state.claimed.includes(id) ? 2 : game.questDone(id) ? 0 : 1;
        // What can be claimed comes first, what is claimed last.
        for (const quest of [...book.tables.quests].sort((a, b) => rank(a.id) - rank(b.id))) {
            const node = instantiate(this.row);
            this.list.addChild(node);
            node.getComponent(QuestRowView)!.show(quest);
        }
    }
}
