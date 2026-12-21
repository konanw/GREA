import { _decorator, Component, UITransform, view, View } from 'cc';
const { ccclass, property } = _decorator;

/** Scales a background so that it fills screens of every shape without being stretched. */
@ccclass('Cover')
export class Cover extends Component {
    /** 0 keeps the bottom in place when the picture is taller than the screen, 1 the top. */
    @property anchor = 0.5;

    onEnable(): void { view.on('canvas-resize', this.fit, this); this.fit(); }

    onDisable(): void { view.off('canvas-resize', this.fit, this); }

    private fit(): void {
        const screen = View.instance.getVisibleSize(), size = this.getComponent(UITransform)!.contentSize;
        const scale = Math.max(screen.width / size.width, screen.height / size.height);
        this.node.setScale(scale, scale, 1);
        this.node.setPosition(0, (0.5 - this.anchor) * (size.height * scale - screen.height));
    }
}
