import { _decorator, Component, Label, tween, Tween, UIOpacity, UITransform, Vec3 } from 'cc';
const { ccclass, property } = _decorator;

/** One line that appears for a moment. */
@ccclass('Toast')
export class Toast extends Component {
    @property(Label) label: Label = null!;

    say(text: string): void {
        const veil = this.getComponent(UIOpacity)!;
        this.node.active = true;
        this.label.string = text;
        this.label.updateRenderData(true);
        const box = this.getComponent(UITransform)!;
        box.width = Math.min(690, this.label.node.getComponent(UITransform)!.width + 90);
        Tween.stopAllByTarget(this.node);
        Tween.stopAllByTarget(veil);
        veil.opacity = 255;
        this.node.setPosition(0, -40);
        this.node.setScale(0.7, 0.7, 1);
        tween(this.node).to(0.18, { scale: Vec3.ONE, position: new Vec3(0, 0) }, { easing: 'backOut' }).start();
        tween(veil).delay(1.6).to(0.3, { opacity: 0 }).call(() => { this.node.active = false; }).start();
    }
}
