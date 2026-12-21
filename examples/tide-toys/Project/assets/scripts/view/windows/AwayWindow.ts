import { _decorator, Label, Node, RichText, Button } from 'cc';
import { app, word } from '../app';
import { GameWindow } from '../GameWindow';
import { LIGHT } from '../Fx';
import { middle } from '../motion';
const { ccclass, property } = _decorator;

/** What the buildings earned while the player was away. */
@ccclass('AwayWindow')
export class AwayWindow extends GameWindow {
    @property(RichText) text: RichText = null!;
    @property(Label) coins: Label = null!;
    @property(Label) cap: Label = null!;
    @property(Node) go: Node = null!;
    @property(Node) purse: Node = null!;

    fill(): void {
        const { game, now, book } = app.session, away = now - game.state.incomeAt;
        this.text.string = word('away.text', { time: app.words.time(away) });
        this.coins.string = '+' + game.waiting(now);
        this.cap.string = away >= book.rules.incomeCapHours * 3600 ? word('away.cap', { hours: book.rules.incomeCapHours }) : '';
        this.go.on(Button.EventType.CLICK, () => {
            const from = middle(this.purse), { happened } = app.session.run((session, at) => session.collect(at));
            const one = happened.find(other => other.type === 'collected');
            if (one) { app.screen.over.impact(from, 2, LIGHT.amber, LIGHT.coral, ['icons/coin', 'bit-star']); app.sounds.play('coins'); }
            if (one && app.screen.screenName === 'board') { app.screen.top.expect('icons/coin'); app.screen.over.fly('icons/coin', from, app.screen.top.coinIcon, 9, () => app.screen.top.settle('icons/coin')); }
            this.close();
        });
    }
}
