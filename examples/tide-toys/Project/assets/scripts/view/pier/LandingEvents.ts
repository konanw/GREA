import { _decorator, Component } from 'cc';
import { Site } from './Site';
const { ccclass } = _decorator;

/** Receives the event in the clip "drop"; clips can only call components on their own node. */
@ccclass('LandingEvents')
export class LandingEvents extends Component {
    onLanded(): void { this.node.parent!.getComponent(Site)!.onLanded(); }
}
