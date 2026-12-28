import { _decorator, Component, Node } from 'cc';
import { Site } from './Site';
const { ccclass, property } = _decorator;

/** One part of the coast: a background with four buildings. Each is a prefab in a bundle of its own. */
@ccclass('Area')
export class Area extends Component {
    @property([Node]) sites: Node[] = [];

    get all(): Site[] { return this.sites.map(node => node.getComponent(Site)!); }
}
