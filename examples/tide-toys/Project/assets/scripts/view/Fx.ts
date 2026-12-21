import { _decorator, Color, Component, instantiate, MotionStreak, Node, ParticleSystem2D, Prefab, Sprite, tween, Tween, UIOpacity, Vec3 } from 'cc';
import { app } from './app';
import { arc, inside, middle, squash } from './motion';
const { ccclass, property } = _decorator;

export const LIGHT = { gold: new Color(255, 214, 96), white: new Color(255, 255, 255), coral: new Color(255, 142, 110), mint: new Color(140, 240, 190), sky: new Color(140, 214, 255), amber: new Color(255, 176, 44), sand: new Color(240, 196, 100), dust: new Color(255, 244, 224) };
const PAPER = [new Color(243, 111, 82), new Color(96, 196, 150), new Color(250, 196, 68), new Color(92, 170, 226), new Color(255, 246, 228)];

interface Shot { picture: string; at: Vec3; tint?: Color; from?: number; to: number; time: number; spin?: number; delay?: number; alpha?: number; solid?: boolean; hold?: number }

/** Everything that flashes, flies and falls. Places are in the space of the screen. */
@ccclass('Fx')
export class Fx extends Component {
    /** A sprite that adds its light to what is behind it, and one that covers it. */
    @property(Prefab) light: Prefab = null!;
    @property(Prefab) solid: Prefab = null!;
    @property(Prefab) sparks: Prefab = null!;
    @property(Prefab) grains: Prefab = null!;
    @property(Prefab) flyer: Prefab = null!;
    private readonly spare = new Map<Prefab, Node[]>();

    private take(prefab: Prefab): Node {
        const node = this.spare.get(prefab)?.pop() ?? instantiate(prefab);
        node.active = true;
        this.node.addChild(node);
        return node;
    }

    private give(prefab: Prefab, node: Node): void {
        Tween.stopAllByTarget(node);
        node.removeFromParent();
        if (!this.spare.has(prefab)) this.spare.set(prefab, []);
        this.spare.get(prefab)!.push(node);
    }

    onDestroy(): void { for (const nodes of this.spare.values()) nodes.forEach(node => node.destroy()); }

    /** One picture that grows and fades. */
    shot(shot: Shot): Node {
        const prefab = shot.solid ? this.solid : this.light, node = this.take(prefab), sprite = node.getComponent(Sprite)!, veil = node.getComponent(UIOpacity)!;
        sprite.spriteFrame = app.picture('fx/' + shot.picture);
        sprite.color = shot.tint ?? Color.WHITE;
        node.setPosition(inside(this.node, shot.at));
        node.angle = Math.random() * 360 * (shot.spin === undefined ? 0 : 1);
        const from = shot.from ?? 0.3, alpha = shot.alpha ?? 255, hold = shot.hold ?? 0.35, turn = node.angle;
        node.setScale(from, from, 1);
        veil.opacity = shot.delay ? 0 : alpha;
        tween(node).delay(shot.delay ?? 0).to(shot.time, {}, {
            onUpdate: (_, part = 0) => {
                const grown = 1 - (1 - part) ** 3, scale = from + (shot.to - from) * grown;
                node.setScale(scale, scale, 1);
                node.angle = turn + (shot.spin ?? 0) * part;
                veil.opacity = alpha * (part < hold ? 1 : 1 - (part - hold) / (1 - hold));
            },
        }).call(() => this.give(prefab, node)).start();
        return node;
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

    /** Two things became one. The higher the level, the more there is to see. */
    merge(at: Vec3, level: number): void {
        const size = 1 + level * 0.14;
        // Light alone would turn the pale board white, so the shapes themselves are painted in full colour.
        this.shot({ picture: 'glow', at, tint: LIGHT.amber, from: 1, to: 2.7 * size, time: 0.36, hold: 0.15, solid: true, alpha: 210 });
        this.shot({ picture: 'burst', at, tint: LIGHT.amber, from: 0.4, to: 1.75 * size, time: 0.42, spin: 30, hold: 0.3, solid: true });
        this.shot({ picture: 'burst', at, tint: LIGHT.white, from: 0.3, to: 1.25 * size, time: 0.34, spin: -20, hold: 0.3, solid: true });
        this.shot({ picture: 'ring', at, tint: LIGHT.coral, from: 0.4, to: 2 * size, time: 0.45, hold: 0.3, solid: true });
        this.shot({ picture: 'glow', at, tint: LIGHT.gold, from: 0.6, to: 1.7, time: 0.2, hold: 0.1, alpha: 170 });
        this.spray(this.sparks, at, 14 + level * 7, 300 + level * 45);
        if (level < 4) return;
        this.shot({ picture: 'rays', at, tint: LIGHT.amber, from: 0.6, to: 2.1 * size, time: 0.9, spin: 70, hold: 0.45, alpha: 220, solid: true });
        this.shot({ picture: 'ring', at, tint: LIGHT.white, from: 0.3, to: 3 * size, time: 0.6, delay: 0.08, hold: 0.3, solid: true });
        if (level < 6) return;
        this.shot({ picture: 'dust', at, tint: LIGHT.dust, from: 0.6, to: 2.9, time: 0.7, solid: true, alpha: 220, hold: 0.2 });
        this.confetti(at, 34);
    }

    dig(at: Vec3, open: boolean): void {
        this.shot({ picture: 'sand', at, tint: LIGHT.sand, from: 0.3, to: open ? 1.35 : 0.8, time: 0.45, solid: true, spin: 20 });
        this.spray(this.grains, at, open ? 34 : 16, 330);
        if (open) this.shot({ picture: 'puff', at, tint: LIGHT.sand, from: 0.4, to: 1, time: 0.5, solid: true, alpha: 200, spin: 15 });
    }

    /** A lucky bag bursts open. */
    bag(at: Vec3): void {
        this.shot({ picture: 'glow', at, tint: LIGHT.gold, from: 0.8, to: 3.4, time: 0.5, hold: 0.2, solid: true, alpha: 220 });
        this.shot({ picture: 'rays', at, tint: LIGHT.amber, from: 0.5, to: 2.3, time: 0.8, spin: 60, hold: 0.4, solid: true });
        this.shot({ picture: 'burst', at, tint: LIGHT.mint, from: 0.3, to: 1.9, time: 0.45, spin: -30, hold: 0.3, solid: true });
        this.spray(this.sparks, at, 60, 560);
        this.confetti(at, 36);
    }

    /** Something was taken: a golden burst that also shows on the pale windows. */
    taken(at: Vec3): void {
        this.shot({ picture: 'glow', at, tint: LIGHT.amber, from: 0.5, to: 2.2, time: 0.4, hold: 0.2, solid: true, alpha: 200 });
        this.shot({ picture: 'burst', at, tint: LIGHT.amber, from: 0.3, to: 1.7, time: 0.45, spin: 25, hold: 0.3, solid: true });
        this.shot({ picture: 'twinkle', at, tint: LIGHT.coral, from: 0.4, to: 1.3, time: 0.6, solid: true });
        this.spray(this.sparks, at, 30, 420);
    }

    /** A source gave something away. */
    puff(at: Vec3): void { this.shot({ picture: 'puff', at, tint: LIGHT.white, from: 0.25, to: 0.75, time: 0.32, solid: true, alpha: 170, spin: 20 }); }

    twinkle(at: Vec3, delay = 0): void { this.shot({ picture: 'twinkle', at, tint: LIGHT.gold, from: 0.35, to: 0.8, time: 0.6, delay }); }

    splash(at: Vec3): void { this.shot({ picture: 'splash', at, tint: LIGHT.white, from: 0.35, to: 0.9, time: 0.55, solid: true, alpha: 220 }); }

    /** Something large is finished and drops into place. */
    landed(at: Vec3, grand: boolean): void {
        const size = grand ? 1.35 : 1;
        this.shot({ picture: 'dust', at, tint: LIGHT.dust, from: 0.7, to: 3.1 * size, time: 0.75, solid: true, hold: 0.2 });
        this.shot({ picture: 'glow', at, tint: LIGHT.gold, from: 2, to: 5.5 * size, time: 0.45, hold: 0.05, alpha: 130 });
        this.shot({ picture: 'ring', at, tint: LIGHT.white, from: 0.5, to: 3.8 * size, time: 0.55, hold: 0.1 });
        for (let turn = 0; turn < 7; turn++) {
            const angle = turn / 7 * Math.PI * 2, side = new Vec3(at.x + Math.cos(angle) * 130, at.y + Math.sin(angle) * 46);
            this.shot({ picture: 'puff', at: side, tint: LIGHT.dust, from: 0.35, to: 1.05, time: 0.6 + turn * 0.03, solid: true, spin: 40, alpha: 230 });
        }
        this.spray(this.sparks, at, 70, 620);
        this.confetti(new Vec3(at.x, at.y + 120), grand ? 90 : 46);
        if (grand) for (let shot = 0; shot < 5; shot++) this.firework(new Vec3(at.x + (Math.random() - 0.5) * 460, at.y + 200 + Math.random() * 260), 0.25 + shot * 0.22, shot);
    }

    firework(at: Vec3, delay: number, turn: number): void {
        const tint = [LIGHT.coral, LIGHT.gold, LIGHT.mint, LIGHT.sky][turn % 4];
        this.shot({ picture: 'burst', at, tint, from: 0.2, to: 2.1, time: 0.7, delay, spin: 12 });
        this.shot({ picture: 'glow', at, tint, from: 0.6, to: 3.6, time: 0.4, delay, hold: 0.05, alpha: 110 });
        this.shot({ picture: 'twinkle', at, tint: LIGHT.white, from: 0.7, to: 1.7, time: 1, delay: delay + 0.12 });
        this.scheduleOnce(() => app.sounds.play('firework', 0.7), delay);
    }

    /** Pieces of paper that are thrown up and sail down. */
    confetti(at: Vec3, count: number): void {
        const start = inside(this.node, at);
        for (let piece = 0; piece < count; piece++) {
            const node = this.take(this.solid), sprite = node.getComponent(Sprite)!, veil = node.getComponent(UIOpacity)!;
            sprite.spriteFrame = app.picture('fx/paper');
            sprite.color = PAPER[piece % PAPER.length];
            const angle = Math.random() * Math.PI * 2, speed = 240 + Math.random() * 520, x = Math.cos(angle) * speed * 0.75, y = Math.abs(Math.sin(angle)) * speed + 160;
            const time = 1.1 + Math.random() * 0.9, turn = 300 + Math.random() * 700, sway = Math.random() * 6;
            tween(node).to(time, {}, {
                onUpdate: (_, part = 0) => {
                    const passed = part * time, drag = 1 - Math.exp(-passed * 2.4);
                    node.setPosition(start.x + x * drag / 1.6 + Math.sin(passed * 5 + sway) * 14, start.y + y * drag / 2 - 210 * passed * passed);
                    node.angle = turn * part;
                    node.setScale(0.075, 0.105 * Math.cos(passed * 9 + sway), 1);
                    veil.opacity = part < 0.75 ? 255 : 255 * (1 - (part - 0.75) * 4);
                },
            }).call(() => this.give(this.solid, node)).start();
        }
    }

    /** Coins, energy or items that fly to where they are counted. Calls back when the first one arrives. */
    fly(picture: string, from: Vec3, to: Node, count: number, arrived?: () => void, size = 52): void {
        const start = inside(this.node, from), end = inside(this.node, middle(to));
        const shown = Math.min(count, 9);
        for (let one = 0; one < shown; one++) {
            const node = this.take(this.flyer), sprite = node.getComponentInChildren(Sprite)!, veil = node.getComponent(UIOpacity)!, streak = node.getComponentInChildren(MotionStreak);
            sprite.spriteFrame = app.picture(picture);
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
                    app.sounds.play(picture === 'icons/coin' ? 'clink' : 'tick', 0.5);
                    if (one === 0) { this.shot({ picture: 'sparkle', at: middle(to), tint: LIGHT.gold, from: 0.3, to: 0.9, time: 0.3, spin: 45 }); arrived?.(); }
                }).start();
            }).start();
        }
    }
}
