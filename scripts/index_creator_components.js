// Run in a clean official SDK preview, after loading engine features and before any project scripts.
// The keys are registered class names / serialization IDs. Exports and ordinary assets are not input.
function indexCreatorComponents(engine) {
    const js = engine.js;
    const base = engine.Component;
    const ids = js._registeredClassIds || js._idToClass;
    const names = js._registeredClassNames || js._nameToClass;
    if (!ids || !names || typeof base !== 'function') throw Error('Missing Creator component registry');
    const byConstructor = new Map();
    for (const [key, ctor] of [...Object.entries(ids), ...Object.entries(names)]) {
        if (typeof ctor !== 'function' || (ctor !== base && !(ctor.prototype instanceof base))) continue;
        if (!byConstructor.has(ctor)) byConstructor.set(ctor, new Set());
        byConstructor.get(ctor).add(key);
    }
    const classes = [...byConstructor].map(([ctor, registered]) => {
        const name = js.getClassName(ctor);
        if (!name || !registered.has(name)) throw Error('Component is missing its canonical name');
        const parent = js.getClassName(Object.getPrototypeOf(ctor.prototype).constructor);
        const aliases = [...registered].filter(key => key !== name).sort();
        return aliases.length ? {name, parent, aliases} : {name, parent};
    });
    return {version: engine.ENGINE_VERSION || engine.VERSION,
        classes: classes.sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0)};
}
