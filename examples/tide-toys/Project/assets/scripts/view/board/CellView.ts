import { _decorator, Color, Component, Node, Sprite, tween, Tween, UIOpacity, Vec3 } from 'cc';
import type { Cell } from '../../core/state';
import { app } from '../app';
import { arc, pop, squash } from '../motion';
const { ccclass, property } = _decorator;

/** One cell of the workbench. It always shows the state; animations only move the item for a moment. */
@ccclass('CellView')
export class CellView extends Component {
    @property(Sprite) ground: Sprite = null!;
    @property(Node) item: Node = null!;
    @property(Sprite) picture: Sprite = null!;
    @property(Node) tick: Node = null!;
    @property(Node) spark: Node = null!;
    @property(Node) shadow: Node = null!;
    @property(Sprite) sand: Sprite = null!;
    @property(Node) chosen: Node = null!;
    index = 0;

    paint(cell: Cell, wanted: boolean): void {
        const free = !!cell && !cell.sand, row = cell ? app.session.book.row(cell.item) : null;
        this.item.active = free;
        this.sand.node.active = !!cell?.sand;
        if (cell?.sand) {
            this.sand.spriteFrame = app.picture('items/sand' + (cell.sand > 1 ? [1, 3, 5][this.index % 3] : [2, 4, 6][this.index % 3]));
            this.sand.color = cell.sand > 1 ? new Color(236, 214, 190) : Color.WHITE;
        }
        if (!free) return;
        this.picture.spriteFrame = app.picture('items/' + cell!.item);
        this.tick.active = wanted;
        this.spark.active = row!.kind === 'source';
    }

    choose(on: boolean): void {
        this.chosen.active = on;
        Tween.stopAllByTarget(this.chosen);
        this.chosen.setScale(1, 1, 1);
        if (on) tween(this.chosen).repeatForever(tween(this.chosen).to(0.5, { scale: new Vec3(1.05, 1.05, 1) }, { easing: 'sineInOut' }).to(0.5, { scale: Vec3.ONE }, { easing: 'sineInOut' })).start();
    }

    /** The item comes from another place, given in the space of this cell. */
    arrive(from: Vec3, time = 0.16, height = 0): void {
        Tween.stopAllByTarget(this.item);
        this.item.setScale(1, 1, 1);
        arc(this.item, from, Vec3.ZERO, height, time).call(() => squash(this.item, 0.12)).start();
    }

    /** The item jumps out of a source. */
    hop(from: Vec3): void {
        this.item.setScale(0.3, 0.3, 1);
        Tween.stopAllByTarget(this.item);
        const start = from.clone(), place = new Vec3();
        tween(this.item).to(0.3, {}, {
            onUpdate: (_, part = 0) => {
                Vec3.lerp(place, start, Vec3.ZERO, part);
                place.y += Math.sin(part * Math.PI) * 90;
                this.item.setPosition(place);
                const scale = 0.3 + 0.7 * part;
                this.item.setScale(scale, scale, 1);
            },
        }).call(() => squash(this.item, 0.22)).start();
    }

    born(): void { this.item.setPosition(Vec3.ZERO); pop(this.item, 0.2, 1.42, 0.42); }

    /** Pushed aside by something heavy next to it. */
    push(x: number, y: number): void {
        const thing = this.item.active ? this.item : this.sand.node;
        if (!thing.active) return;
        Tween.stopAllByTarget(thing);
        thing.setScale(Vec3.ONE);
        tween(thing).to(0.07, { position: new Vec3(x, y) }, { easing: 'quadOut' }).to(0.22, { position: Vec3.ZERO }, { easing: 'backOut' }).start();
    }

    wiggle(): void {
        Tween.stopAllByTarget(this.item);
        this.item.setScale(Vec3.ONE);
        tween(this.item).to(0.08, { angle: 9 }).to(0.12, { angle: -9 }).to(0.12, { angle: 6 }).to(0.1, { angle: 0 }).start();
    }

    veil(alpha: number): void { this.item.getComponent(UIOpacity)!.opacity = alpha; }
}
