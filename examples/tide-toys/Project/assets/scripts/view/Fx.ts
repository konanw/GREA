import { _decorator, Color, Component, instantiate, MotionStreak, Node, ParticleSystem2D, Prefab, Sprite, tween, Tween, UIOpacity, UITransform, Vec3 } from 'cc';
import { app } from './app';
import { arc, inside, middle, squash } from './motion';
const { ccclass, property } = _decorator;

export const LIGHT = { gold: new Color(255, 214, 96), white: new Color(255, 255, 255), coral: new Color(255, 142, 110), mint: new Color(140, 240, 190), sky: new Color(140, 214, 255), amber: new Color(255, 176, 44), sand: new Color(240, 196, 100), dust: new Color(255, 244, 224), shade: new Color(232, 206, 176), clod: new Color(214, 160, 70), dusk: new Color(58, 28, 48), wood: new Color(214, 150, 84) };
export const PAPER = [new Color(243, 111, 82), new Color(96, 196, 150), new Color(250, 196, 68), new Color(92, 170, 226), new Color(255, 246, 228)];

/** A picture of common/fx, or of another folder when the name has a slash. */
const picture = (name: string) => app.picture(name.includes('/') ? name : 'fx/' + name);
/** The pictures of the prefabs are this large; sizes in pixels are turned into scales with it. */
const SIDE = 224;
/** No more loose pieces than this at one time, however much happens at once. */
const MOST = 240;

/** One picture that grows and fades. */
export interface Shot {
    picture: string; at: Vec3; tint?: Color; from?: number; to: number; time: number; spin?: number; delay?: number; alpha?: number; solid?: boolean;
    /** Part of the time before it begins to fade, and part of the time in which it appears. */
    hold?: number; appear?: number;
    /** Slow at first instead of fast: for things that are drawn in. */
    pull?: boolean;
    /** Height divided by width: small for rings that lie on the ground. */
    flat?: number;
    /** Behind everything in this node instead of in front of the screen. */
    behind?: Node;
}

/** Many small pieces that fly apart. Pairs are the least and the most. */
export interface Burst {
    pictures: string[]; at: Vec3; count: number; tints: Color[]; speed: [number, number]; size: [number, number]; life: [number, number];
    /** Directions in degrees, counted from the right; all around when left out. */
    angle?: [number, number];
    gravity?: number; drag?: number; spin?: number; delay?: number;
    /** Distance from the middle at which the pieces begin. */
    start?: number;
    /** Below 1 the pieces spread along the ground. */
    flat?: number;
    /** Adds its light to what is behind it. */
    lit?: boolean;
    /** Turns over and over while it falls, like paper. */
    flutter?: boolean;
    /** Points where it flies and is longer the faster it is, like the sparks of a firework. */
    trail?: boolean;
}

interface Piece { node: Node; prefab: Prefab; x: number; y: number; vx: number; vy: number; age: number; life: number; size: number; angle: number; spin: number; gravity: number; drag: number; sway: number; trail: boolean }

const between = ([least, most]: [number, number]) => least + Math.random() * (most - least);

/** Everything that flashes, flies and falls. Places are in the space of the screen. */
@ccclass('Fx')
export class Fx extends Component {
    /** A sprite that adds its light to what is behind it, and one that covers it. */
    @property(Prefab) light: Prefab = null!;
    @property(Prefab) solid: Prefab = null!;
    @property(Prefab) grains: Prefab = null!;
    @property(Prefab) flyer: Prefab = null!;
    private readonly spare = new Map<Prefab, Node[]>();
    private readonly pieces: Piece[] = [];
    /** From back to front: what covers, what shines, and what has to stay clear of both. Pictures that are drawn alike stay together, which saves draw calls. */
    private paint: Node = null!;
    private shine: Node = null!;
    front: Node = null!;

    onLoad(): void {
        const layer = (name: string) => {
            const node = new Node(name);
            node.layer = this.node.layer;
            node.addComponent(UITransform);
            this.node.addChild(node);
            return node;
        };
        this.paint = layer('Paint');
        this.shine = layer('Shine');
        this.front = layer('Front');
    }

    private take(prefab: Prefab, parent = this.front): Node {
        const node = this.spare.get(prefab)?.pop() ?? instantiate(prefab);
        node.active = true;
        parent.addChild(node);
        return node;
    }

    private give(prefab: Prefab, node: Node): void {
        Tween.stopAllByTarget(node);
        node.removeFromParent();
        if (!this.spare.has(prefab)) this.spare.set(prefab, []);
        this.spare.get(prefab)!.push(node);
    }

    onDestroy(): void { for (const nodes of this.spare.values()) nodes.forEach(node => node.destroy()); }

    shot(shot: Shot): Node {
        const prefab = shot.solid ? this.solid : this.light, parent = shot.behind ?? (shot.solid ? this.paint : this.shine), node = this.take(prefab, parent), sprite = node.getComponent(Sprite)!, veil = node.getComponent(UIOpacity)!;
        if (shot.behind) node.setSiblingIndex(0);
        sprite.spriteFrame = picture(shot.picture);
        sprite.color = shot.tint ?? Color.WHITE;
        node.setPosition(inside(parent, shot.at));
        node.angle = Math.random() * 360 * (shot.spin === undefined ? 0 : 1);
        const from = shot.from ?? 0.3, alpha = shot.alpha ?? 255, hold = shot.hold ?? 0.35, turn = node.angle, flat = shot.flat ?? 1, appear = shot.appear ?? 0;
        node.setScale(from, from * flat, 1);
        veil.opacity = shot.delay || appear ? 0 : alpha;
        tween(node).delay(shot.delay ?? 0).to(shot.time, {}, {
            onUpdate: (_, part = 0) => {
                const grown = shot.pull ? part ** 2 : 1 - (1 - part) ** 3, scale = from + (shot.to - from) * grown;
                node.setScale(scale, scale * flat, 1);
                node.angle = turn + (shot.spin ?? 0) * part;
                veil.opacity = alpha * (part < appear ? part / appear : part < hold ? 1 : 1 - (part - hold) / (1 - hold));
            },
        }).call(() => this.give(prefab, node)).start();
        return node;
    }

    burst(burst: Burst): void {
        if (burst.delay) { const { delay, ...now } = burst; this.scheduleOnce(() => this.burst(now), delay); return; }
        const prefab = burst.lit ? this.light : this.solid, middle = inside(this.node, burst.at), flat = burst.flat ?? 1;
        for (let one = 0; one < burst.count && this.pieces.length < MOST; one++) {
            const node = this.take(prefab, burst.lit ? this.shine : this.front), sprite = node.getComponent(Sprite)!;
            const angle = between(burst.angle ?? [0, 360]) * Math.PI / 180, speed = between(burst.speed), x = Math.cos(angle), y = Math.sin(angle) * flat, start = burst.start ?? 0;
            const name = burst.pictures[one % burst.pictures.length];
            sprite.spriteFrame = picture(name);
            // The shapes of common/fx are grey and take a colour; coins and hearts have their own.
            sprite.color = name.includes('/') ? Color.WHITE : burst.tints[Math.floor(Math.random() * burst.tints.length)];
            node.getComponent(UIOpacity)!.opacity = 255;
            this.pieces.push({ node, prefab, x: middle.x + x * start, y: middle.y + y * start, vx: x * speed, vy: y * speed, age: 0, life: between(burst.life), size: between(burst.size) / SIDE, angle: Math.random() * 360,
                spin: (Math.random() - 0.5) * 2 * (burst.spin ?? 500), gravity: burst.gravity ?? 900, drag: burst.drag ?? 2, sway: burst.flutter ? 1 + Math.random() * 6 : 0, trail: !!burst.trail });
        }
        this.update(0);
    }

    /** One loop moves all pieces; that is much cheaper than a tween for each of them. */
    update(time: number): void {
        const { pieces } = this;
        for (let at = pieces.length - 1; at >= 0; at--) {
            const one = pieces[at];
            one.age += time;
            if (one.age >= one.life) { this.give(one.prefab, one.node); pieces[at] = pieces[pieces.length - 1]; pieces.pop(); continue; }
            const slower = Math.exp(-one.drag * time);
            one.vx *= slower;
            one.vy = one.vy * slower - one.gravity * time;
            one.x += one.vx * time;
            one.y += one.vy * time;
            one.angle += one.spin * time;
            // Pieces appear at once and shrink away at the end; that needs no transparency.
            const left = 1 - one.age / one.life, size = one.size * Math.min(1, 0.45 + one.age * 9) * Math.min(1, left / 0.4);
            one.node.setPosition(one.x + (one.sway ? Math.sin(one.age * 5 + one.sway) * 14 : 0), one.y);
            if (one.trail) {
                one.node.angle = Math.atan2(one.vy, one.vx) * 180 / Math.PI - 90;
                one.node.setScale(size * 0.42, size * (0.5 + Math.hypot(one.vx, one.vy) / 200), 1);
                continue;
            }
            one.node.angle = one.angle;
            one.node.setScale(one.sway ? size * 0.72 : size, one.sway ? size * Math.cos(one.age * 9 + one.sway) : size, 1);
        }
    }

    /** Darken the whole screen for a moment, so that light can be seen on the pale workbench. */
    dim(alpha: number, time: number): void {
        const { width, height } = this.node.getComponent(UITransform)!;
        this.shot({ picture: 'ui/plain', at: middle(this.node), tint: LIGHT.dusk, from: Math.max(width, height) * 1.2 / SIDE, to: Math.max(width, height) * 1.2 / SIDE, time, appear: 0.12, hold: 0.72, alpha, solid: true });
    }

    private spray(prefab: Prefab, at: Vec3, count: number, reach: number): void {
        const node = this.take(prefab), system = node.getComponent(ParticleSystem2D)!;
        node.setPosition(inside(this.node, at));
        system.totalParticles = count;
        system.emissionRate = count / 0.06;
        system.speed = reach;
        system.resetSystem();
        tween(node).delay(1.6).call(() => this.give(prefab, node)).start();
    }

    /** The moment something new appears: a flash, a wave and pieces. Strength goes from 0 to 3. */
    impact(at: Vec3, strength: number, main: Color, second: Color, pictures: string[]): void {
        const wide = [1.1, 1.6, 2.5, 3.4][strength];
        // Light alone would turn the pale board white, so the shapes themselves are painted in full colour.
        this.shot({ picture: 'glow', at, tint: main, from: 1.2, to: wide * 1.35, time: 0.4 + strength * 0.08, hold: 0.15, solid: true, alpha: 190 });
        this.shot({ picture: 'spikes', at, tint: second, from: 0.5, to: wide * 0.95, time: 0.28 + strength * 0.05, hold: 0.35, solid: true, spin: 14 });
        this.shot({ picture: 'spikes', at, tint: LIGHT.white, from: 0.35, to: wide * 0.68, time: 0.24 + strength * 0.04, hold: 0.35, solid: true, spin: -14 });
        this.shot({ picture: 'shock', at, tint: main, from: 0.25, to: wide, time: 0.34 + strength * 0.07, hold: 0.25, solid: true });
        this.shot({ picture: 'flare', at, from: 1 + strength * 0.4, to: 1.5 + strength * 0.8, time: 0.18 + strength * 0.05, hold: 0.2 });
        if (strength) this.shot({ picture: 'shock', at, tint: LIGHT.white, from: 0.3, to: wide * 1.3, time: 0.42 + strength * 0.07, delay: 0.06, hold: 0.2, solid: true });
        const fast = 300 + strength * 130;
        this.burst({ pictures, at, count: [7, 13, 22, 34][strength], tints: pictures[0] === 'bit-star' ? [main, second] : [main, second, LIGHT.dust], speed: [fast * 0.55, fast * 1.5], size: [20, 34 + strength * 5], life: [0.45, 0.75 + strength * 0.12], start: 30, gravity: 1000, drag: 2.4 });
        this.burst({ pictures: ['bit-star'], at, count: [2, 5, 10, 16][strength], tints: [LIGHT.gold, LIGHT.amber], speed: [fast * 0.6, fast * 1.3], size: [22, 38 + strength * 5], life: [0.5, 0.85 + strength * 0.12], start: 30, gravity: 800, drag: 2.2 });
        this.burst({ pictures: ['sparkle'], at, count: [4, 8, 14, 22][strength], tints: [LIGHT.white, LIGHT.gold], speed: [fast * 0.3, fast], size: [16, 40], life: [0.35, 0.8 + strength * 0.1], start: 20, gravity: 160, drag: 3, spin: 120, lit: true });
    }

    /** Sand cracks, or flies apart when the last of it goes. */
    dig(at: Vec3, open: boolean): void {
        this.shot({ picture: 'sand', at, tint: LIGHT.sand, from: 0.3, to: open ? 1.35 : 0.8, time: 0.45, solid: true, spin: 20 });
        this.shot({ picture: 'puff', at, tint: LIGHT.sand, from: 0.4, to: open ? 1.05 : 0.7, time: 0.5, solid: true, alpha: open ? 220 : 150, spin: 15 });
        this.burst({ pictures: ['bit-chip'], at, count: open ? 11 : 5, tints: [LIGHT.sand, LIGHT.clod], speed: [220, open ? 620 : 400], angle: [20, 160], size: [20, open ? 46 : 32], life: [0.4, 0.75], gravity: 1700, drag: 1, start: 24 });
        this.spray(this.grains, at, open ? 34 : 16, 330);
        if (open) this.shot({ picture: 'shock', at, tint: LIGHT.amber, from: 0.3, to: 0.95, time: 0.32, hold: 0.2, solid: true });
    }

    /** A lucky bag bursts open. */
    bag(at: Vec3): void {
        this.shot({ picture: 'rays', at, tint: LIGHT.mint, from: 0.4, to: 2.2, time: 0.9, spin: 60, hold: 0.5, solid: true });
        this.impact(at, 2, LIGHT.mint, LIGHT.amber, ['bit-star']);
        this.confetti(at, 30);
    }

    /** Something was taken: a golden burst that also shows on the pale windows. */
    taken(at: Vec3): void { this.impact(at, 1, LIGHT.amber, LIGHT.coral, ['bit-star']); }

    /** A source gave something away. */
    puff(at: Vec3): void { this.shot({ picture: 'puff', at, tint: LIGHT.white, from: 0.25, to: 0.75, time: 0.32, solid: true, alpha: 170, spin: 20 }); }

    twinkle(at: Vec3, delay = 0): void { this.shot({ picture: 'twinkle', at, tint: LIGHT.gold, from: 0.35, to: 0.8, time: 0.6, delay }); }

    splash(at: Vec3): void { this.shot({ picture: 'splash', at, tint: LIGHT.white, from: 0.35, to: 0.9, time: 0.55, solid: true, alpha: 220 }); }

    /** A rocket climbs, bursts at the given time and falls down in glowing stars. */
    firework(at: Vec3, delay: number, turn: number): void {
        const tint = [LIGHT.coral, LIGHT.gold, LIGHT.mint, LIGHT.sky][turn % 4], climb = Math.min(delay, 0.4), start = inside(this.shine, at);
        this.scheduleOnce(() => {
            const rocket = this.shot({ picture: 'streak', at, tint, from: 0.12, to: 0.1, time: climb, flat: 7, hold: 0.8 });
            tween(rocket).to(climb, {}, { onUpdate: (_, part = 0) => rocket.setPosition(start.x + (1 - part) * 26, start.y - 420 * (1 - part) ** 2) }).start();
        }, delay - climb);
        this.scheduleOnce(() => {
            this.shot({ picture: 'glow', at, tint, from: 1.4, to: 4, time: 0.55, hold: 0.05, alpha: 170 });
            this.shot({ picture: 'flare', at, from: 1, to: 1.8, time: 0.2, hold: 0.2 });
            this.burst({ pictures: ['streak'], at, count: 20, tints: [tint], speed: [640, 720], size: [62, 76], life: [0.85, 1.1], drag: 3.2, gravity: 190, start: 14, trail: true });
            this.burst({ pictures: ['streak'], at, count: 11, tints: [LIGHT.white, tint], speed: [300, 400], size: [44, 56], life: [0.7, 0.9], drag: 3, gravity: 170, start: 10, lit: true, trail: true });
            this.burst({ pictures: ['sparkle'], at, count: 9, tints: [LIGHT.white], speed: [200, 620], size: [26, 44], life: [0.9, 1.4], drag: 3, gravity: 120, spin: 160, lit: true });
            app.sounds.play('firework', 0.7);
        }, delay);
    }

    /** Pieces of paper that are thrown up and sail down. */
    confetti(at: Vec3, count: number): void { this.cannon(at, count, [20, 160], [260, 900]); }

    /** Paper shot in one direction, for example from the edge of the screen. */
    cannon(at: Vec3, count: number, angle: [number, number], speed: [number, number] = [900, 1900]): void {
        this.burst({ pictures: ['paper'], at, count, angle, speed, tints: PAPER, size: [20, 30], life: [1.3, 2.3], gravity: 420, drag: 2.3, spin: 380, flutter: true });
    }

    /** Coins, energy or items that fly to where they are counted. Calls back when the first one arrives. */
    fly(name: string, from: Vec3, to: Node, count: number, arrived?: () => void, size = 52): void {
        const start = inside(this.node, from), end = inside(this.node, middle(to));
        const shown = Math.min(count, 9);
        for (let one = 0; one < shown; one++) {
            const node = this.take(this.flyer), sprite = node.getComponentInChildren(Sprite)!, veil = node.getComponent(UIOpacity)!, streak = node.getComponentInChildren(MotionStreak);
            sprite.spriteFrame = app.picture(name);
            const scale = size / 104;
            node.setScale(scale * 0.4, scale * 0.4, 1);
            veil.opacity = 255;
            const angle = one / shown * Math.PI * 2 + Math.random(), out = new Vec3(start.x + Math.cos(angle) * (40 + shown * 7), start.y + Math.sin(angle) * (40 + shown * 7));
            node.setPosition(start);
            streak?.reset();
            tween(node).to(0.2, { position: out, scale: new Vec3(scale * 1.25, scale * 1.25, 1) }, { easing: 'quadOut' }).delay(0.05 + one * 0.045).call(() => {
                arc(node, out, end, 60 - one * 14, 0.42).call(() => {
                    this.give(this.flyer, node);
                    squash(to, 0.12);
                    app.sounds.play(name === 'icons/coin' ? 'clink' : 'tick', 0.5);
                    if (one === 0) { this.shot({ picture: 'sparkle', at: middle(to), tint: LIGHT.gold, from: 0.3, to: 0.9, time: 0.3, spin: 45 }); arrived?.(); }
                }).start();
            }).start();
        }
    }
}
