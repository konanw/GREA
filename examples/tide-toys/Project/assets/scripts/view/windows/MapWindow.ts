import { _decorator, Button, Color, Label, Node, ProgressBar, Sprite, tween, Vec3 } from 'cc';
import { app, word } from '../app';
import { LIGHT } from '../Fx';
import { GameWindow } from '../GameWindow';
import { middle, pop, squash } from '../motion';
const { ccclass, property } = _decorator;

/** The coast with its areas. An area can be visited when the one before is finished. */
@ccclass('MapWindow')
export class MapWindow extends GameWindow {
    /** One card for each area, in the order of the table. */
    @property([Node]) cards: Node[] = [];

    fill({ opened }: { opened?: string }): void {
        const { game, book } = app.session;
        book.tables.areas.forEach(({ id }, at) => {
            const card = this.cards[at], open = game.isOpen(id), rows = book.area(id), done = rows.reduce((sum, row) => sum + game.stage(row.id), 0), all = rows.reduce((sum, row) => sum + row.stages.length, 0);
            const child = (path: string) => card.getChildByPath(path)!;
            child('View/Picture').getComponent(Sprite)!.color = open ? Color.WHITE : new Color(120, 130, 150);
            child('View/Lock').active = !open;
            child('Name').getComponent(Label)!.string = word('area.' + id);
            child('Bar').active = open;
            child('Bar').getComponent(ProgressBar)!.progress = done / all;
            child('Bar/Count').getComponent(Label)!.string = `${done} / ${all}`;
            child('Hint').active = !open;
            child('Hint').getComponent(Label)!.string = at ? word('map.locked', { area: word('area.' + book.tables.areas[at - 1].id) }) : '';
            child('Go').active = open && id !== app.area;
            child('Here').active = id === app.area;
            child('Badge').active = open && id !== app.area && rows.some(row => game.canBuild(row.id) && game.nextStage(row.id)!.cost <= game.state.coins);
            child('Go').on(Button.EventType.CLICK, () => { app.area = id; this.close(); app.go('pier'); });
            if (id === opened) this.reveal(card);
        });
    }

    /** The lock springs open and the picture gets its colours. */
    private reveal(card: Node): void {
        const picture = card.getChildByPath('View/Picture')!.getComponent(Sprite)!, lock = card.getChildByPath('View/Lock')!, go = card.getChildByName('Go')!;
        lock.active = true;
        go.active = false;
        picture.color = new Color(120, 130, 150);
        this.scheduleOnce(() => {
            const { over } = app.screen, glow = { part: 0 };
            // The lock trembles more and more; light is drawn into it.
            over.shot({ picture: 'shock', at: middle(lock), tint: LIGHT.gold, from: 2, to: 0.3, time: 0.62, pull: true, appear: 0.3, hold: 1 });
            tween(lock).to(0.1, { angle: 10 }).to(0.1, { angle: -12 }).to(0.09, { angle: 16 }).to(0.09, { angle: -18 }).to(0.08, { angle: 20 }).to(0.06, { angle: 0 }).to(0.12, { scale: new Vec3(1.5, 1.5, 1) }, { easing: 'quadOut' }).call(() => {
                const at = middle(lock);
                lock.active = false;
                over.impact(at, 2, LIGHT.amber, LIGHT.coral, ['bit-star']);
                over.confetti(at, 30);
                over.burst({ pictures: ['icons/lock'], at, count: 1, tints: [Color.WHITE], speed: [420, 480], angle: [70, 110], size: [92, 92], life: [1, 1.1], gravity: 1700, drag: 0.4, spin: 420 });
                squash(card, 0.05);
                app.sounds.play('levelup');
                // The colours come back.
                tween(glow).to(0.5, { part: 1 }, { easing: 'quadOut', onUpdate: () => { if (picture.isValid) picture.color = new Color(120 + 135 * glow.part, 130 + 125 * glow.part, 150 + 105 * glow.part); } }).start();
                this.scheduleOnce(() => { go.active = true; pop(go, 0.2, 1.35, 0.5); }, 0.36);
            }).start();
        }, 0.5);
    }
}
