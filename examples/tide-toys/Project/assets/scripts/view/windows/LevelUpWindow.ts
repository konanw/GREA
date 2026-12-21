import { _decorator, Button, Label, Node, tween, Vec3 } from 'cc';
import { app, word } from '../app';
import { Fx, LIGHT } from '../Fx';
import { GameWindow } from '../GameWindow';
import { middle, pop, squash, stamp } from '../motion';
import { Gifts } from './Gifts';
const { ccclass, property } = _decorator;

/** Accents of the sound "levelup": the star lands, then the words and the gifts appear one by one. */
const START = 0.12, BEATS = [0.36, 0.51, 0.66, 0.81].map(beat => START + beat);

@ccclass('LevelUpWindow')
export class LevelUpWindow extends GameWindow {
    @property(Node) rays: Node = null!;
    @property(Node) medal: Node = null!;
    @property(Label) level: Label = null!;
    @property(Label) text: Label = null!;
    @property(Label) opens: Label = null!;
    @property(Node) gifts: Node = null!;
    @property(Node) go: Node = null!;
    /** Effects between the window and the star. */
    @property(Fx) sky: Fx = null!;

    fill(up: { level: number; coins: number; energy: number; gifts: string[] }): void {
        const { text, opens, medal, go, rays, sky } = this, gifts = this.gifts.getComponent(Gifts)!;
        this.level.string = String(up.level - 1);
        text.string = word('levelup.text', { level: up.level });
        const opened = app.session.book.tables.buildings.find(row => row.level === up.level);
        opens.string = opened ? word('levelup.opens', { building: word(opened.id) }) : '';
        gifts.show(up.gifts, up.coins, up.energy);
        go.on(Button.EventType.CLICK, () => this.close());
        for (const node of [medal, go, text.node, opens.node]) node.active = false;
        rays.setScale(0, 0, 1);
        const at = (seconds: number, run: () => void) => this.scheduleOnce(run, seconds), [land, words, more, last] = BEATS;
        at(START, () => app.sounds.play('levelup'));
        at(land - 0.16, () => { medal.active = true; stamp(medal, 3.4, 0.16); });
        at(land, () => {
            const place = middle(medal);
            this.level.string = String(up.level);
            pop(this.level.node, 0.4, 1.5, 0.4);
            sky.impact(place, 3, LIGHT.amber, LIGHT.coral, ['bit-star']);
            tween(rays).to(0.35, { scale: new Vec3(1.15, 1.15, 1) }, { easing: 'backOut' }).start();
            tween(rays).by(9, { angle: 360 }).repeatForever().start();
            squash(this.node, 0.03);
            app.screen.over.cannon(new Vec3(place.x - 300, place.y - 330), 26, [58, 84]);
            app.screen.over.cannon(new Vec3(place.x + 300, place.y - 330), 26, [96, 122]);
        });
        at(words, () => { text.node.active = true; pop(text.node, 0.5, 1.2, 0.3); });
        if (opened) at(more, () => { opens.node.active = true; pop(opens.node, 0.5, 1.2, 0.3); });
        gifts.appear(more, 0.15, place => { sky.shot({ picture: 'shock', at: place, tint: LIGHT.amber, from: 0.2, to: 0.75, time: 0.32, solid: true }); });
        at(last + 0.1, () => { go.active = true; pop(go, 0.4, 1.15, 0.35); });
        this.schedule(() => {
            const place = middle(medal), angle = Math.random() * Math.PI * 2;
            sky.twinkle(new Vec3(place.x + Math.cos(angle) * 170, place.y + Math.sin(angle) * 130));
        }, 0.45, 60, 1.2);
    }
}
