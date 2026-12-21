import { Node, tween, Tween, UITransform, Vec3 } from 'cc';

/** Small movements that many screens use. */

export function middle(node: Node): Vec3 {
    const box = node.getComponent(UITransform)!;
    return box.convertToWorldSpaceAR(new Vec3((0.5 - box.anchorX) * box.width, (0.5 - box.anchorY) * box.height));
}

/** Where a place of the screen is inside this node. */
export function inside(node: Node, world: Vec3): Vec3 { return node.getComponent(UITransform)!.convertToNodeSpaceAR(world); }

export function wait(node: Node, seconds: number): Promise<void> {
    return new Promise(done => tween(node).delay(seconds).call(() => done()).start());
}

/** Squeeze and spring back, as if the thing were made of clay. */
export function pop(node: Node, from = 0.3, over = 1.22, time = 0.34): void {
    Tween.stopAllByTarget(node);
    node.setScale(from, from, 1);
    tween(node).to(time * 0.42, { scale: new Vec3(over, over, 1) }, { easing: 'quadOut' })
        .to(time * 0.26, { scale: new Vec3(0.92, 1.05, 1) }, { easing: 'sineInOut' })
        .to(time * 0.32, { scale: Vec3.ONE }, { easing: 'sineOut' }).start();
}

export function squash(node: Node, strength = 0.18): void {
    Tween.stopAllByTarget(node);
    node.setScale(Vec3.ONE);
    tween(node).to(0.06, { scale: new Vec3(1 + strength, 1 - strength, 1) }, { easing: 'quadOut' })
        .to(0.1, { scale: new Vec3(1 - strength * 0.6, 1 + strength * 0.7, 1) }, { easing: 'sineInOut' })
        .to(0.12, { scale: Vec3.ONE }, { easing: 'backOut' }).start();
}

/** Come down on the page from above and stay, like a rubber stamp. */
export function stamp(node: Node, from = 2.4, time = 0.16): void {
    Tween.stopAllByTarget(node);
    node.setScale(from, from, 1);
    tween(node).to(time, { scale: new Vec3(0.88, 0.88, 1) }, { easing: 'quadIn' }).to(0.09, { scale: new Vec3(1.1, 1.1, 1) }, { easing: 'quadOut' }).to(0.09, { scale: Vec3.ONE }, { easing: 'sineInOut' }).start();
}

/** Fly in an arc; both places are inside the parent of the node. */
export function arc(node: Node, from: Vec3, to: Vec3, height: number, time: number, delay = 0): Tween<Node> {
    node.setPosition(from);
    const place = new Vec3();
    return tween(node).delay(delay).to(time, {}, {
        easing: 'sineInOut',
        onUpdate: (_, part = 0) => {
            Vec3.lerp(place, from, to, part);
            place.y += Math.sin(part * Math.PI) * height;
            node.setPosition(place);
        },
    });
}

const resting = new WeakMap<Node, Vec3>();

/** Shake a layer and leave it exactly where it was. */
export function shake(node: Node, strength: number, time = 0.35): void {
    // A second shake may start before the first one is over.
    const rest = resting.get(node) ?? node.position.clone();
    resting.set(node, rest);
    Tween.stopAllByTarget(node);
    tween(node).to(time, {}, {
        onUpdate: (_, part = 0) => {
            const left = strength * (1 - part) ** 2;
            node.setPosition(rest.x + Math.sin(part * 47) * left, rest.y + Math.cos(part * 61) * left);
        },
    }).call(() => node.setPosition(rest)).start();
}
