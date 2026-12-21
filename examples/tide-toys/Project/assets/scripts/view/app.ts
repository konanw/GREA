import type { AssetManager, SpriteFrame } from 'cc';
import type { Session } from '../app/session';
import type { Words } from '../app/words';
import type { Sounds } from './sounds';
import type { GameScreen } from './GameScreen';

/** Which steps of the introduction there are; see common/config/guide.json. */
export interface GuideStep { scene: string; say: string; happy?: boolean; target?: string; until?: string }

/** What all screens share. Boot fills it in once, before the first screen opens. */
export const app = {} as {
    session: Session;
    words: Words;
    sounds: Sounds;
    guide: GuideStep[];
    common: AssetManager.Bundle;
    /** Whether the window with the income of the time away has been shown since the game was opened. */
    welcomed: boolean;
    /** The screen that is open now. */
    screen: GameScreen;
    /** A picture of the common bundle, such as 'items/gear1'. */
    picture(path: string): SpriteFrame;
    /** Leave this screen for another: 'board' or 'pier'. */
    go(name: string): void;
};

export const word = (key: string, values?: Record<string, string | number>): string => app.words.get(key, values);
