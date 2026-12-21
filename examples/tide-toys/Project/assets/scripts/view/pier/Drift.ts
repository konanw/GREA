import { _decorator, Component, tween, Tween } from 'cc';
const { ccclass, property } = _decorator;

/** Crosses the screen again and again: birds, boats, clouds, a crab. */
@ccclass('Drift')
export class Drift extends Component {
    @property seconds = 12;
    /** It may end up to this much higher than it began. */
    @property rise = 0;
    /** Height of the waves on the way, and how many there are. */
    @property wave = 8;
    @property waves = 4;
    /** The pause before it comes again. */
    @property pause = 4;
    /** Part of the way it has already gone when the screen opens. */
    @property begun = 0;

    start(): void {
        const y = this.node.position.y, across = (from: number) => {
            const rise = this.rise * Math.random();
            tween(this.node).to(this.seconds * (1 - from), {}, {
                onUpdate: (_, part = 0) => { const way = from + part * (1 - from); this.node.setPosition(-540 + way * 1080, y + rise * way + Math.sin(way * this.waves * Math.PI * 2) * this.wave); },
            }).delay(this.pause * (0.5 + Math.random())).call(() => across(0)).start();
        };
        across(this.begun);
    }

    onDestroy(): void { Tween.stopAllByTarget(this.node); }
}
