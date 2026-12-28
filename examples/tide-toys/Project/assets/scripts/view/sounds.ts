import { AudioClip, AudioSource, director, game, Node, tween, Tween } from 'cc';

/** The same sound does not start again within this many seconds: nine coins that land together are one sound, not a crash. */
const REST = 0.045;
/** A song is played this often before the next one of its list begins. */
const ROUNDS = 3;
const MUSIC = 0.85;
/** Big moments, during which the music steps back, and for how many seconds. */
const MOMENTS: Record<string, number> = { 'merge-6': 1, 'merge-7': 1.4, 'merge-8': 2, land: 0.9, levelup: 2, fanfare: 2.2 };

/**
 * Plays sounds by name from common/sounds. Files called name, name-b and name-c are versions of one sound that take turns.
 * A name without a file stays silent.
 */
export class Sounds {
    private readonly effects: AudioSource;
    private readonly music: AudioSource;
    private readonly clips = new Map<string, AudioClip>();
    private songs: AudioClip[] = [];
    private song = 0;
    /** The volume of the music is its fade times how far it steps back. */
    private readonly level = { fade: 1, back: 1 };
    private readonly turns = new Map<string, number>();
    private readonly last = new Map<string, number>();
    soundOn = true;
    private musicOn = true;

    constructor(clips: AudioClip[]) {
        for (const clip of clips) this.clips.set(clip.name, clip);
        const node = new Node('Sounds');
        director.getScene()!.addChild(node);
        director.addPersistRootNode(node);
        this.effects = node.addComponent(AudioSource);
        this.music = node.addComponent(AudioSource);
        this.music.loop = true;
        this.music.volume = MUSIC;
    }

    play(name: string, volume = 1): void {
        const now = game.totalTime / 1000;
        if (!this.soundOn || now - (this.last.get(name) ?? -1) < REST) return;
        const versions = ['', '-b', '-c'].map(end => this.clips.get(name + end)).filter((clip): clip is AudioClip => !!clip);
        if (!versions.length) return;
        const turn = this.turns.get(name) ?? 0;
        this.turns.set(name, turn + 1);
        this.last.set(name, now);
        this.effects.playOneShot(versions[turn % versions.length], volume);
        if (MOMENTS[name]) this.stepBack(MOMENTS[name]);
    }

    private readonly mix = () => { this.music.volume = MUSIC * this.level.fade * this.level.back; };

    private stepBack(seconds: number): void {
        const { level, mix } = this, step = (back: number) => ({ back });
        Tween.stopAllByTag(1, level);
        tween(level).tag(1).to(0.08, step(0.4), { onUpdate: mix }).delay(seconds).to(0.7, step(1), { onUpdate: mix }).start();
    }

    /** Songs that take turns, each a few rounds long. The song that plays goes on when it is in the new list too. */
    sing(...names: string[]): void {
        const songs = names.map(name => this.clips.get(name)).filter((clip): clip is AudioClip => !!clip), { clip } = this.music;
        if (!songs.length || names.join() === this.songs.map(one => one.name).join()) return;
        this.songs = songs;
        this.song = Math.max(0, clip ? songs.indexOf(clip) : 0);
        if (clip !== songs[this.song]) this.change(clip ? 0.5 : 0); else this.wait();
    }

    /** Fade out, put on the song whose turn it is, fade in. */
    private change(out: number): void {
        const { level, mix, music } = this;
        Tween.stopAllByTag(2, level);
        tween(level).tag(2).to(out, { fade: 0 }, { onUpdate: mix }).call(() => {
            music.stop();
            music.clip = this.songs[this.song];
            if (this.musicOn) music.play();
            this.wait();
        }).to(0.6, { fade: 1 }, { onUpdate: mix }).start();
    }

    private wait(): void {
        const { level, songs } = this;
        Tween.stopAllByTag(3, level);
        if (songs.length > 1) tween(level).tag(3).delay(songs[this.song].getDuration() * ROUNDS - 1.5).call(() => { this.song = (this.song + 1) % songs.length; this.change(1.5); }).start();
    }

    setMusic(on: boolean): void {
        this.musicOn = on;
        if (!this.music.clip) return;
        if (on) this.music.play(); else this.music.pause();
    }
}
