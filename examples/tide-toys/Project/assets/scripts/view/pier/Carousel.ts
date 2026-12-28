import { _decorator, Color, Component, Node, Sprite } from 'cc';
const { ccclass, property } = _decorator;

/** Sends the animals around the column: small and dark behind it, large and bright in front. */
@ccclass('Carousel')
export class Carousel extends Component {
    @property([Node]) animals: Node[] = [];
    /** Parents behind and in front of the building. */
    @property(Node) back: Node = null!;
    @property(Node) front: Node = null!;
    @property width = 84;
    @property depth = 15;
    @property seconds = 9;
    private angle = 0;
    private readonly shade = new Color();

    onEnable(): void { this.back.active = true; }

    onDisable(): void { if (this.back?.isValid) this.back.active = false; }

    update(passed: number): void {
        this.angle += passed / this.seconds * Math.PI * 2;
        const sorted: [Node, number][] = [];
        this.animals.forEach((animal, at) => {
            const angle = this.angle + at / this.animals.length * Math.PI * 2, near = -Math.sin(angle), parent = near > 0 ? this.front : this.back;
            if (animal.parent !== parent) parent.addChild(animal);
            animal.setPosition(Math.cos(angle) * this.width, Math.sin(angle) * this.depth + Math.sin(angle * 3 + at) * 6);
            const scale = 0.84 + near * 0.16;
            // They face the way they ride.
            animal.setScale(near > 0 ? scale : -scale, scale, 1);
            const light = Math.round(200 + near * 55);
            animal.getComponent(Sprite)!.color = this.shade.set(light, light, light, 255);
            sorted.push([animal, near]);
        });
        sorted.sort((a, b) => a[1] - b[1]).forEach(([animal]) => { if (animal.parent === this.front) animal.setSiblingIndex(this.front.children.length - 1); });
    }
}
