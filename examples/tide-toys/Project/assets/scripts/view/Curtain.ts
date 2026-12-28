import { _decorator, Component, tween, UITransform, Vec3, View } from 'cc';
const { ccclass } = _decorator;

/** A wave that rolls over the screen when one screen makes room for the next. Its water catches all touches. */
@ccclass('Curtain')
export class Curtain extends Component {
    private get height(): number { return Math.max(View.instance.getVisibleSize().height, this.getComponent(UITransform)!.height) + 260; }

    /** Start covered and let the water run off. */
    rise(): void {
        this.node.active = true;
        this.node.setPosition(0, 0);
        tween(this.node).delay(0.08).to(0.5, { position: new Vec3(0, -this.height) }, { easing: 'cubicIn' }).call(() => { this.node.active = false; }).start();
    }

    fall(done: () => void): void {
        this.node.active = true;
        this.node.setPosition(0, -this.height);
        tween(this.node).to(0.45, { position: Vec3.ZERO }, { easing: 'cubicOut' }).call(done).start();
    }
}
