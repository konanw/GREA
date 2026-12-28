import { Color, Node, tween, Tween, UITransform, Vec3 } from 'cc';
import { app } from '../app';
import { Fx, LIGHT } from '../Fx';
import { inside, middle, shake } from '../motion';
import type { Site } from './Site';

/** The five blows in the sound "hammer". */
const BLOWS = [0, 0.16, 0.32, 0.48, 0.64];
/** Seconds until the new building begins to fall, and how long it falls; the clip "drop" says onLanded then. */
const FALL = 0.85, FALLING = 0.3;
/** Seconds from the start until everything is over. */
export const LONG = { step: 2.9, grand: 4.1 };
/** The colour of the light follows the decoration the player chose. */
const TINTS: Record<string, Color> = { coral: new Color(255, 138, 104), mint: new Color(96, 226, 166), sunny: new Color(255, 206, 70) };

export interface BuildShow {
    fx: Fx;
    /** The layer with the coast in it, over which the camera moves. */
    scenery: Node;
    site: Site;
    /** The last step of a building. */
    grand: boolean;
    style: string;
    landed: () => void;
}

/** Hammers and a cloud of dust, a new building that falls out of the sky, and for a finished one a party. */
export function showBuild({ fx, scenery, site, grand, style, landed }: BuildShow): void {
    const wait = (seconds: number, run: () => void) => fx.scheduleOnce(run, seconds), picture = site.picture.node, tint = grand ? TINTS[style] ?? LIGHT.gold : LIGHT.gold;
    /** Places around the building, in pixels of the screen from the middle of its foot. */
    const at = (x = 0, y = 0) => { const foot = site.node.worldPosition; return new Vec3(foot.x + x, foot.y + y); };
    // In front of the other buildings, so that the darkness behind it covers them.
    // Only the coast shakes: it is enlarged now, so its edge stays out of sight.
    const coast = site.node.parent!, order = site.node.getSiblingIndex();
    site.node.setSiblingIndex(coast.children.length - 1);
    look(scenery, site.node, grand ? 1.16 : 1.1, 0.8);

    BLOWS.forEach((time, blow) => wait(time, () => {
        const side = blow % 2 ? 1 : -1, place = at(side * (25 + Math.random() * 65), 60 + Math.random() * 120);
        picture.angle = side * 2.5;
        tween(picture).to(0.05, { scale: new Vec3(1.06, 0.9, 1) }).to(0.09, { scale: Vec3.ONE, angle: 0 }).start();
        shake(coast, 5 + blow, 0.14);
        fx.shot({ picture: 'spikes', at: place, tint: LIGHT.amber, from: 0.3, to: 0.95, time: 0.2, hold: 0.4, solid: true, spin: 10 });
        fx.shot({ picture: 'spikes', at: place, tint: LIGHT.white, from: 0.2, to: 0.6, time: 0.18, hold: 0.4, solid: true, spin: 10 });
        for (const [piece, tint, count] of [['bit-chip', LIGHT.wood, 4], ['bit-star', LIGHT.gold, 2]] as const) fx.burst({ pictures: [piece], at: place, count, tints: [tint], speed: [260, 620], angle: [30, 150], size: [24, 40], life: [0.4, 0.7], gravity: 1500 });
        // The cloud grows with every blow until nothing of the old building is seen.
        for (let puff = 0; puff < 4; puff++) fx.shot({ picture: 'puff', at: at((puff - 1.5) * 84 + side * 14, 20 + blow * 54 + Math.random() * 26), tint: [LIGHT.shade, LIGHT.dust, LIGHT.white][(puff + blow) % 3], from: 0.4, to: 1.2 + blow * 0.05, time: FALL + 0.26 - time, solid: true, hold: 0.76, spin: 25 * side });
    }));

    wait(FALL, () => {
        fx.shot({ picture: 'shock', at: at(), tint: LIGHT.amber, from: 2.1, to: 0.7, time: FALLING, flat: 0.36, pull: true, solid: true, hold: 1, appear: 0.4 });
        for (let line = 0; line < 5; line++) fx.shot({ picture: 'streak', at: at((line - 2) * 42, 420 - Math.abs(line - 2) * 30), from: 0.16, to: 0.1, flat: 14, time: FALLING, delay: 0.06, hold: 0.7, alpha: 190 });
        site.drop(() => {
            landed();
            land();
            if (grand) party();
        });
    });

    const land = () => {
        shake(coast, grand ? 24 : 16, 0.45);
        look(scenery, site.node, grand ? 1.24 : 1.15, 0.07, 'quadOut');
        const { width, height } = picture.getComponent(UITransform)!, body = middle(picture);
        // Light stands behind the building; in front of it are only the wave on the ground and what is thrown up.
        fx.shot({ picture: 'rays', at: body, tint, from: 0.8, to: grand ? 5.4 : 3, time: grand ? 2.7 : 1.2, spin: 60, hold: 0.7, behind: site.node, solid: true });
        fx.shot({ picture: 'glow', at: body, tint, from: 2, to: grand ? 4 : 2.6, time: grand ? 2.4 : 0.8, hold: 0.6, alpha: grand ? 170 : 110, behind: site.node });
        fx.shot({ picture: 'ui/plain', at: body, tint: LIGHT.dusk, from: 14, to: 14, time: grand ? 2.75 : 1.2, appear: 0.05, hold: grand ? 0.8 : 0.6, alpha: grand ? 165 : 80, solid: true, behind: site.node });
        gleam(0.28);
        fx.shot({ picture: 'shock', at: at(), tint: LIGHT.white, from: 0.5, to: grand ? 4 : 2.9, time: 0.5, flat: 0.36, hold: 0.15, solid: true });
        fx.shot({ picture: 'shock', at: at(), tint, from: 0.4, to: grand ? 3 : 2.1, time: 0.6, flat: 0.36, hold: 0.2, solid: true, delay: 0.05 });
        for (const side of [0, 180]) {
            fx.burst({ pictures: ['puff'], at: at(0, 4), count: grand ? 9 : 6, tints: [LIGHT.dust, LIGHT.white], speed: [280, 900], angle: [side - 14, side + 14], size: [90, 170], life: [0.5, 0.95], gravity: -40, drag: 4, spin: 90, start: width * 0.3, flat: 0.8 });
            const up: [number, number] = side ? [98, 150] : [30, 82];
            for (const [piece, tints] of [['bit-chip', [LIGHT.wood]], ['bit-star', [LIGHT.gold, tint]]] as const) fx.burst({ pictures: [piece], at: at(0, 10), count: grand ? 7 : 5, tints: [...tints], speed: [560, 1150], angle: up, size: [26, 48], life: [0.7, 1.15], gravity: 1900, drag: 0.8, start: width * 0.3 });
        }
        fx.burst({ pictures: ['sparkle'], at: new Vec3(body.x, body.y), count: grand ? 26 : 14, tints: [LIGHT.white, LIGHT.gold], speed: [200, 700], size: [24, 54], life: [0.5, 1.1], gravity: 120, drag: 2.6, start: height * 0.4, lit: true });
    };

    /** The shape of the building as pure light for a moment. */
    const gleam = (time: number) => {
        const { width, height } = picture.getComponent(UITransform)!;
        // Inside the picture, so that it is squeezed together with it.
        site.shine(fx.shot({ picture: 'glow', at: middle(picture), from: width / 224, to: width / 224, flat: height / width, time, hold: 0.15, behind: picture }));
    };

    // The fanfare has its accents 0.15, 0.35 and 0.64 seconds after it starts.
    const party = () => {
        wait(0.25, () => app.sounds.play('fanfare'));
        const { width, height } = fx.node.getComponent(UITransform)!, corner = inside(fx.node, Vec3.ZERO), left = new Vec3(-corner.x - width / 2 + 10, 150), right = new Vec3(-corner.x + width / 2 - 10, 150);
        wait(0.6, () => {
            tween(picture).to(0.1, { scale: new Vec3(1.13, 0.88, 1) }, { easing: 'quadOut' }).to(0.14, { scale: new Vec3(0.93, 1.13, 1) }, { easing: 'sineInOut' }).to(0.12, { scale: new Vec3(1.04, 0.97, 1) }).to(0.1, { scale: Vec3.ONE }).start();
            gleam(0.5);
            fx.cannon(left, 34, [58, 84]);
            fx.cannon(right, 34, [96, 122]);
            for (const [piece, tint] of [['icons/heart', LIGHT.white], ['bit-star', LIGHT.gold]] as const) fx.burst({ pictures: [piece], at: at(0, 150), count: 6, tints: [tint], speed: [300, 620], angle: [35, 145], size: [36, 58], life: [0.9, 1.4], gravity: 520, drag: 1.6, spin: 160 });
        });
        [[0.24, 0.8, 0.75], [0.78, 0.86, 1], [0.5, 0.9, 1.3], [0.16, 0.66, 1.6], [0.86, 0.7, 1.85]].forEach(([x, y, time], turn) => fx.firework(new Vec3(left.x - 10 + x * width, y * height), time, turn));
    };

    wait((grand ? LONG.grand : LONG.step) - 0.6, () => { look(scenery, null, 1, 0.5); site.node.setSiblingIndex(order); });
}

const resting = new WeakMap<Node, { place: Vec3; scale: number }>();

/** Move the camera: enlarge the coast and bring a building towards the middle, without showing what is beyond its edge. */
function look(scenery: Node, target: Node | null, zoom: number, time: number, easing: 'quadInOut' | 'quadOut' = 'quadInOut'): void {
    const rest = resting.get(scenery) ?? { place: scenery.position.clone(), scale: scenery.scale.x }, { width, height } = scenery.parent!.getComponent(UITransform)!;
    resting.set(scenery, rest);
    const place = rest.place.clone();
    if (target) {
        const own = inside(scenery, target.worldPosition), size = scenery.getComponent(UITransform)!;
        /** How far the enlarged coast may move before its edge comes into sight, with a little left for the shaking. */
        const limit = (one: number, long: number, screen: number) => { const most = Math.max(0, (long * rest.scale * zoom - screen) / 2 - 30); return Math.max(-most, Math.min(most, one)); };
        place.x += limit(-own.x * rest.scale * zoom, size.width, width);
        place.y += limit(-(own.y + 100) * rest.scale * zoom, size.height, height);
    }
    Tween.stopAllByTarget(scenery);
    tween(scenery).to(time, { position: place, scale: new Vec3(rest.scale * zoom, rest.scale * zoom, 1) }, { easing }).start();
}
