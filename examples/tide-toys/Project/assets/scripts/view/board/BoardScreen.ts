import { _decorator, Button, EventTouch, instantiate, Label, Node, Prefab, Sprite, SpriteFrame, Tween, UITransform, Vec3 } from 'cc';
import type { Happening, Refusal } from '../../core/game';
import { app, word } from '../app';
import { GameScreen } from '../GameScreen';
import { LIGHT } from '../Fx';
import { inside, middle, pop, shake, squash } from '../motion';
import { WordLabel } from '../WordLabel';
import { CellView } from './CellView';
import { grade, MEET, showMerge } from './mergeShow';
import { OrderCard } from './OrderCard';
const { ccclass, property } = _decorator;

/** Size of a cell on the workbench. */
const CELL = 114;
/** After this many quiet seconds two items that fit wiggle. */
const QUIET = 7;

/** The workbench with the customers. */
@ccclass('BoardScreen')
export class BoardScreen extends GameScreen {
    readonly screenName = 'board';
    @property(Node) grid: Node = null!;
    @property(Prefab) cellPrefab: Prefab = null!;
    @property([Node]) cards: Node[] = [];
    @property([SpriteFrame]) people: SpriteFrame[] = [];
    @property(Sprite) infoPicture: Sprite = null!;
    @property(Label) infoName: Label = null!;
    @property(Label) infoHint: Label = null!;
    @property(Node) infoButton: Node = null!;
    @property(Label) infoButtonLabel: Label = null!;
    @property(Node) infoArea: Node = null!;
    @property(Node) giftButton: Node = null!;
    @property(Label) giftCount: Label = null!;
    @property(Node) storeButton: Node = null!;
    @property(Node) questButton: Node = null!;
    @property(Node) questBadge: Node = null!;
    @property(Node) pierButton: Node = null!;
    @property(Node) pierBadge: Node = null!;
    private cells: CellView[] = [];
    private chosen = -1;
    /** The cell the player chose with a tap. Things that a merge or a move chose are not used by the next tap. */
    private tappedOn = -1;
    private held = -1;
    private dragging = false;
    private readonly started = new Vec3();
    private quiet = 0;
    /** Cells whose new item is still shown large in front of the workbench, and how to end that. */
    private readonly shows = new Map<number, { item: string; end: () => void }>();

    portrait(name: string): SpriteFrame { return this.people.find(frame => frame.name === name)!; }

    visitor(name: string, last: string): string {
        const here = [...this.orders.map(card => card.customer), last];
        if (!here.includes(name)) return name;
        const others = this.people.map(frame => frame.name).filter(one => !here.includes(one));
        return others[Math.floor(Math.random() * others.length)] ?? name;
    }

    protected get giftGoal(): Node { return this.giftButton; }

    private get orders(): OrderCard[] { return this.cards.map(card => card.getComponent(OrderCard)!); }

    protected open(): void {
        const { columns, rows } = app.session.book.rules;
        for (let index = 0; index < columns * rows; index++) {
            const node = instantiate(this.cellPrefab), view = node.getComponent(CellView)!, x = index % columns, y = Math.floor(index / columns);
            node.setPosition((x - (columns - 1) / 2) * CELL, ((rows - 1) / 2 - y) * CELL);
            view.index = index;
            view.ground.spriteFrame = app.picture((x + y) % 2 ? 'ui/cell-a' : 'ui/cell-b');
            this.grid.addChild(node);
            this.cells.push(view);
        }
        this.orders.forEach((card, place) => { card.place = place; card.set(app.session.game.state.orders[place], true); });
        this.grid.on(Node.EventType.TOUCH_START, this.press, this);
        this.grid.on(Node.EventType.TOUCH_MOVE, this.drag, this);
        this.grid.on(Node.EventType.TOUCH_END, this.release, this);
        this.grid.on(Node.EventType.TOUCH_CANCEL, this.release, this);
        this.giftButton.on(Button.EventType.CLICK, () => this.tell(app.session.run(game => game.unpack()).reason, 'toast.nospace'));
        this.storeButton.on(Button.EventType.CLICK, () => this.windows.open('Store'));
        this.questButton.on(Button.EventType.CLICK, () => this.windows.open('Quests'));
        this.pierButton.on(Button.EventType.CLICK, () => app.go('pier'));
        this.infoButton.on(Button.EventType.CLICK, () => this.spend());
        this.infoArea.on(Button.EventType.CLICK, () => { const item = this.item(this.chosen); if (item) this.windows.open('Book', { item }); });
        this.choose(-1);
        this.refresh();
        app.sounds.sing('music-shop', 'music-shop-2');
        this.schedule(() => this.tick(), 1);
    }

    protected arrived(): void {
        super.arrived();
        const { game, now, book } = app.session;
        if (!this.guide.running && now - game.state.incomeAt >= book.rules.awaySeconds && game.waiting(now) >= 5 && !app.welcomed) {
            app.welcomed = true;
            this.windows.open('Away');
        }
    }

    // Showing

    private item(cell: number): string | null { const one = app.session.game.state.cells[cell]; return one && !one.sand ? one.item : null; }

    private refresh(): void {
        const { game } = app.session, { state } = game, wanted = game.wanted();
        for (const [cell, show] of Array.from(this.shows)) if (this.item(cell) !== show.item) show.end();
        this.cells.forEach((view, at) => view.paint(state.cells[at], wanted.has(this.item(at) ?? '')));
        this.orders.forEach(card => card.refresh());
        this.giftButton.active = state.inbox.length > 0;
        this.giftCount.string = String(state.inbox.length);
        this.questBadge.active = app.session.book.tables.quests.some(row => !state.claimed.includes(row.id) && game.questDone(row.id)) || game.todayWaits();
        this.pierBadge.active = app.session.book.tables.buildings.some(row => game.canBuild(row.id) && game.nextStage(row.id)!.cost <= state.coins) || game.findable().length > 0;
        if (this.chosen >= 0) this.choose(this.item(this.chosen) || state.cells[this.chosen]?.sand ? this.chosen : -1);
    }

    private choose(cell: number): void {
        if (this.chosen >= 0) this.cells[this.chosen].choose(false);
        this.chosen = cell;
        if (cell !== this.tappedOn) this.tappedOn = -1;
        const one = cell < 0 ? null : app.session.game.state.cells[cell], item = this.item(cell);
        const label = (node: Label, key: string, values = {}) => node.getComponent(WordLabel)!.set(key, values);
        this.infoPicture.node.active = !!one;
        this.infoButton.active = false;
        if (!one) { label(this.infoName, 'board'); label(this.infoHint, 'hint.empty'); return; }
        this.cells[cell].choose(true);
        this.infoPicture.spriteFrame = app.picture('items/' + (item ?? 'sand1'));
        if (!item) { label(this.infoName, 'item.level', { level: '?' }); label(this.infoHint, one.sand > 1 ? 'hint.sand2' : 'hint.sand', { sand: one.sand }); return; }
        const row = app.session.book.row(item);
        label(this.infoName, item);
        label(this.infoHint, row.kind === 'toy' && !app.session.book.next(item) ? 'hint.top' : 'hint.' + row.kind, { gives: row.gives ?? 0 });
        this.infoButton.active = row.sell > 0 || !!row.gives || row.kind === 'bag';
        if (row.kind === 'bag') label(this.infoButtonLabel, 'open'); else if (row.sell) label(this.infoButtonLabel, 'sell', { coins: row.sell }); else label(this.infoButtonLabel, 'use');
    }

    private world(cell: number): Vec3 { return this.cells[cell].node.worldPosition.clone(); }

    protected show(happened: Happening[]): void {
        this.quiet = 0;
        for (const one of happened) if (one.type === 'delivered') this.delivered(one);
        this.refresh();
        for (const one of happened) this.play(one);
    }

    private play(one: Happening): void {
        const { fx } = this;
        switch (one.type) {
            case 'made': {
                const from = inside(this.cells[one.cell].node, this.world(one.from));
                squash(this.cells[one.from].item, 0.24);
                fx.puff(this.world(one.from));
                this.cells[one.cell].node.setSiblingIndex(this.cells.length);
                this.cells[one.cell].hop(from);
                app.sounds.play('take');
                break;
            }
            case 'moved':
                if (one.swapped) this.cells[one.from].arrive(inside(this.cells[one.from].node, this.world(one.to)), 0.18);
                squash(this.cells[one.to].item, 0.12);
                app.sounds.play('put');
                break;
            case 'merged': {
                this.merge(one.to, one.item, one.level);
                app.sounds.play('merge-' + one.level);  // Every level sounds a step higher.
                if (one.first && app.session.book.row(one.item).kind === 'toy' && one.level >= 4) this.scheduleOnce(() => this.toast.say(word('toast.new', { item: word(one.item) })), one.level < 6 ? 0.4 : 1);
                break;
            }
            case 'dug':
                fx.dig(this.world(one.cell), !one.left);
                if (!one.left) this.cells[one.cell].born();
                app.sounds.play('dig');
                break;
            case 'glued': {
                this.merge(one.to, one.item, one.level);
                fx.splash(this.world(one.to));
                app.sounds.play('merge-' + Math.max(2, one.level));
                break;
            }
            case 'cut':
                for (const cell of [one.from, one.to]) { this.cells[cell].born(); fx.puff(this.world(cell)); fx.twinkle(this.world(cell)); }
                this.cells[one.from].hop(inside(this.cells[one.from].node, this.world(one.to)));
                app.sounds.play('take');
                break;
            case 'opened':
                fx.bag(this.world(one.cell));
                this.pushAround(one.cell, 24);
                one.items.forEach(({ cell }, at) => this.scheduleOnce(() => {
                    this.cells[cell].node.setSiblingIndex(this.cells.length);
                    this.cells[cell].hop(at ? inside(this.cells[cell].node, this.world(one.cell)) : new Vec3());
                    fx.twinkle(this.world(cell), 0.25);
                    app.sounds.play('take');
                }, 0.05 + at * 0.12));
                shake(this.stage, 7);
                app.sounds.play('gift');
                break;
            case 'used':
                fx.impact(this.world(one.cell), 0, LIGHT.amber, LIGHT.gold, [one.coins ? 'icons/coin' : 'icons/energy']);
                if (one.coins) this.reward('icons/coin', one.coins, this.world(one.cell)); else this.reward('icons/energy', one.energy, this.world(one.cell));
                app.sounds.play(one.coins ? 'coins' : 'use');
                break;
            case 'sold':
                fx.puff(this.world(one.cell));
                this.reward('icons/coin', one.coins, this.world(one.cell));
                break;
            case 'stored': fx.fly('items/' + one.item, this.world(one.cell), this.storeButton, 1, undefined, 96); app.sounds.play('put'); break;
            case 'placed': {
                const from = one.origin === 'inbox' ? this.giftButton : this.storeButton;
                this.cells[one.cell].node.setSiblingIndex(this.cells.length);
                this.cells[one.cell].arrive(inside(this.cells[one.cell].node, middle(from)), 0.42, 120);
                fx.twinkle(this.world(one.cell), 0.4);
                app.sounds.play('gift');
                break;
            }
            case 'claimed': case 'did': case 'chest': case 'found': this.earn(one, this.questButton); break;
            case 'levelled':
                this.scheduleOnce(() => { this.windows.open('LevelUp', one); }, 1.1);
                break;
        }
    }

    private merge(cell: number, item: string, level: number): void {
        const view = this.cells[cell], { book } = app.session, { chain } = book.row(item), rank = grade(level);
        this.shows.get(cell)?.end();
        view.item.setPosition(Vec3.ZERO);
        view.item.setScale(Vec3.ONE);
        view.veil(0);
        const end = showMerge({
            fx: this.fx, at: this.world(cell), level, chain, art: view.picture.node, before: app.picture('items/' + chain + (level - 1)),
            met: () => { this.pushAround(cell, 9 + level * 3); if (rank) shake(this.stage, 4 + level * 1.7, 0.25 + rank * 0.08); },
            fell: () => { this.pushAround(cell, 14 + level * 2); shake(this.stage, 6 + rank * 3, 0.3); },
            done: () => { this.shows.delete(cell); if (view.isValid) view.veil(255); },
        });
        this.shows.set(cell, { item, end });
        // It is chosen at once, or a quick touch elsewhere would be undone; only the frame around the cell waits for the item.
        this.tappedOn = -1;
        this.choose(cell);
        view.choose(false);
        this.scheduleOnce(() => { if (this.chosen === cell) view.choose(true); }, MEET[rank]);
    }

    private delivered(one: Extract<Happening, { type: 'delivered' }>): void {
        const card = this.orders[one.place], { fx } = this, festive = one.gifts.length > 0;
        card.serve();
        // The numbers in the bar wait for what is still in the air.
        this.top.expect('icons/coin');
        this.top.expect('icons/star');
        one.cells.forEach((cell, at) => {
            fx.puff(this.world(cell));
            fx.fly('items/' + one.wants[at], this.world(cell), card.wants[at].node, 1, () => fx.impact(middle(card.wants[at].node), 0, LIGHT.mint, LIGHT.gold, ['bit-star']), 100);
        });
        app.sounds.play('take');
        // The sound has its accent a quarter of a second after it starts.
        this.scheduleOnce(() => app.sounds.play('deliver'), 0.52);
        this.scheduleOnce(() => {
            const at = middle(card.person.node), sheet = middle(card.card.node);
            fx.shot({ picture: 'rays', at, tint: festive ? LIGHT.coral : LIGHT.gold, from: 0.6, to: 2.4, time: 1.1, spin: 60, hold: 0.7, solid: true, behind: card.body });
            fx.shot({ picture: 'glow', at, tint: LIGHT.white, from: 1, to: 2.2, time: 0.8, hold: 0.4, alpha: 160, behind: card.body });
            // Done: a tick is stamped on the card.
            fx.shot({ picture: 'icons/tick', at: new Vec3(sheet.x, sheet.y - 6), from: 1, to: 0.42, time: 0.6, hold: 0.8, solid: true }).setParent(fx.front);
            fx.shot({ picture: 'shock', at: sheet, tint: LIGHT.mint, from: 0.3, to: 1.5, time: 0.4, delay: 0.1, hold: 0.2, solid: true });
            // Beside the head: the smile stays free.
            for (const angle of [[15, 50], [130, 165]] as [number, number][]) fx.burst({ pictures: ['icons/heart'], at, count: 3, tints: [LIGHT.white], speed: [150, 330], angle, size: [30, 50], life: [0.7, 1.1], gravity: 240, drag: 1.6, spin: 90, start: 74 });
            fx.burst({ pictures: ['sparkle'], at, count: 9, tints: [LIGHT.white, LIGHT.gold], speed: [180, 460], size: [22, 44], life: [0.5, 0.9], gravity: 60, drag: 2.6, lit: true, start: 40 });
            this.reward('icons/coin', one.coins, middle(card.coins.node));
            this.reward('icons/star', Math.min(one.xp, 18), sheet);
            app.sounds.play('coins');
            if (!festive) return;
            const gift = middle(card.gift);
            card.gift.active = false;
            fx.impact(gift, 1, LIGHT.coral, LIGHT.gold, ['bit-star']);
            fx.confetti(gift, 34);
            one.gifts.forEach((item, turn) => this.present(item, gift, 0.12 + turn * 0.14));
        }, 0.74);
        this.scheduleOnce(() => card.leave().then(() => card.set(app.session.game.state.orders[one.place], true)), 0.84);
    }

    private pushAround(cell: number, strength: number): void {
        const { columns } = app.session.book.rules, x = cell % columns, y = Math.floor(cell / columns);
        this.cells.forEach((view, at) => {
            const dx = at % columns - x, dy = y - Math.floor(at / columns), far = Math.hypot(dx, dy);
            if (far && far < 2.3) view.push(dx / far * strength / far, dy / far * strength / far);
        });
    }

    // Touching

    private at(event: EventTouch): number {
        const { columns, rows } = app.session.book.rules, place = event.getUILocation(), local = inside(this.grid, new Vec3(place.x, place.y));
        const x = Math.floor(local.x / CELL + columns / 2), y = Math.floor(rows / 2 - local.y / CELL);
        return x < 0 || y < 0 || x >= columns || y >= rows ? -1 : y * columns + x;
    }

    private press(event: EventTouch): void {
        this.quiet = 0;
        const cell = this.at(event);
        this.dragging = false;
        this.held = this.item(cell) ? cell : -1;
        const place = event.getUILocation();
        this.started.set(place.x, place.y);
        this.shows.get(cell)?.end();
        if (this.held >= 0) squash(this.cells[this.held].item, 0.08);
        else if (cell >= 0 && app.session.game.state.cells[cell]?.sand) this.choose(cell);
        else this.choose(-1);
    }

    private drag(event: EventTouch): void {
        if (this.held < 0) return;
        const place = event.getUILocation(), view = this.cells[this.held];
        if (!this.dragging && Math.hypot(place.x - this.started.x, place.y - this.started.y) > 14) {
            this.dragging = true;
            this.choose(this.held);
            view.node.setSiblingIndex(this.cells.length);
            this.grid.setSiblingIndex(this.grid.parent!.children.length - 1);
            Tween.stopAllByTarget(view.item);
            view.item.setScale(1.16, 1.16, 1);
            view.shadow.active = true;
        }
        if (!this.dragging) return;
        const local = inside(view.node, new Vec3(place.x, place.y + 18));
        view.item.setPosition(local);
        this.storeButton.setScale(this.overStore(event) ? 1.15 : 1, this.overStore(event) ? 1.15 : 1, 1);
    }

    private overStore(event: EventTouch): boolean {
        const place = event.getUILocation();
        return this.storeButton.getComponent(UITransform)!.getBoundingBoxToWorld().contains(place);
    }

    private release(event: EventTouch): void {
        const from = this.held;
        this.held = -1;
        if (from < 0) return;
        const view = this.cells[from];
        view.shadow.active = false;
        this.storeButton.setScale(Vec3.ONE);
        if (!this.dragging) { this.tapped(from); return; }
        this.dragging = false;
        const to = this.at(event), at = view.item.position.clone();
        if (this.overStore(event)) {
            view.item.setPosition(Vec3.ZERO);
            const { reason } = app.session.run(game => game.keep(from));
            if (reason) { view.arrive(at); this.tell(reason, 'toast.store'); }
            return;
        }
        if (to < 0 || to === from) { view.arrive(at); return; }
        view.item.setPosition(Vec3.ZERO);
        const world = view.node.getComponent(UITransform)!.convertToWorldSpaceAR(at), { ok, reason, happened } = app.session.run(game => game.move(from, to));
        if (!ok) { view.arrive(at); this.tell(reason, reason === 'sand' ? 'toast.sand' : reason === 'done' ? 'toast.tool' : ''); return; }
        if (happened[0]?.type === 'moved') { this.cells[to].arrive(inside(this.cells[to].node, world), 0.12); this.choose(to); }
    }

    private tapped(cell: number): void {
        const item = this.item(cell)!, row = app.session.book.row(item), again = this.chosen === cell && this.tappedOn === cell;
        this.choose(cell);
        this.tappedOn = cell;
        if (row.drops) {
            const { reason } = app.session.run((game, now) => game.tap(cell, now));
            if (reason === 'energy') this.windows.open('Energy'); else this.tell(reason, 'toast.full');
        } else if (again && row.kind === 'bag') app.session.run(game => game.open(cell));
        else if (row.gives && again) app.session.run((game, now) => game.use(cell, now));
        else app.sounds.play('tick', 0.6);
    }

    private spend(): void {
        const cell = this.chosen, item = this.item(cell);
        if (!item) return;
        const row = app.session.book.row(item);
        app.session.run((game, now) => row.kind === 'bag' ? game.open(cell) : row.gives ? game.use(cell, now) : game.sell(cell));
        this.choose(-1);
    }

    private tell(reason: Refusal | undefined, key: string): void {
        if (!reason || !key) return;
        this.toast.say(word(key));
        app.sounds.play('no');
    }

    /** Every second: after a while without a touch, show two items that can be merged. */
    private tick(): void {
        if (++this.quiet < QUIET || this.windows.stack.length || this.guide.running) return;
        this.quiet = QUIET - 4;
        const seen = new Map<string, number>();
        for (let cell = 0; cell < this.cells.length; cell++) {
            const item = this.item(cell);
            if (!item || !app.session.book.next(item)) continue;
            const other = seen.get(item);
            if (other !== undefined) { this.cells[other].wiggle(); this.cells[cell].wiggle(); return; }
            seen.set(item, cell);
        }
        const ready = this.orders.find(card => card.deliver.active);
        if (ready) pop(ready.deliver, 0.8, 1.2, 0.3);
    }

    // The introduction

    target(name: string): Node[] {
        const { cells } = app.session.game.state, find = (test: (item: string) => boolean) => cells.map((_, at) => at).filter(at => { const item = this.item(at); return !!item && test(item); });
        const twins = (test: (item: string) => boolean) => {
            const found = find(test), first = found.find(at => found.some(other => other !== at && this.item(other) === this.item(at)));
            return first === undefined ? [] : [first, found.find(other => other !== first && this.item(other) === this.item(first))!].map(at => this.cells[at].node);
        };
        const kind = (item: string) => app.session.book.row(item).kind;
        switch (name) {
            case 'source': return find(item => kind(item) === 'source').slice(0, 1).map(at => this.cells[at].node);
            case 'pair': return twins(item => kind(item) === 'toy');
            case 'boxes': return twins(item => kind(item) === 'source');
            case 'order': return this.orders.filter((_, place) => app.session.game.ready(place)).slice(0, 1).map(card => card.deliver);
            case 'gift': return this.giftButton.active ? [this.giftButton] : [];
            case 'pier': return [this.pierButton];
        }
        return [];
    }
}
