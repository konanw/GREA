import { _decorator, Component } from 'cc';
import { app } from './app';
const { ccclass, property } = _decorator;

/** Base of all windows. */
@ccclass('GameWindow')
export class GameWindow extends Component {
    /** Whether a tap beside it closes the window. */
    @property dismissable = true;
    finish: (answer?: any) => void = () => {};

    /** Show the data the window was opened with. */
    fill(_data: any): void {}

    /** Also the handler of the cross in the corner. */
    close(): void { app.screen.windows.close(this); }

    protected answer(value: any): void { app.screen.windows.close(this, value); }
}
