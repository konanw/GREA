import { _decorator, Button, Component, Node } from 'cc';
import { app } from './app';
import type { GameWindow } from './GameWindow';
const { ccclass } = _decorator;

/** The cross of the window frame. The frame is a prefab of its own, so it looks for its window when it is pressed. */
@ccclass('CloseButton')
export class CloseButton extends Component {
    onLoad(): void {
        this.node.on(Button.EventType.CLICK, () => {
            for (let node: Node | null = this.node.parent; node; node = node.parent) {
                const window = node.getComponent('GameWindow') as GameWindow | null;
                if (window) { app.sounds.play('tick'); window.close(); return; }
            }
        });
    }
}
