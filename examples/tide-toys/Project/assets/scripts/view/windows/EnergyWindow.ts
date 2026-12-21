import { _decorator, Button, Label, Node, RichText, Sprite } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
const { ccclass, property } = _decorator;

@ccclass('EnergyWindow')
export class EnergyWindow extends GameWindow {
    @property(RichText) text: RichText = null!;
    @property(Label) gain: Label = null!;
    @property(Label) left: Label = null!;
    @property(Node) buy: Node = null!;
    @property(Label) price: Label = null!;

    fill(): void {
        this.buy.on(Button.EventType.CLICK, () => {
            const { reason } = app.session.run((game, now) => game.refill(app.session.day, now));
            if (reason) { app.screen.toast.say(word(reason === 'coins' ? 'toast.coins' : 'energy.none')); app.sounds.play('no'); return; }
            app.sounds.play('use');
            this.refresh();
        });
        this.schedule(() => this.refresh(), 0.5);
        this.refresh();
    }

    private refresh(): void {
        const { game, now, day, book } = app.session, price = game.energyPrice(day), left = book.rules.energyPrices.length - (game.state.bought.day === day ? game.state.bought.times : 0);
        const next = game.nextEnergy(now), text = next ? word('energy.text', { time: app.words.time(next), minutes: Math.round(book.rules.energySeconds / 60) }) : word('energy.full');
        if (this.text.string !== text) this.text.string = text;
        this.gain.string = word('energy.buy', { energy: book.rules.energyBought });
        this.left.string = price === null ? word('energy.none') : word('energy.left', { times: left });
        this.buy.active = price !== null;
        this.price.string = String(price ?? '');
        this.buy.getComponent(Sprite)!.spriteFrame = app.picture(price !== null && game.state.coins >= price ? 'ui/button-coral' : 'ui/button-grey');
    }
}
