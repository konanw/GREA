import { _decorator, Button, director, Label, Node, Toggle } from 'cc';
import { app } from '../app';
import { GameWindow } from '../GameWindow';
const { ccclass, property } = _decorator;

const NAMES: Record<string, string> = { zh: '中文', en: 'English' };

@ccclass('SettingsWindow')
export class SettingsWindow extends GameWindow {
    @property(Toggle) music: Toggle = null!;
    @property(Toggle) sound: Toggle = null!;
    @property(Node) language: Node = null!;
    @property(Label) languageName: Label = null!;
    @property(Node) restart: Node = null!;

    fill(): void {
        const { session, words, sounds } = app, { settings } = session;
        this.music.isChecked = settings.music;
        this.sound.isChecked = settings.sound;
        this.languageName.string = NAMES[words.language];
        this.music.node.on(Toggle.EventType.TOGGLE, () => { settings.music = this.music.isChecked; sounds.setMusic(settings.music); session.keepSettings(); });
        this.sound.node.on(Toggle.EventType.TOGGLE, () => { settings.sound = sounds.soundOn = this.sound.isChecked; session.keepSettings(); });
        this.language.on(Button.EventType.CLICK, () => {
            const all = words.languages;
            settings.language = all[(all.indexOf(words.language) + 1) % all.length];
            words.choose(settings.language);
            session.keepSettings();
            this.languageName.string = NAMES[settings.language];
        });
        this.restart.on(Button.EventType.CLICK, async () => {
            if (!await app.screen.windows.open('Notice', { title: 'settings.restart', text: 'settings.restart.ask', ask: true })) return;
            session.restart();
            app.area = 'harbor';
            director.loadScene('Board');
        });
    }
}
