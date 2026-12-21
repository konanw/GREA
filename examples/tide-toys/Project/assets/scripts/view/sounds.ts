import { AudioClip, AudioSource, director, game, Node } from 'cc';

/** The same sound does not start again within this many seconds: nine coins that land together are one sound, not a crash. */
const REST = 0.045;

/**
 * Plays sounds by name from common/sounds. Files called name, name-b and name-c are versions of one sound that take turns.
 * A name without a file stays silent.
 */
export class Sounds {
    private readonly effects: AudioSource;
    private readonly music: AudioSource;
    private readonly clips = new Map<string, AudioClip>();
    private song = '';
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
        this.music.volume = 0.85;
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
    }

    sing(name: string): void {
        const clip = this.clips.get(name);
        if (!clip || this.song === name) return;
        this.song = name;
        this.music.stop();
        this.music.clip = clip;
        if (this.musicOn) this.music.play();
    }

    setMusic(on: boolean): void {
        this.musicOn = on;
        if (!this.music.clip) return;
        if (on) this.music.play(); else this.music.pause();
    }
}
