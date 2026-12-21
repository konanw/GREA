import { _decorator, Component, Node } from 'cc';
const { ccclass, property } = _decorator;

/** A ferris wheel: the ring turns, the cabins hang straight. */
@ccclass('Wheel')
export class Wheel extends Component {
    @property(Node) ring: Node = null!;
    @property([Node]) cabins: Node[] = [];
    @property radius = 120;
    @property seconds = 22;
    private angle = 0;

    update(passed: number): void {
        this.angle += passed / this.seconds * 360;
        this.ring.angle = this.angle;
        this.cabins.forEach((cabin, at) => {
            const turn = (this.angle + at / this.cabins.length * 360) * Math.PI / 180;
            cabin.setPosition(Math.cos(turn) * this.radius, Math.sin(turn) * this.radius - 22);
            cabin.angle = Math.sin(turn * 2 + at) * 4;
        });
    }
}
