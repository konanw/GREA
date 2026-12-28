/** Loads the rules of the game in Node, straight from the TypeScript files that Creator compiles. Needs Node 22.18 or newer. */
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { fileURLToPath } from 'node:url';

registerHooks({
    resolve: (name, context, next) => next(name.startsWith('.') && !/\.\w+$/.test(name) ? name + '.ts' : name, context),
    load: (url, context, next) => next(url, url.endsWith('.ts') ? { ...context, format: 'module-typescript' } : context),
});

const PROJECT = new URL('../Project/assets/', import.meta.url);
const load = name => import(new URL(`scripts/${name}.ts`, PROJECT));

export const { Book, mistakes } = await load('core/tables');
export const { Game } = await load('core/game');
export const { pack, unpack } = await load('core/save');
export const { Session } = await load('app/session');
export const path = name => fileURLToPath(new URL(name, PROJECT));
export const read = name => JSON.parse(readFileSync(path(name), 'utf8'));
export const NAMES = ['rules', 'items', 'orders', 'areas', 'buildings', 'levels', 'quests', 'passers', 'daily', 'collection'];
export const tables = () => Object.fromEntries(NAMES.map(name => [name, read(`common/config/${name}.json`)]));
