import { Camera, director, Node, UITransform, Vec3, view, screen } from 'cc';
import { app } from '../view/app';

/**
 * Lets the acceptance run look at the game and move the clock. Only in debug builds.
 * It cannot press anything: every touch of the run is a real one on the screen.
 */
export function openTestDoor(clock: { ahead: number }): void {
    const find = (path: string): Node | null => {
        const [first, ...rest] = path.split('/');
        let node: Node | null = director.getScene()!.getChildByName(first);
        for (const name of rest) node = node && (/^\d+$/.test(name) ? node.children[Number(name)] ?? null : node.getChildByName(name));
        return node;
    };
    /** Middle of a node in pixels of the page. */
    const place = (node: Node) => {
        const box = node.getComponent(UITransform)!, world = box.convertToWorldSpaceAR(new Vec3((0.5 - box.anchorX) * box.width, (0.5 - box.anchorY) * box.height));
        const camera = director.getScene()!.getComponentInChildren(Camera)!, on = camera.worldToScreen(world), scale = screen.devicePixelRatio;
        return { x: on.x / scale, y: (view.getCanvasSize().height - on.y) / scale };
    };
    // The sounds that were played, by name.
    const heard: string[] = [], play = app.sounds.play;
    app.sounds.play = function (this: typeof app.sounds, name: string, volume?: number) { heard.push(name); play.call(this, name, volume); };
    (globalThis as any).tideToys = {
        heard: () => heard.splice(0),
        state: () => JSON.parse(JSON.stringify(app.session.game.state)),
        now: () => app.session.now,
        day: () => app.session.day,
        ahead: (seconds: number) => { clock.ahead += seconds; },
        area: () => app.area,
        scene: () => director.getScene()?.name ?? '',
        windows: () => app.screen?.windows.stack.map(window => window.node.name) ?? [],
        guide: () => app.screen?.guide.ready ?? false,
        busy: () => !!app.screen?.curtain.active || !!(app.screen as any)?.busy,
        /** Where a visible node is, or null. */
        where: (path: string) => { const node = find(path); return node?.activeInHierarchy ? place(node) : null; },
        /** Where a cell of the workbench is; the order of the nodes changes while items move. */
        cell: (index: number) => { const cells = (app.screen as any).cells; return cells ? place(cells[index].node) : null; },
    };
}
