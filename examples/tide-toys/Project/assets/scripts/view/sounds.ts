import { AudioClip, AudioSource, director, Node } from 'cc';

/** Plays sounds by name from common/sounds. A name without a file stays silent, so that sounds can be added later without touching the game. */
export class Sounds {
    private readonly effects: AudioSource;
    private readonly music: AudioSource;
    private readonly clips = new Map<string, AudioClip>();
    private song = '';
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
        this.music.volume = 0.6;
    }

    play(name: string, volume = 1): void {
        const clip = this.clips.get(name);
        if (clip && this.soundOn) this.effects.playOneShot(clip, volume);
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
