import { _decorator, assetManager, AssetManager, AudioClip, Button, Component, director, instantiate, JsonAsset, Label, Node, Prefab, profiler, ProgressBar, ResolutionPolicy, Sprite, SpriteFrame, sys, tween, Vec3, view, screen } from 'cc';
import { DEBUG } from 'cc/env';
import { Session } from '../app/session';
import type { Clock, Disk } from '../app/session';
import { Words } from '../app/words';
import { Book, mistakes } from '../core/tables';
import { app } from '../view/app';
import { Sounds } from '../view/sounds';
import { openTestDoor } from './testDoor';
const { ccclass, property } = _decorator;

const TABLES = ['rules', 'items', 'orders', 'areas', 'buildings', 'levels', 'quests', 'passers', 'daily', 'collection'];
/** The bundle and the prefab of every area. */
const AREAS: Record<string, string> = { harbor: 'pier', market: 'market', bay: 'bay' };

const disk: Disk = {
    read: name => sys.localStorage.getItem(name),
    write: (name, text) => { try { sys.localStorage.setItem(name, text); return true; } catch { return false; } },
};

/** The clock of the device. The test door can move it forward. */
export const clock: Clock & { ahead: number } = {
    ahead: 0,
    seconds() { return Date.now() / 1000 + this.ahead; },
    day() { const now = new Date(this.seconds() * 1000); return Math.floor((now.getTime() - now.getTimezoneOffset() * 60000) / 86400000); },
};

/** The first scene: loads what every screen needs, puts the game together and opens it. The only place that knows all parts. */
@ccclass('Boot')
export class Boot extends Component {
    @property(ProgressBar) progress: ProgressBar = null!;
    @property(Label) status: Label = null!;
    @property(Node) retry: Node = null!;
    @property(Sprite) logo: Sprite = null!;
    @property(SpriteFrame) logoZh: SpriteFrame = null!;
    @property(SpriteFrame) logoEn: SpriteFrame = null!;

    onLoad(): void {
        profiler.hideStats();
        this.logo.spriteFrame = this.language() === 'zh' ? this.logoZh : this.logoEn;
        this.fit();
        view.on('canvas-resize', this.fit, this);
        this.retry.on(Button.EventType.CLICK, () => this.load());
        const { logo } = this;
        logo.node.setScale(0.5, 0.5, 1);
        tween(logo.node).to(0.5, { scale: Vec3.ONE }, { easing: 'backOut' }).start();
    }

    start(): void { this.load(); }

    onDestroy(): void { view.off('canvas-resize', this.fit, this); fitScreen(); view.on('canvas-resize', fitScreen); }

    private fit(): void { fitScreen(); }

    private language(): string {
        try { const kept = JSON.parse(disk.read('tide-toys.settings') ?? '{}').language; if (kept) return kept; } catch { /* use the language of the device */ }
        return sys.language === 'zh' ? 'zh' : 'en';
    }

    private async load(): Promise<void> {
        const chinese = this.language() === 'zh';
        this.retry.active = false;
        this.progress.node.active = true;
        this.status.string = chinese ? '潮水正在涨上来…' : 'The tide is coming in…';
        try {
            const common = await bundle('common');
            const shares = [['config', JsonAsset, .05], ['labels', JsonAsset, .05], ['ui', SpriteFrame, .1], ['icons', SpriteFrame, .1], ['items', SpriteFrame, .25], ['people', SpriteFrame, .05], ['fx', SpriteFrame, .1], ['views', SpriteFrame, .05], ['windows', Prefab, .1]] as const;
            let before = 0;
            for (const [folder, type, share] of shares) {
                await new Promise<void>((done, fail) => common.loadDir(folder, type as any, (finished, total) => { this.progress.progress = before + share * finished / Math.max(1, total); }, error => error ? fail(error) : done()));
                before += share;
            }
            if (common.getDirWithPath('sounds', AudioClip).length) await new Promise<void>((done, fail) => common.loadDir('sounds', AudioClip, error => error ? fail(error) : done()));
            this.compose(common);
            const [board, pier] = await Promise.all([bundle('board'), bundle('pier')]);
            await Promise.all([[board, 'Board'], [pier, 'Pier']].map(([from, name]) => new Promise<void>((done, fail) => (from as AssetManager.Bundle).preloadScene(name as string, error => error ? fail(error) : done()))));
            this.progress.progress = 1;
            director.loadScene('Board');
        } catch (error) {
            console.error(error);
            this.status.string = chinese ? '有东西没有加载成功，请检查网络后重试。' : 'Something could not be loaded. Check the network and try again.';
            this.progress.node.active = false;
            this.retry.active = true;
        }
    }

    private compose(common: AssetManager.Bundle): void {
        const json = (path: string) => common.get(path, JsonAsset)!.json as any;
        const tables = Object.fromEntries(TABLES.map(name => [name, json('config/' + name)])) as any, wrong = DEBUG ? mistakes(tables) : [];
        if (wrong.length) throw new Error(wrong.join('\n'));
        const session = new Session(new Book(tables), disk, clock, this.language());
        app.common = common;
        app.guide = json('config/guide');
        // Begin with the area that has work to do.
        app.area = tables.areas.find(({ id }: { id: string }) => !session.game.finished(id))?.id ?? tables.areas[tables.areas.length - 1].id;
        app.fetchArea = async id => {
            const from = await bundle(AREAS[id]);
            return new Promise((done, fail) => from.load('areas/' + id, Prefab, (error, prefab) => error ? fail(error) : done(prefab)));
        };
        app.session = session;
        app.words = new Words({ zh: json('labels/zh'), en: json('labels/en') }, session.settings.language);
        app.picture = path => {
            const frame = common.get(path + '/spriteFrame', SpriteFrame);
            if (!frame) throw new Error('no picture ' + path);
            return frame;
        };
        app.sounds = new Sounds(common.getDirWithPath('sounds', AudioClip).map(one => common.get(one.path, AudioClip)!).filter(Boolean));
        app.sounds.soundOn = session.settings.sound;
        app.sounds.setMusic(session.settings.music);
        if (DEBUG) openTestDoor(clock);
    }
}

/** 750 units are as wide as a phone; on wide screens the height decides, with room at the sides. */
function fitScreen(): void {
    const { width, height } = screen.windowSize;
    view.setDesignResolutionSize(750, 1334, width / height > 750 / 1334 ? ResolutionPolicy.SHOW_ALL : ResolutionPolicy.FIXED_WIDTH);
}

function bundle(name: string): Promise<AssetManager.Bundle> {
    return new Promise((done, fail) => assetManager.loadBundle(name, (error, loaded) => error ? fail(error) : done(loaded)));
}
