import { _decorator, Button, Label, Node, Sprite, Toggle } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
import type { PierScreen } from '../pier/PierScreen';
import { Site } from '../pier/Site';
import { Gifts } from './Gifts';
const { ccclass, property } = _decorator;

/** The next repair of a building, or another decoration when it is finished. */
@ccclass('BuildWindow')
export class BuildWindow extends GameWindow {
    @property(Label) heading: Label = null!;
    @property(Label) step: Label = null!;
    @property(Label) work: Label = null!;
    @property(Sprite) picture: Sprite = null!;
    @property(Node) gains: Node = null!;
    @property(Label) income: Label = null!;
    @property(Node) gifts: Node = null!;
    @property(Node) styles: Node = null!;
    @property([Toggle]) styleToggles: Toggle[] = [];
    @property(Node) go: Node = null!;
    @property(Label) price: Label = null!;
    @property(Label) goWord: Label = null!;
    private building = '';
    private style = '';

    fill({ building }: { building: string }): void {
        const { game, book } = app.session, row = book.building.get(building)!, stage = game.stage(building), next = game.nextStage(building), last = stage >= 2;
        this.building = building;
        this.style = game.state.styles[building] ?? row.styles[0];
        this.heading.string = word('build.title', { building: word(building) });
        this.step.string = next ? word('build.step', { stage: stage + 1 }) : '';
        this.work.string = next ? word(`${building}.${stage + 1}`) : word('build.style');
        this.styles.active = last;
        this.gains.active = !!next;
        // The last step has both the choice and the gains.
        if (last) this.gains.setPosition(0, -286);
        this.income.string = word('build.income', { coins: next?.income ?? 0 });
        this.gifts.getComponent(Gifts)!.show(next?.gifts ?? []);
        this.styleToggles.forEach((toggle, at) => {
            toggle.isChecked = row.styles[at] === this.style;
            toggle.node.on(Toggle.EventType.TOGGLE, () => { if (toggle.isChecked) { this.style = row.styles[at]; this.preview(); app.sounds.play('tick'); } });
        });
        this.price.string = next ? String(next.cost) : '';
        this.price.node.parent!.getChildByName('Coin')!.active = !!next;
        this.goWord.string = word(next ? 'build.go' : 'build.change');
        const enough = !next || game.state.coins >= next.cost;
        this.go.getComponent(Sprite)!.spriteFrame = app.picture(enough ? 'ui/button-coral' : 'ui/button-grey');
        this.go.on(Button.EventType.CLICK, () => this.confirm());
        this.preview();
    }

    private preview(): void {
        const site = (app.screen as PierScreen).sites.map(node => node.getComponent(Site)!).find(one => one.building === this.building)!;
        this.picture.spriteFrame = site.frame(Math.min(3, app.session.game.stage(this.building) + 1), this.style);
    }

    private confirm(): void {
        const { session } = app;
        if (!session.game.nextStage(this.building)) { session.run(game => game.restyle(this.building, this.style)); this.close(); return; }
        const { reason } = session.run((game, now) => game.build(this.building, this.style, now));
        if (reason) { app.screen.toast.say(word('toast.coins')); app.sounds.play('no'); return; }
        this.close();
    }
}
