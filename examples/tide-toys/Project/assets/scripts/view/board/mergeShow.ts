import { Color, instantiate, Node, Sprite, SpriteFrame, tween, Tween, UITransform, Vec3 } from 'cc';
import { Fx, LIGHT } from '../Fx';
import { inside } from '../motion';

/** Every chain has its own colours and its own pieces, so that a merge can be told without looking at the item. */
const STYLES: Record<string, { main: Color; second: Color; pieces: string[] }> = {
    gear: { main: new Color(255, 166, 36), second: new Color(240, 104, 62), pieces: ['bit-gear'] },
    cloth: { main: new Color(255, 118, 138), second: new Color(255, 178, 74), pieces: ['bit-button'] },
    shell: { main: new Color(64, 186, 236), second: new Color(52, 208, 190), pieces: ['bit-bubble'] },
    wood: { main: new Color(118, 196, 78), second: new Color(226, 146, 66), pieces: ['bit-chip'] },
    paper: { main: new Color(150, 128, 246), second: new Color(255, 128, 176), pieces: ['bit-scrap'] },
    glass: { main: new Color(38, 200, 172), second: new Color(84, 158, 246), pieces: ['bit-shard'] },
};
const OTHER = { main: LIGHT.amber, second: LIGHT.coral, pieces: ['bit-star'] };

/** Four grades: level 2 and 3, 4 and 5, 6 and 7, and the best of a chain. */
export const grade = (level: number): number => level < 4 ? 0 : level < 6 ? 1 : level < 8 ? 2 : 3;
/** Seconds until the two items meet. The sounds merge-2 to merge-8 have their accent at the same time. */
export const MEET = [0.07, 0.15, 0.19, 0.25];
/** How large the new item gets, and how long it stays that large. */
const SIZE = [1.42, 1.62, 1.95, 2.4], STAY = [0, 0.05, 0.28, 0.6];

export interface MergeShow {
    fx: Fx; at: Vec3; level: number; chain: string;
    /** The picture of the new item in its cell; the show works with copies of it. */
    art: Node;
    before: SpriteFrame;
    /** The two items meet. */
    met: () => void;
    /** The new item falls back into its cell; only for the higher grades. */
    fell: () => void;
    /** The cell can show its item again. */
    done: () => void;
}

/**
 * Two items meet and something better jumps out: drawn together, the hit, the new item in front of all light, back into the cell.
 * Returns a function that ends the show at once, for a player who already takes the item away.
 */
export function showMerge({ fx, at, level, chain, art, before, met, fell, done }: MergeShow): () => void {
    const rank = grade(level), meet = MEET[rank], big = SIZE[rank], stay = STAY[rank], style = STYLES[chain] ?? OTHER, place = inside(fx.front, at), copies: Node[] = [];
    const copy = (frame: SpriteFrame) => {
        const node = instantiate(art);
        node.getComponent(Sprite)!.spriteFrame = frame;
        node.setPosition(place);
        fx.front.addChild(node);
        copies.push(node);
        return node;
    };
    let over = false;
    const end = () => {
        if (over) return;
        over = true;
        for (const node of copies) { Tween.stopAllByTarget(node); if (node.isValid) node.destroy(); }
        done();
    };
    const after = (seconds: number, run: () => void) => fx.scheduleOnce(() => { if (!over) run(); }, seconds);
    const now = art.getComponent(Sprite)!.spriteFrame!;

    // Drawn together. High levels whirl around each other while the workbench gets dark.
    const reach = 40 + rank * 16, whirl = rank < 2 ? 0 : Math.PI * (rank === 2 ? 1 : 1.5);
    for (const side of [0, Math.PI]) {
        const old = copy(before);
        tween(old).to(meet, {}, {
            onUpdate: (_, part = 0) => {
                const near = part * part, angle = side + whirl * near, far = reach * (1 - near), scale = 1.08 - 0.45 * near;
                old.setPosition(place.x + Math.cos(angle) * far, place.y + Math.sin(angle) * far);
                old.setScale(scale * (1 + 0.25 * near), scale * (1 - 0.2 * near), 1);
            },
        }).call(() => { old.active = false; }).start();
    }
    if (rank) fx.shot({ picture: 'shock', at, tint: style.main, from: 1.2 + rank * 0.6, to: 0.2, time: meet, pull: true, solid: true, hold: 1, appear: 0.4 });
    if (rank > 1) {
        fx.dim(rank === 2 ? 105 : 150, meet + 0.4 + stay + 0.35);
        fx.burst({ pictures: ['sparkle'], at, count: rank * 9, tints: [style.main, LIGHT.white], speed: [-230 / meet, -150 / meet], start: 230, size: [26, 46], life: [meet * 0.8, meet], gravity: 0, drag: 0, lit: true });
    }

    after(meet, () => {
        met();
        fx.impact(at, rank, style.main, style.second, style.pieces);
        const long = 0.45 + stay + rank * 0.14;
        if (rank) fx.shot({ picture: 'rays', at, tint: style.main, from: 0.4, to: [0, 1.5, 2.6, 3.6][rank], time: long, spin: 60, hold: 0.6, solid: true, alpha: 235 });
        if (rank > 1) {
            fx.shot({ picture: 'rays', at, tint: LIGHT.gold, from: 0.3, to: 2 + rank * 0.4, time: long, spin: -50, hold: 0.6, alpha: 170 });
            fx.shot({ picture: 'glow', at, tint: style.main, from: 1, to: 3.2, time: long, hold: 0.7, alpha: 200 });
        }
        // In front of all of that: the new item, and for one moment the same picture again as pure light.
        const hero = copy(now), width = art.getComponent(UITransform)!.width;
        fx.shot({ picture: `items/${chain}${level}`, at, from: width / 224 * 0.9, to: width / 224 * big * 1.08, time: 0.22, hold: 0.4 }).setParent(fx.front);
        hero.setScale(0.35, 0.35, 1);
        const scale = (x: number, y = x) => new Vec3(x, y, 1);
        const jump = tween(hero).to(0.1 + rank * 0.015, { scale: scale(big * 0.94, big * 1.1) }, { easing: 'quadOut' }).to(0.08, { scale: scale(big * 1.07, big * 0.9) }, { easing: 'sineInOut' }).to(0.08, { scale: scale(big) }, { easing: 'sineOut' });
        if (stay) jump.to(stay, {}, { onUpdate: (_, part = 0) => { hero.angle = Math.sin(part * Math.PI * 2) * (rank > 1 ? 7 : 0); hero.setPosition(place.x, place.y + Math.sin(part * Math.PI) * rank * 6); } });
        jump.to(0.1 + rank * 0.02, { scale: scale(1) }, { easing: 'quadIn' }).call(() => { if (rank > 1) { land(); fell(); } }).to(0.05, { scale: scale(1.2, 0.8) }, { easing: 'quadOut' }).to(0.08, { scale: scale(0.93, 1.09) }, { easing: 'sineInOut' }).to(0.08, { scale: scale(1) }, { easing: 'sineOut' }).call(end).start();
        if (rank === 3) best(hero);
    });

    const land = () => {
        fx.shot({ picture: 'dust', at: new Vec3(at.x, at.y - 30), tint: LIGHT.dust, from: 0.5, to: 1.5, time: 0.45, solid: true, flat: 0.6, hold: 0.2 });
        fx.burst({ pictures: ['bit-star', ...style.pieces], at, count: 8, tints: [LIGHT.gold, style.main], speed: [260, 460], angle: [20, 160], size: [20, 32], life: [0.4, 0.6], start: 40 });
    };

    /** The last step of a chain: stars circle around it, paper from both sides. */
    const best = (hero: Node) => {
        for (let one = 0; one < 8; one++) {
            const star = fx.shot({ picture: 'bit-star', at, tint: one % 2 ? LIGHT.gold : style.main, from: 0.05, to: 0.24, time: 0.95, hold: 0.8, solid: true, spin: 300 });
            star.setParent(fx.front);
            tween(star).to(0.95, {}, { onUpdate: (_, part = 0) => {
                const angle = one / 8 * Math.PI * 2 + part * 5, far = 60 + 150 * (1 - (1 - part) ** 2);
                star.setPosition(hero.isValid ? place.x + Math.cos(angle) * far : star.position.x, place.y + Math.sin(angle) * far * 0.9);
            } }).start();
        }
        fx.cannon(new Vec3(at.x - 260, at.y - 200), 20, [55, 85]);
        fx.cannon(new Vec3(at.x + 260, at.y - 200), 20, [95, 125]);
    };
    return end;
}
