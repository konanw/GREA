import { _decorator, Component, instantiate, Node, Prefab, tween, Tween, UIOpacity, Vec3 } from 'cc';
import { app } from './app';
import type { GameWindow } from './GameWindow';
const { ccclass, property } = _decorator;

/** Opens, stacks and closes the windows of a screen. Each window is a prefab in common/windows with a script of the same name plus "Window". */
@ccclass('Windows')
export class Windows extends Component {
    @property(Node) dim: Node = null!;
    readonly stack: GameWindow[] = [];

    /** Resolves when the window is closed again. */
    open(name: string, data: any = {}): Promise<any> {
        return new Promise(resolve => {
            const node = instantiate(app.common.get('windows/' + name, Prefab)!);
            node.name = name;
            const window = node.getComponent('GameWindow') as GameWindow;
            window.finish = resolve;
            this.stack.push(window);
            this.node.addChild(node);
            this.arrange();
            window.fill(data);
            app.sounds.play('open');
            Tween.stopAllByTarget(node);
            node.setScale(0.6, 0.6, 1);
            tween(node).to(0.26, { scale: Vec3.ONE }, { easing: 'backOut' }).start();
        });
    }

    close(window: GameWindow, answer?: any): void {
        const at = this.stack.indexOf(window);
        if (at < 0) return;
        this.stack.splice(at, 1);
        app.sounds.play('close');
        const veil = window.node.getComponent(UIOpacity) ?? window.node.addComponent(UIOpacity);
        tween(veil).to(0.14, { opacity: 0 }).start();
        tween(window.node).to(0.14, { scale: new Vec3(0.8, 0.8, 1) }, { easing: 'quadIn' }).call(() => { window.node.destroy(); }).start();
        this.arrange();
        window.finish(answer);
    }

    /** The dim layer stands behind the window on top. */
    private arrange(): void {
        const top = this.stack[this.stack.length - 1], veil = this.dim.getComponent(UIOpacity)!;
        Tween.stopAllByTarget(veil);
        if (!top) { tween(veil).to(0.15, { opacity: 0 }).call(() => { this.dim.active = false; }).start(); return; }
        if (!this.dim.active) { this.dim.active = true; veil.opacity = 0; }
        tween(veil).to(0.2, { opacity: 255 }).start();
        top.node.setSiblingIndex(this.node.children.length - 1);
        this.dim.setSiblingIndex(this.node.children.length - 2);
    }

    /** A tap beside the window closes it. */
    has(name: string): boolean { return this.stack.some(window => window.node.name === name); }

    dismiss(): void { const top = this.stack[this.stack.length - 1]; if (top?.dismissable) top.close(); }
}
